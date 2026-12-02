"""本地 HTTP 服务：页面、照片接口、定位写入与媒体流。

从 ``server`` 拆出来的传输层；照片库实现在 ``library`` 里。
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import shutil
import threading
import time
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse, urlsplit
from uuid import uuid4

from PIL import Image
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import coords
from .exporters.html_base import COORD_LABELS, STATIC_ASSETS, TEMPLATE_DIR
from .ffmpeg_tools import transcode_h264
from .fsutil import copy_with_retry, replace_with_retry
from .geocode import Geocoder
from .imaging import extract_livp_video_to, open_oriented
from .importer import import_photo, resolve_subfolder
from .library import ASSET_PREFIX, PhotoLibrary, asset_key
from .locate import remove_sidecar, restore_backup, write_exif_gps
from .trash import TrashStore
from .video_meta import probe_video

log = logging.getLogger("photonmap.server")


def _server_dep(name: str):
    """取入口模块 ``photonmap.server`` 里的同名协作者（测试会 monkeypatch 它）。"""
    from . import server

    return getattr(server, name)


# 灯箱大图的最长边（像素）；原图另存一份，浏览器不必下载几十 MB
FULL_MAX_SIZE = 2000
FULL_CACHE_SIZE = 32
# 大图缓存再按总字节数封顶：一张 2000px 的 JPEG 可能有大几百 KB，
# 只数条目不数体积的话，32 张就能吃掉几十 MB
FULL_CACHE_BYTES = 64 * 1024 * 1024
# 照片列表的 JSON 缓存上限：库里几千张照片时一份就有好几 MB，
# 两种坐标基准各留一份，32MB 足够又不至于把内存吃满
PHOTOS_CACHE_BYTES = 32 * 1024 * 1024
# 小于这个体积就不值得压缩了（gzip 头本身也有开销）
GZIP_MIN_SIZE = 1024


# 免密钥底图。三个引擎都直接吃瓦片，不需要任何厂商的 JS API，
# 所以换引擎不用密钥，页面也能完全离线跑。
#
# Google 官方瓦片：lyrs=m 路网 / s 卫星 / y 混合。
#
# 三层的坐标基准并不一样（境内）：
#   路网是 GCJ-02（国家要求的加密坐标，和高德/百度一致）；
#   卫星与混合是 WGS-84（卫星影像没有做偏移，实测与高德卫星正好差一个 GCJ-02 的量）。
# 用同一套偏移去画三层，卫星底图上的照片就会偏出几百米，
# 所以每片瓦片各自带一个 coord_system，切换底图时按层换算。
GOOGLE_TILES = [
    {
        "name": "路网",
        "url": "https://mt1.google.com/vt/lyrs=m&hl=zh-CN&x={x}&y={y}&z={z}",
        "attribution": "© Google",
        "maxZoom": 20,
        "coord_system": "gcj02",
    },
    {
        "name": "卫星",
        "url": "https://mt1.google.com/vt/lyrs=s&hl=zh-CN&x={x}&y={y}&z={z}",
        "attribution": "© Google",
        "maxZoom": 20,
        "coord_system": "wgs84",
    },
    {
        "name": "混合",
        "url": "https://mt1.google.com/vt/lyrs=y&hl=zh-CN&x={x}&y={y}&z={z}",
        "attribution": "© Google",
        "maxZoom": 20,
        # 混合图的格网跟着卫星影像走（WGS-84）；它叠的路网注记本身是 GCJ-02，
        # 那是 Google 自带的错位，用这些公开瓦片消不掉。
        "coord_system": "wgs84",
    },
]

# 高德瓦片：webrd 是路网（style=8），webst 是卫星影像（style=6）。
# 高德的数据全是 GCJ-02 基准，三层一致。
# 混合图 = 卫星影像 + 一层透明底的路网与中文标注（webst style=8），
# 两层同为 GCJ-02，叠加后自洽，照片按 GCJ-02 换算就贴得住影像。
AMAP_TILES = [
    # 混合放在第一个：页面默认打开的就是这一层
    {
        "name": "混合",
        "url": "https://webst0{s}.is.autonavi.com/appmaptile"
               "?style=6&x={x}&y={y}&z={z}",
        "overlay": {
            "url": "https://webst0{s}.is.autonavi.com/appmaptile"
                   "?x={x}&y={y}&z={z}&lang=zh_cn&size=1&scale=1&style=8",
            "maxZoom": 18,
            "subdomains": ["1", "2", "3", "4"],
        },
        "attribution": "© 高德地图",
        "maxZoom": 18,
        "subdomains": ["1", "2", "3", "4"],
        "coord_system": "gcj02",
    },
    {
        "name": "路网",
        "url": "https://webrd0{s}.is.autonavi.com/appmaptile"
               "?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}",
        "attribution": "© 高德地图",
        "maxZoom": 18,
        "subdomains": ["1", "2", "3", "4"],
        "coord_system": "gcj02",
    },
    {
        "name": "卫星",
        "url": "https://webst0{s}.is.autonavi.com/appmaptile"
               "?style=6&x={x}&y={y}&z={z}",
        "attribution": "© 高德地图",
        "maxZoom": 18,
        "subdomains": ["1", "2", "3", "4"],
        "coord_system": "gcj02",
    },
]


# 可选的地图引擎。coord_system 是这个引擎的**默认**坐标基准
# （也就是首层底图的基准）；各层底图自己的基准在 tiles 里逐层声明。
# 百度是 BD-09；Google 与高德在国内是 GCJ-02；Leaflet 默认 WGS-84。
# 本机地址（防 DNS rebinding：攻击者域名解析到 127.0.0.1）
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_ip_literal(hostname: str) -> bool:
    """是不是 IP 字面量（这决定「局域网访问」允不允许）。"""
    try:
        ipaddress.ip_address(hostname.strip("[]"))
        return True
    except ValueError:
        return False

ENGINES = {
    "leaflet": {
        # 用 WGS-84 原始坐标看照片的唯一引擎（高德 GCJ-02、百度 BD-09 都有偏移）
        "label": "原始坐标",
        "template": "leaflet.html",
        "coord_system": "wgs84",
        "option": None,  # Leaflet 用自带的瓦片，不需要密钥
        "tiles": None,
    },
    "google": {
        "label": "Google",
        "template": "leaflet.html",
        "coord_system": "gcj02",
        "option": None,  # 走官方瓦片，不需要密钥
        "tiles": GOOGLE_TILES,
    },
    "amap": {
        "label": "高德",
        "template": "leaflet.html",
        "coord_system": "gcj02",
        "option": None,  # 走公开瓦片，不需要密钥
        "tiles": AMAP_TILES,
    },
    "amap-js": {
        "label": "高德官方",
        "template": "amap_maps.html",
        "coord_system": "gcj02",
        "own_basemap": True,      # 底图由高德自己提供，不吃 --tile
        # 密钥走通用 option 机制；高德要两样：key + 安全密钥
        "option": ["amap_js_key", "amap_js_code"],
        "required": ["amap_js_key"],   # 只有 key 是必需的，安全密钥缺失只提示
        "tiles": None,
    },
    "baidu": {
        "label": "百度",
        "template": "baidu_maps.html",
        "coord_system": "bd09",
        "option": "ak",
        "tiles": None,
        # 底图由百度 JS API 自带，不吃用户的 --tile
        "own_basemap": True,
    },
}

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


def default_workdir(root) -> Path:
    """派生资源（缩略图、标记图）的默认存放目录，按源目录区分。

    root 可以是单个目录，也可以是目录列表（多个照片文件夹共用一个工作目录）。
    """
    roots = root if isinstance(root, (list, tuple)) else [root]
    resolved_parts = []
    for item in roots:
        try:
            resolved_parts.append(str(Path(item).resolve()))
        except OSError:
            resolved_parts.append(str(item))
    resolved = "\n".join(sorted(resolved_parts))
    tag = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "photonmap" / tag


_VIDEO_MIME = {
    ".mov": "video/quicktime",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
}


def _video_mime(path: Path) -> str | None:
    return _VIDEO_MIME.get(path.suffix.lower())


# 转码/解压缓存的总大小上限；超了按修改时间删旧的（刚生成的 keep 不动）
TRANSCODE_CACHE_BYTES = 2 * 1024**3

# 导入地理文件的上传限制：单次请求体 64MB、单文件 32MB、单次最多 500 个。
# 地理文件都是 KML/GeoJSON 这类文本，base64 后膨胀三分之一，这个量级足够。
MAX_GEO_UPLOAD_BYTES = 64 * 1024**2
MAX_GEO_FILE_BYTES = 32 * 1024**2
MAX_GEO_UPLOAD_FILES = 500


def _prune_cache(directory: Path, max_bytes: int, keep: Path | None = None) -> None:
    """缓存目录超过上限时，从最旧的开始删，避免无限增长。"""
    try:
        files = [p for p in directory.iterdir() if p.is_file()]
    except OSError:
        return
    sizes = {}
    for path in files:
        try:
            sizes[path] = path.stat().st_size
        except OSError:
            sizes[path] = 0
    total = sum(size for path, size in sizes.items() if path != keep)
    if total <= max_bytes:
        return
    for path in sorted(files, key=lambda p: p.stat().st_mtime if p.exists() else 0):
        if total <= max_bytes:
            break
        if path == keep:
            continue
        try:
            path.unlink()
            total -= sizes.get(path, 0)
        except OSError:
            pass


class _FullCache:
    """大图的内存缓存，转码一次就够看很久了。"""

    def __init__(self, maxsize: int = FULL_CACHE_SIZE, max_bytes: int = FULL_CACHE_BYTES):
        self.maxsize = maxsize
        self.max_bytes = max_bytes
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            data = self._items.get(key)
            if data is not None:
                self._items.move_to_end(key)
            return data

    def put(self, key: str, data: bytes) -> None:
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._size -= len(old)
            self._items[key] = data
            self._size += len(data)
            while self._items and (
                len(self._items) > self.maxsize or self._size > self.max_bytes
            ):
                _, dropped = self._items.popitem(last=False)
                self._size -= len(dropped)


class _PhotosCache:
    """照片列表的序列化结果缓存。

    前端每 2 秒轮询一次 /api/photos，几千张照片的 JSON 有好几 MB。
    库没变（版本号没动）的时候，重新拼一遍再 dumps 一遍纯属白烧 CPU，
    而且每次都造一份同样大小的临时字符串，内存峰值也跟着涨。
    """

    def __init__(self, max_bytes: int = PHOTOS_CACHE_BYTES):
        self.max_bytes = max_bytes
        self._items: dict[str, tuple[int, bytes]] = {}
        self._size = 0
        self._lock = threading.Lock()

    def get(self, system: str, token: int) -> bytes | None:
        with self._lock:
            item = self._items.get(system)
            if item is not None and item[0] == token:
                return item[1]
        return None

    def put(self, system: str, token: int, data: bytes) -> None:
        with self._lock:
            old = self._items.pop(system, None)
            if old is not None:
                self._size -= len(old[1])
            self._items[system] = (token, data)
            self._size += len(data)
            while self._size > self.max_bytes and len(self._items) > 1:
                # 基准只有两三种，攒不下多少；超了就先扔最早写进去的那份
                oldest = next(iter(self._items))
                dropped = self._items.pop(oldest)
                self._size -= len(dropped[1])


def encode_full_image(path: Path, max_size: int = FULL_MAX_SIZE) -> bytes:
    """把原图转成浏览器能显示的 JPEG（含 EXIF 方向校正）。

    解码分两步走：先让解码器按接近目标尺寸出图（draft），再缩到 max_size。
    直接整张解码再缩，4000×3000 的原图会占掉几十 MB 内存，
    而大图在浏览器里最多也就显示到 2000px。
    """
    with open_oriented(path, max_size=max_size) as img:
        img.thumbnail((max_size, max_size), Image.LANCZOS)
        if img.mode != "RGB":
            # 先缩后转：缩小之后再转色彩模式，要处理的像素少得多
            img = img.convert("RGB")
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=88, optimize=True)
        return buffer.getvalue()


def make_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )


def render_shell(
    engines: list[dict],
    tiles: list[dict],
    poll_ms: int,
    session: str,
    keys: dict,
    ai_available: bool = False,
) -> bytes:
    """壳页面：引擎切换、侧边栏、定位确认浮层。"""
    template = make_env().get_template("shell.html")
    html = template.render(
        engines=engines,
        tiles=tiles,
        amap_tiles=AMAP_TILES,
        poll_ms=poll_ms,
        session=session,
        keys=keys,
        ai_available=ai_available,
        asset_prefix=ASSET_PREFIX,
    )
    return html.encode("utf-8")


def default_tile_system(page_tiles: list[dict] | None, fallback: str) -> str:
    """初始底图的坐标基准：取第一片瓦片自己声明的，没有就用引擎的默认值。"""
    for tile in page_tiles or []:
        value = tile.get("coord_system")
        if value in coords.SYSTEMS:
            return value
    return fallback


def render_engine_page(
    engine: str,
    library: PhotoLibrary,
    options: dict,
    tiles: list[dict],
    poll_ms: int,
) -> bytes:
    """渲染某个地图引擎的页面（live 模式）。"""
    spec = ENGINES[engine]
    # 引擎自带底图时用它，--tile 配的底图只留给 Leaflet
    # 自带底图的引擎（百度、高德官方）不吃用户的 --tile：
    # 坐标基准只看引擎自己声明的，否则会被 --tile 的基准带偏。
    if spec.get("own_basemap"):
        page_tiles = spec.get("tiles") or []
    else:
        page_tiles = spec.get("tiles") or tiles
    system = default_tile_system(page_tiles, spec["coord_system"])
    data = library.rows(system)
    template = make_env().get_template(spec["template"])
    engine_options = dict(options)
    engine_options["live"] = True
    html = template.render(
        photos=data["photos"],
        pending=data["pending"],
        version=library.version,
        options=engine_options,
        coord_label=COORD_LABELS.get(system, system),
        coord_system=system,
        asset_prefix=ASSET_PREFIX,
        tiles=page_tiles,
        poll_ms=poll_ms,
    )
    return html.encode("utf-8")


def install_static_files(assets_dir: Path) -> None:
    """把前端资源复制到工作目录，供 HTTP 服务直接提供。"""
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    for name in STATIC_ASSETS:
        source = TEMPLATE_DIR / name
        if source.exists():
            copy_with_retry(source, assets_dir / name)
    vendor = TEMPLATE_DIR / "vendor"
    if vendor.is_dir():
        shutil.copytree(vendor, assets_dir / "vendor", dirs_exist_ok=True)


class LiveHandler(BaseHTTPRequestHandler):
    """处理页面、照片列表与静态资源。"""

    server_version = "photonmap"

    def _request_allowed(self) -> bool:
        """挡掉 DNS rebinding 和跨站提交。

        服务默认只监听本机，但恶意网页可以把自己的域名解析到 127.0.0.1：
        浏览器发来的请求 Host 是攻击者的域名、目标却是本服务。规则：
        - 浏览器标成 `Sec-Fetch-Site: cross-site` 的一律拒（不管有没有 Origin）；
        - Host 可以是本机地址；用 `--host 0.0.0.0` 暴露到局域网时，还允许
          **IP 字面量**（局域网里用 IP 访问），但域名一律拒——rebinding 用的
          正是域名；
        - 带 Origin 的请求要同源，同样只认本机地址 / IP 字面量。
        """
        if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            return False

        port = getattr(self.server, "listen_port", None)
        exposed = bool(getattr(self.server, "exposed", False))

        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            parts = urlsplit(origin)
            if parts.scheme != "http":
                return False
            if port is not None and parts.port not in (None, port):
                return False
            origin_host = (parts.hostname or "").strip().lower()
            if origin_host not in LOOPBACK_HOSTS:
                if not (exposed and _is_ip_literal(origin_host)):
                    return False

        host = (self.headers.get("Host") or "").strip().lower().rstrip(".")
        if not host:
            return True  # HTTP/1.0 客户端不带 Host；本服务自己的页面不会这么发
        if host.startswith("["):
            hostname = host[1:].split("]", 1)[0]
        elif host.count(":") == 1:
            hostname = host.rsplit(":", 1)[0]
        else:
            hostname = host
        if hostname in LOOPBACK_HOSTS:
            return True
        if exposed and _is_ip_literal(hostname):
            return True
        bind_host = (getattr(self.server, "bind_host", "") or "").strip().lower()
        return bool(bind_host) and hostname == bind_host

    def _touch(self) -> None:
        self.server.last_activity = time.monotonic()
        self.server.bye_at = None

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        self._touch()
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if not self._request_allowed():
            self.send_error(403, "Forbidden")
            return
        try:
            if path in ("/", "/index.html"):
                self._send_bytes(
                    self.server.shell, "text/html; charset=utf-8", frame_ancestors="none"
                )
            elif path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif path.startswith("/map/"):
                self._send_engine_page(path[len("/map/"):])
            elif path == "/api/photos":
                self._send_bytes(self._photos_body(parsed), MIME_TYPES[".json"])
            elif path == "/api/folders":
                self._send_json(self._folders_payload())
            elif path == "/api/geocode":
                self._send_json(self._geocode_payload(parsed))
            elif path == "/api/geocode/reverse":
                self._send_json(self._geocode_reverse_payload(parsed))
            elif path == "/api/geofiles":
                self._send_json(self._geofiles_payload())
            elif path == "/api/geofiles/content":
                self._send_geofile_content(parsed)
            elif path == "/api/groups":
                self._send_json(self._groups_payload(parsed))
            elif path == "/api/trash":
                self._send_json(self._trash_payload())
            elif path.startswith("/files/full/"):
                self._send_full(path[len("/files/full/"):])
            elif path.startswith("/files/"):
                self._send_file(path[len("/files/"):])
            elif path.startswith("/api/livp/"):
                self._send_livp(path[len("/api/livp/"):])
            elif path.startswith("/api/transcode/"):
                self._send_transcode(path[len("/api/transcode/"):])
            elif path.startswith("/api/media/"):
                self._send_media(path[len("/api/media/"):])
            elif path.startswith("/api/original/"):
                self._send_original(path[len("/api/original/"):])
            else:
                self.send_error(404, "Not Found")
        except BrokenPipeError:
            pass
        except Exception as exc:  # pragma: no cover - 兜底
            log.exception("处理 %s 失败", path)
            # HTTP 状态行只能放 latin-1 字符，提示语一律用英文
            self.send_error(500, "Internal Server Error")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        self._touch()
        path = unquote(urlparse(self.path).path)
        if not self._request_allowed():
            self.send_error(403, "Forbidden")
            return
        try:
            if path == "/api/locate":
                self._handle_locate()
            elif path == "/api/locate/open":
                self._handle_locate_open()
            elif path == "/api/locate/batch":
                self._handle_locate_batch()
            elif path == "/api/locate/clear":
                self._handle_locate_clear()
            elif path == "/api/thumb":
                self._handle_thumb()
            elif path == "/api/photos/import":
                self._handle_import()
            elif path == "/api/photos/trash":
                self._handle_photos_trash()
            elif path == "/api/trash/restore":
                self._handle_trash_action("restore")
            elif path == "/api/trash/purge":
                self._handle_trash_action("purge")
            elif path == "/api/trash/purge-all":
                self._handle_trash_purge_all()
            elif path == "/api/ai/locate":
                self._handle_ai_locate()
            elif path == "/api/bye":
                self._handle_bye()
            elif path == "/api/folders":
                self._handle_folders()
            elif path == "/api/browse":
                self._handle_browse()
            elif path == "/api/geofiles":
                self._handle_geofiles()
            elif path == "/api/geofiles/upload":
                self._handle_geofiles_upload()
            else:
                self.send_error(404, "Not Found")
        except BrokenPipeError:
            pass
        except Exception as exc:  # pragma: no cover - 兜底
            log.exception("处理 %s 失败", path)
            self.send_error(500, "Internal Server Error")

    # -- 各个响应 ---------------------------------------------------------

    def _geocode_payload(self, parsed) -> dict:
        """地址搜索。坐标一律 WGS-84，由前端按当前底图的基准换算。"""
        query = parse_qs(parsed.query).get("q", [""])[0].strip()
        if not query:
            return {"ok": False, "error": "缺少搜索词"}
        limit = parse_qs(parsed.query).get("limit", ["5"])[0]
        try:
            limit = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            limit = 5
        # 搜索跟着当前选中的地图引擎走：高德/百度用国内 POI，其余用 OSM
        engine = parse_qs(parsed.query).get("engine", [""])[0].strip().lower()
        if engine not in ENGINES:
            engine = None
        results = self.server.geocoder.search(query, limit, engine=engine)
        return {
            "ok": True,
            "query": query,
            "engine": engine or "",
            "results": results,
            "source": results[0]["source"] if results else "",
        }

    def _geocode_reverse_payload(self, parsed) -> dict:
        """坐标 → 地名，用于给导出的视野文件命名。坐标一律 WGS-84。"""
        query = parse_qs(parsed.query)
        try:
            lat = float(query.get("lat", [""])[0])
            lon = float(query.get("lon", [""])[0])
        except (TypeError, ValueError):
            return {"ok": False, "error": "坐标无效"}
        engine = query.get("engine", [""])[0].strip().lower()
        if engine not in ENGINES:
            engine = None
        result = self.server.geocoder.reverse(lat, lon, engine=engine)
        if result is None:
            return {"ok": False, "label": "", "error": "反查不到地名"}
        return {"ok": True, "label": result["label"], "detail": result.get("detail", ""),
                "source": result.get("source", "")}

    # -- 地理文件管理 -----------------------------------------------------

    def _geofiles_payload(self) -> dict:
        """已注册的地理文件列表（含分组），供页面启动时恢复地图。"""
        registry = self.server.geofiles
        return {
            "ok": True,
            "entries": registry.list(),
            "folders": registry.folders(),
            "trash": registry.trash_batches(),
        }

    def _handle_geofiles(self) -> None:
        """增删、跨文件夹归类地理文件。只动配置，不碰原文件。"""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        registry = self.server.geofiles
        action = str(payload.get("action") or "").strip().lower()
        if action == "add":
            paths = payload.get("paths")
            if not isinstance(paths, list):
                self.send_error(400, "Bad Request")
                return
            folder = str(payload.get("folder") or "")
            added = registry.add(paths, folder)
            self._send_json({"ok": True, "added": added, "entries": registry.list()})
            return
        if action == "remove":
            path = payload.get("path")
            if not isinstance(path, str):
                self.send_error(400, "Bad Request")
                return
            ok = registry.remove(path)
            self._send_json({"ok": ok, "entries": registry.list(),
                             "trash": registry.trash_batches()})
            return
        if action == "remove-folder":
            # 删整个文件夹：按侧栏目录树里的显示路径匹配，导入副本连副本
            # 一起移走，磁盘上的原文件一概不动 —— 副本先进回收站，可撤销
            folder = payload.get("folder")
            if not isinstance(folder, str):
                self.send_error(400, "Bad Request")
                return
            removed = registry.remove_folder(folder)
            self._send_json({"ok": True, "removed": removed,
                             "entries": registry.list(),
                             "trash": registry.trash_batches()})
            return
        if action == "undo":
            # 撤销上一次删除：条目与副本原样搬回来
            token = payload.get("token")
            if not isinstance(token, str):
                self.send_error(400, "Bad Request")
                return
            restored = registry.undo(token)
            self._send_json({"ok": restored > 0, "restored": restored,
                             "entries": registry.list(),
                             "trash": registry.trash_batches()})
            return
        if action == "move":
            path = payload.get("path")
            folder = payload.get("folder")
            if not isinstance(path, str) or not isinstance(folder, str):
                self.send_error(400, "Bad Request")
                return
            self._send_json({"ok": registry.move(path, folder), "entries": registry.list()})
            return
        self.send_error(400, "Bad Request")

    def _handle_geofiles_upload(self) -> None:
        """接收浏览器导入的地理文件内容，存成副本并登记。

        浏览器出于隐私不给出文件的绝对路径，导入的内容只能走这条路才谈得上
        持久化：内容送到服务端落成副本，条目进注册表，重启后自动恢复。
        """
        payload = self._read_json(max_bytes=MAX_GEO_UPLOAD_BYTES)
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        files = payload.get("files")
        if not isinstance(files, list):
            self.send_error(400, "Bad Request")
            return
        registry = self.server.geofiles
        added = 0
        skipped: list[str] = []
        for item in files[:MAX_GEO_UPLOAD_FILES]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            rel = str(item.get("rel") or name).strip()
            folder = str(item.get("folder") or "")
            raw = item.get("data")
            if not isinstance(raw, str) or not raw:
                skipped.append(name or "文件")
                continue
            try:
                data = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                skipped.append(name or "文件")
                continue
            if len(data) > MAX_GEO_FILE_BYTES:
                skipped.append(name or "文件")
                continue
            if registry.store(rel, data, folder):
                added += 1
            else:
                skipped.append(name or "文件")
        self._send_json({
            "ok": True,
            "added": added,
            "skipped": skipped,
            "entries": registry.list(),
            "folders": registry.folders(),
        })

    def _send_geofile_content(self, parsed) -> None:
        """读注册过的地理文件内容，供页面恢复地图时导入。"""
        raw = parse_qs(parsed.query).get("path", [""])[0]
        target = self.server.geofiles.content_path(raw)
        if target is None:
            self.send_error(404, "Not Found")
            return
        try:
            data = target.read_bytes()
        except OSError:
            self.send_error(404, "Not Found")
            return
        suffix = target.suffix.lower()
        mime = MIME_TYPES.get(suffix, "application/octet-stream")
        self._send_bytes(data, mime)

    def _groups_payload(self, parsed) -> dict:
        """时间簇列表；推断出的坐标按请求的基准返回。"""
        system = parse_qs(parsed.query).get("system", [None])[0]
        if system and system not in coords.SYSTEMS:
            system = None
        return {
            "version": self.server.library.version,
            "groups": self.server.library.groups(system),
        }

    def _photos_body(self, parsed) -> bytes:
        """照片列表的 JSON 字节；数据没变就复用上一次序列化好的那份。

        坐标基准随查询参数变化（百度是 BD-09）。
        """
        system = parse_qs(parsed.query).get("system", [None])[0]
        if system and system not in coords.SYSTEMS:
            system = None
        version, token, data = self.server.library.rows_snapshot(system)
        key = system or self.server.library.coord_system
        cached = self.server.photos_cache.get(key, token)
        if cached is not None:
            return cached
        body = json.dumps(
            {
                "version": version,
                "session": self.server.session,
                # 实际使用的坐标基准，前端据此判断响应是不是过期的
                "system": key,
                "photos": data["photos"],
                "pending": data["pending"],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.server.photos_cache.put(key, token, body)
        return body

    def _send_engine_page(self, engine: str) -> None:
        if engine not in ENGINES:
            self.send_error(404, "Not Found")
            return
        spec = ENGINES[engine]
        # 密钥可以从 URL 传进来（页面上临时填的），优先于服务启动时配置的
        options = dict(self.server.engine_options)
        query = parse_qs(urlparse(self.path).query)
        for name in _option_names(spec):
            supplied = query.get(name, [None])[0]
            if supplied:
                options[name] = supplied
        page = render_engine_page(
            engine,
            self.server.library,
            options,
            self.server.tiles,
            self.server.poll_ms,
        )
        self._send_bytes(page, "text/html; charset=utf-8", frame_ancestors="self")

    def _handle_locate_open(self) -> None:
        """用户打开了确认浮层 → 签发一次性令牌。

        带 group 时按簇签发：簇里每张待确认照片各一个，
        批量写入时每张照片都要有自己的令牌，不能一个令牌覆盖多张。
        """
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return

        group_id = payload.get("group")
        members = payload.get("members")
        if members or group_id:
            tokens: dict[str, str] = {}
            if group_id:
                for group in self.server.library.groups():
                    if group["id"] != group_id:
                        continue
                    for key in group["pending_members"]:
                        tokens[key] = self.server.tokens.issue(key)
                    break
                else:
                    self.send_error(404, "Not Found")
                    return
            else:
                for key in members:
                    if not isinstance(key, str):
                        continue
                    if self.server.library.source_of(key) is None:
                        continue
                    tokens[key] = self.server.tokens.issue(key)
            print(
                f"[{time.strftime('%H:%M:%S')}] 签发批量定位令牌：{len(tokens)} 张",
                flush=True,
            )
            self._send_json({"ok": True, "tokens": tokens})
            return

        key = payload.get("key")
        if not key:
            self.send_error(400, "Bad Request")
            return
        if self.server.library.source_of(key) is None:
            self.send_error(404, "Not Found")
            return
        token = self.server.tokens.issue(key)
        print(f"[{time.strftime('%H:%M:%S')}] 签发定位令牌：{key}", flush=True)
        self._send_json({"ok": True, "token": token})

    def _handle_locate(self) -> None:
        """写入用户确认过的位置。"""
        payload = self._read_json()
        if payload is None:
            return

        key = payload.get("key")
        lat = payload.get("lat")
        lon = payload.get("lon")
        if not key or lat is None or lon is None:
            self.send_error(400, "Bad Request")
            return
        # 会话标识：上一次运行留下的旧页面拿着旧标识来提交，直接拒掉
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        # 一次性令牌：浮层没打开过的页面拿不到，提交一律拒掉
        token = payload.get("token") or ""
        if not self.server.tokens.consume(token, key):
            self.send_error(409, "No Token")
            return
        try:
            lat = float(lat)
            lon = float(lon)
        except (TypeError, ValueError):
            self.send_error(400, "Bad Request")
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self.send_error(400, "Bad Request")
            return

        library = self.server.library
        source = library.source_of(key)
        if source is None:
            self.send_error(404, "Not Found")
            return

        # 页面上的地图可能是百度（BD-09），写盘前统一换算回 WGS-84
        system = payload.get("system") or "wgs84"
        if system not in coords.SYSTEMS:
            system = "wgs84"
        lat, lon = coords.convert(lat, lon, "wgs84", source=system)

        _server_dep("write_sidecar")(source, lat, lon)
        use_exif = bool(payload.get("write_exif", library.write_exif))
        if use_exif:
            write_exif_gps(source, lat, lon, backup_dir=library.backup_dir)
        if not library.apply_sidecars([source]):
            library.refresh()
        log.info("已记录位置：%s -> %.6f, %.6f", source.name, lat, lon)
        print(f"[{time.strftime('%H:%M:%S')}] 已记录位置：{source.name} -> {lat:.6f}, {lon:.6f}", flush=True)
        self._send_json({"ok": True, "key": key, "lat": lat, "lon": lon})

    def _handle_locate_batch(self) -> None:
        """批量写入位置。

        三种模式：
        - ``assign``：每张照片用它自己请求里带的坐标（按各自候选填）；
        - ``same``：整簇钉在同一个点；
        - ``shift``：整簇平移，保留组内相对位置。

        默认写旁车文件；请求带 write_exif=true（页面上勾选了「定位后直接
        写入 EXIF」）时，每张也改写原图 EXIF，会先备份。批量大时较慢。
        """
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return

        mode = payload.get("mode") or "assign"
        if mode not in ("assign", "same", "shift"):
            self.send_error(400, "Bad Request")
            return
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            self.send_error(400, "Bad Request")
            return

        system = payload.get("system") or "wgs84"
        if system not in coords.SYSTEMS:
            system = "wgs84"

        # 先把每一项的令牌都验一遍：任何一张不合法就整批拒掉，
        # 不能写了一半才失败。check() 只看不销，用完再 consume()。
        seen_keys: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                self.send_error(400, "Bad Request")
                return
            key = item.get("key")
            token = item.get("token") or ""
            if not key or not self.server.tokens.check(token, key):
                self.send_error(409, "No Token")
                return
            if key in seen_keys:
                # 同一张照片出现两次：一个令牌不能写两遍
                self.send_error(400, "Bad Request")
                return
            seen_keys.add(key)

        def to_wgs(value, fallback=None) -> tuple[float, float]:
            lat, lon = float(value), float(fallback)
            return coords.convert(lat, lon, coords.WGS84, source=system)

        target = payload.get("target") or {}
        target_point = None
        shift_delta = None
        if mode in ("same", "shift"):
            try:
                target_point = to_wgs(target.get("lat"), target.get("lon"))
            except (TypeError, ValueError):
                self.send_error(400, "Bad Request")
                return
        if mode == "shift":
            anchor_key = payload.get("anchor_key")
            anchor = self.server.library.position_of(anchor_key) if anchor_key else None
            if anchor is None:
                self.send_error(400, "Bad Request")
                return
            shift_delta = (target_point[0] - anchor[0], target_point[1] - anchor[1])

        library = self.server.library
        use_exif = bool(payload.get("write_exif", library.write_exif))
        # 令牌在写盘**之前**统一作废：写失败的项也不能在 5 分钟内
        # 被拿来重复提交（一次性令牌得真的是一次性的）。
        for item in items:
            self.server.tokens.consume(item.get("token") or "", item.get("key"))

        written: list[dict] = []
        written_paths: list[Path] = []
        errors: list[dict] = []
        for item in items:
            key = item.get("key")
            try:
                if mode == "assign":
                    lat, lon = to_wgs(item.get("lat"), item.get("lon"))
                elif mode == "same":
                    lat, lon = target_point
                else:
                    current = library.position_of(key)
                    if current is None:
                        # 待确认的照片本身没有位置，用请求里带的候选位置
                        # 当作平移起点（前端会把候选位置一起发过来）
                        try:
                            current = to_wgs(item.get("lat"), item.get("lon"))
                        except (TypeError, ValueError):
                            errors.append({"key": key, "error": "这张照片还没有位置，无法平移"})
                            continue
                    lat = current[0] + shift_delta[0]
                    lon = current[1] + shift_delta[1]
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    # 越界的坐标写进旁车，读的时候会被判为无效——
                    # 位置静默不生效，旁车还留在目录里，不如当场拒掉
                    errors.append({"key": key, "error": "坐标超出范围"})
                    continue
                source = library.source_of(key)
                if source is None:
                    errors.append({"key": key, "error": "找不到这张照片"})
                    continue
                _server_dep("write_sidecar")(source, lat, lon)
                if use_exif:
                    write_exif_gps(source, lat, lon, backup_dir=library.backup_dir)
                written_paths.append(source)
                written.append({"key": key, "lat": round(lat, 7), "lon": round(lon, 7)})
            except (TypeError, ValueError) as exc:
                errors.append({"key": key, "error": str(exc)})
            except OSError as exc:
                # 一张写盘失败（文件被同步软件占住等）不该把整批打断：
                # 已成功的要如实报出来，失败的进 errors。
                errors.append({"key": key, "error": f"写盘失败：{exc}"})

        if written_paths and not library.apply_sidecars(written_paths):
            library.refresh()
        print(
            f"[{time.strftime('%H:%M:%S')}] 批量写入位置：{len(written)} 张（{mode}）",
            flush=True,
        )
        self._send_json({"ok": True, "written": written, "errors": errors})

    def _handle_locate_clear(self) -> None:
        """清除人工标定的位置。

        删掉旁车文件，照片就退回相机 GPS（没有 GPS 的退回待确认）。
        若服务是以 --write-exif 启动的，EXIF 里也可能被改写过坐标，
        这时要从备份把原文件还原回来，否则人工坐标还赖在 EXIF 里。
        """
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        key = payload.get("key")
        token = payload.get("token") or ""
        if not key or not self.server.tokens.consume(token, key):
            self.send_error(409, "No Token")
            return

        library = self.server.library
        source = library.source_of(key)
        if source is None:
            self.send_error(404, "Not Found")
            return

        restored = False
        use_exif = bool(payload.get("write_exif", library.write_exif))
        if use_exif:
            restored = restore_backup(source, library.backup_dir)
        removed = remove_sidecar(source)
        if not library.apply_sidecars([source]):
            library.refresh()
        print(f"[{time.strftime('%H:%M:%S')}] 已清除位置：{source.name}", flush=True)
        self._send_json(
            {
                "ok": True,
                "key": key,
                "sidecar_removed": removed,
                "exif_restored": restored,
            }
        )

    def _resolve_import_root(self, raw) -> Path | None:
        """把请求里的 root 映射到 library.roots 里的某一个；映射不上返回 None。

        绝不直接使用请求给的路径——那等于让页面指定往哪写文件。
        先按字符串精确比对（前端就是从 GET /api/folders 拿的这个串），
        再退回 resolve() 比对，容忍大小写 / 分隔符 / 8.3 短名的差异。
        """
        text = str(raw or "").strip()
        if not text:
            return None
        roots = self.server.library.roots
        for item in roots:
            if str(item) == text:
                return item
        try:
            wanted = Path(text).resolve()
        except OSError:
            return None
        for item in roots:
            try:
                if item.resolve() == wanted:
                    return item
            except OSError:
                continue
        return None

    @staticmethod
    def _import_position(payload: dict) -> tuple[float, float] | None:
        """从请求里取出坐标并折回 WGS-84。

        lat/lon 都缺 → None（只落文件，照片进「待确认」）；
        给了但不合法 → 抛 ValueError，由调用方转成 400。
        """
        raw_lat = payload.get("lat")
        raw_lon = payload.get("lon")
        if raw_lat is None and raw_lon is None:
            return None
        try:
            lat = float(raw_lat)
            lon = float(raw_lon)
        except (TypeError, ValueError):
            raise ValueError("坐标格式不对") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("坐标超出范围")
        system = payload.get("system") or coords.WGS84
        if system not in coords.SYSTEMS:
            system = coords.WGS84
        return coords.convert(lat, lon, coords.WGS84, source=system)

    def _handle_thumb(self) -> None:
        """前端截取视频首帧后上传，缓存成缩略图与标记图。

        只接受视频 key：这是给「Pillow 解不了视频帧」兜底的通路，
        照片走服务端正常的缩略图生成，不该经由这里。
        """
        payload = self._read_json(max_bytes=4 * 1024 * 1024)
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        key = payload.get("key")
        if not isinstance(key, str) or not key:
            self.send_error(400, "Bad Request")
            return
        # 纵深防御：key 本应来自服务端生成的 asset_key（record_for 也会拦不存在
        # 的 key），但这里再确认它是单段文件名，杜绝把路径拼进 thumbs 目录
        if key in {".", ".."} or Path(key).name != key:
            self.send_error(400, "Bad Request")
            return

        library = self.server.library
        record = library.record_for(key)
        if record is None or record.kind != "video":
            self.send_error(400, "Not a video")
            return

        try:
            data = base64.b64decode(str(payload.get("data") or ""), validate=False)
        except (binascii.Error, ValueError):
            self.send_error(400, "Bad Request")
            return
        if not data.startswith(b"\xff\xd8\xff"):
            self.send_error(400, "Not a JPEG")
            return
        if len(data) > 2 * 1024 * 1024:
            self.send_error(413, "Payload Too Large")
            return

        thumbs = library.assets_dir / "thumbs"
        markers = library.assets_dir / "markers"
        thumbs.mkdir(parents=True, exist_ok=True)
        markers.mkdir(parents=True, exist_ok=True)
        thumb_path = thumbs / f"{key}.jpg"
        marker_path = markers / f"{key}.jpg"
        part = thumbs / f"{key}.part"
        part.write_bytes(data)
        replace_with_retry(part, thumb_path)
        _server_dep("make_square_thumbnail")(thumb_path, marker_path)
        library.set_video_thumb(key, thumb_path, marker_path)
        self._send_json(
            {
                "ok": True,
                "thumb": library._asset_url(thumb_path),
                "marker": library._asset_url(marker_path),
            }
        )

    def _handle_import(self) -> None:
        """把用户上传的图片落进照片目录，并按需写上坐标。

        坐标走的是与 /api/locate 完全相同的一套（旁车文件 + 可选 EXIF 改写与备份），
        所以导入的照片和用户手工定位过的照片在库里没有任何区别。

        不要一次性令牌：令牌是为「绑定某张照片、证明浮层打开过」而设的，
        导入时照片还不存在。防护级别与 /api/folders（能换掉整个照片目录）、
        /api/browse（能列任意目录）一致——靠 session，而 session 不是 cookie，
        跨站页面拿不到它。
        """
        # Content-Length 预检：base64 让体积涨 37%，再留出 JSON 其它字段的余量。
        # 超限直接 413，不读 body——几十 MB 白读一遍再拒掉太浪费。
        payload = self._read_json(max_bytes=int(_server_dep("MAX_IMPORT_BYTES") * 1.4) + 4096)
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return

        library = self.server.library
        root = self._resolve_import_root(payload.get("root"))
        if root is None:
            self._send_error_json(403, "目标文件夹不在正在看的照片目录里")
            return
        try:
            folder = resolve_subfolder(root, str(payload.get("sub") or ""))
        except ValueError as exc:
            self._send_error_json(403, str(exc))
            return

        try:
            position = self._import_position(payload)
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return

        try:
            data = base64.b64decode(str(payload.get("data") or ""), validate=False)
        except (binascii.Error, ValueError):
            self._send_error_json(400, "文件内容不是合法的 base64")
            return

        # 坐标先校验再落盘：省得文件写进去了才发现坐标是坏的
        try:
            target = import_photo(data, str(payload.get("name") or ""), folder)
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        except OSError as exc:
            log.exception("导入失败：%s", exc)
            self._send_error_json(500, f"写入失败：{exc}")
            return

        if position is not None:
            lat, lon = position
            _server_dep("write_sidecar")(target, lat, lon, source="import")
            if library.write_exif:
                write_exif_gps(target, lat, lon, backup_dir=library.backup_dir)
        else:
            lat = lon = None

        # 新文件不在 _entries 里，apply_sidecars() 对它返回 0，只能整目录 refresh；
        # index.json 缓存让未变化的照片直接复用记录，只有新文件走 EXIF + 缩略图。
        library.refresh()
        key = asset_key(target)
        print(f"[{time.strftime('%H:%M:%S')}] 已导入：{target}", flush=True)
        self._send_json(
            {
                "ok": True,
                "key": key,
                "name": target.name,
                "path": str(target),
                "lat": round(lat, 7) if lat is not None else None,
                "lon": round(lon, 7) if lon is not None else None,
            }
        )

    def _trash_payload(self) -> dict:
        """回收站列表。缩略图还在 assets 目录里（删照片不删派生资源），
        所以这里能直接给出可用的缩略图 URL。"""
        thumbs = self.server.library.assets_dir / "thumbs"
        items = []
        for entry in self.server.trash.list():
            row = dict(entry)
            asset = str(row.get("asset") or "")
            row["thumb"] = (
                f"{ASSET_PREFIX}/thumbs/{asset}.jpg"
                if asset and (thumbs / f"{asset}.jpg").is_file()
                else ""
            )
            items.append(row)
        return {"ok": True, "items": items}

    def _handle_photos_trash(self) -> None:
        """把照片移到回收站（可撤销，不是真删）。

        令牌语义与 /api/locate/batch 完全一致：先把所有令牌验一遍，
        任何一张不合法就整批 409、一张都不动——不能删了一半才失败。
        """
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            self.send_error(400, "Bad Request")
            return
        wanted: list[tuple[str, str]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                self.send_error(400, "Bad Request")
                return
            key = item.get("key")
            if not isinstance(key, str) or not key:
                self.send_error(400, "Bad Request")
                return
            wanted.append((key, str(item.get("token") or "")))

        for key, token in wanted:
            if not self.server.tokens.check(token, key):
                self.send_error(409, "No Token")
                return

        library = self.server.library
        trash = self.server.trash
        moved: list[dict] = []
        errors: list[dict] = []
        for key, token in wanted:
            # check 已经全过了，这里 consume 只为作废；重复的 key 会在这一步被挡下
            if not self.server.tokens.consume(token, key):
                errors.append({"key": key, "error": "令牌已失效"})
                continue
            source = library.source_of(key)
            if source is None:
                errors.append({"key": key, "error": "照片已不在库里"})
                continue
            try:
                entry = trash.move(source, key)
            except OSError as exc:
                log.warning("移到回收站失败：%s（%s）", source.name, exc)
                errors.append({"key": key, "error": str(exc)})
                continue
            moved.append({"key": key, "id": entry["id"], "name": entry["name"]})

        if moved:
            library.refresh()
        print(
            f"[{time.strftime('%H:%M:%S')}] 已移到回收站：{len(moved)} 张"
            + (f"，失败 {len(errors)} 张" if errors else ""),
            flush=True,
        )
        self._send_json({"ok": True, "moved": moved, "errors": errors})

    def _handle_trash_action(self, action: str) -> None:
        """还原 / 彻底删除回收站里的照片。id 只用来查索引，不接受路径。"""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        item_id = payload.get("id")
        if not isinstance(item_id, str) or not item_id:
            self.send_error(400, "Bad Request")
            return
        try:
            if action == "restore":
                target = self.server.trash.restore(item_id)
                self.server.library.refresh()
                print(f"[{time.strftime('%H:%M:%S')}] 已从回收站还原：{target}", flush=True)
                self._send_json({"ok": True, "path": str(target)})
                return
            if not self.server.trash.purge(item_id):
                self._send_error_json(500, "删除失败，文件可能正被其它程序占用")
                return
            print(f"[{time.strftime('%H:%M:%S')}] 已彻底删除：{item_id}", flush=True)
            self._send_json({"ok": True})
        except KeyError:
            self.send_error(404, "Not Found")
        except FileNotFoundError as exc:
            # 原目录被用户手工删掉了：属于状态冲突，不是「找不到」
            self._send_error_json(409, str(exc))
        except OSError as exc:
            log.exception("回收站操作失败")
            self._send_error_json(500, f"操作失败：{exc}")

    def _handle_trash_purge_all(self) -> None:
        """清空回收站（不可恢复，一次性删掉所有）。"""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        deleted, failed = self.server.trash.purge_all()
        print(
            f"[{time.strftime('%H:%M:%S')}] 已清空回收站：{deleted} 张"
            + (f"（{len(failed)} 张失败）" if failed else ""),
            flush=True,
        )
        self._send_json({"ok": True, "deleted": deleted, "failed": failed})

    def _folders_payload(self) -> dict:
        """当前正在看的照片目录列表。"""
        return {"ok": True, "roots": [str(item) for item in self.server.library.roots]}

    def _browse_payload(self, payload: dict) -> dict:
        """列目录；带 files=true 时一并列地理文件，给「添加地理文件」用。"""
        raw = str(payload.get("path") or "").strip()
        with_files = payload.get("files") is True
        if not raw:
            if os.name == "nt":
                drives = []
                for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
                    candidate = Path(f"{letter}:\\")
                    if candidate.exists():
                        drives.append({"name": f"{letter}:", "path": str(candidate)})
                return {"ok": True, "path": "", "parent": None, "dirs": drives}
            raw = str(Path.home())
        target = Path(raw)
        if os.name == "nt":
            text = str(target).replace("/", "\\")
            # UNC（\server\share）和设备路径（\.\ / \?\）会触发网络/底层访问，
            # 目录浏览用不到，直接拒掉，免得被拿来探测内网共享
            if text.startswith("\\\\") or text.startswith("\\.\\"):
                return {"ok": False, "error": "不支持网络路径"}
        if not target.is_dir():
            return {"ok": False, "error": "目录不存在"}
        dirs = []
        files = []
        try:
            with os.scandir(target) as entries:
                # 边扫边收，够 500 个就停：不要先把整目录（可能几十万项）排序再截断
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs.append({"name": entry.name, "path": entry.path})
                        elif with_files and entry.is_file(follow_symlinks=False):
                            from .geofiles import is_geo_file

                            if is_geo_file(Path(entry.path)):
                                files.append({"name": entry.name, "path": entry.path})
                    except OSError:
                        continue
                    if len(dirs) >= 500 or len(files) >= 500:
                        break
        except OSError as exc:
            return {"ok": False, "error": f"无法读取：{exc}"}
        dirs.sort(key=lambda item: item["name"].lower())
        files.sort(key=lambda item: item["name"].lower())
        if target.parent != target:
            parent: str | None = str(target.parent)
        elif os.name == "nt":
            # 盘符根（C:\）的上一层是「磁盘列表」，**不是**「没有上一层」。
            # 以前这里给 None，前端就把「↑」禁用了，用户卡在 C 盘根上，
            # 永远回不到磁盘列表那层 —— 于是 D 盘根本不出现（反馈：只能选 C 盘）。
            parent = ""
        else:
            # POSIX 的 / 上一层给 home（空路径在非 Windows 上就是 home）
            parent = str(Path.home())
        result = {"ok": True, "path": str(target), "parent": parent, "dirs": dirs}
        if with_files:
            result["files"] = files
        return result

    def _handle_browse(self) -> None:
        """列目录。要带 session：目录列表不该被任意页面拿到。"""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        self._send_json(self._browse_payload(payload))

    def _handle_folders(self) -> None:
        """换一组照片目录（设置里的文件夹管理）。"""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        items = payload.get("folders")
        if not isinstance(items, list) or not items:
            self.send_error(400, "Bad Request")
            return
        roots = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                self.send_error(400, "Bad Request")
                return
            path = Path(item.strip())
            if not path.is_dir():
                self.send_error(400, "Bad Request")
                return
            if path not in roots:
                roots.append(path)
        if not roots:
            self.send_error(400, "Bad Request")
            return
        self.server.switch_roots(roots)
        print(
            f"[{time.strftime('%H:%M:%S')}] 更换照片目录：{'、'.join(str(r) for r in roots)}",
            flush=True,
        )
        self._send_json({"ok": True, "roots": [str(item) for item in roots]})

    def _handle_bye(self) -> None:
        """页面关了（sendBeacon）：给启动器一个关停信号。

        先等几秒看看有没有新请求（刷新页面会重新连上），
        没等到就由启动器把服务停掉。

        要带页面里的 session 当 CSRF 令牌：否则别的站点随手 POST 一下
        就能把本地服务关掉（一种廉价的拒绝服务）。
        """
        session = parse_qs(urlparse(self.path).query).get("session", [""])[0]
        if session != self.server.session:
            self.send_error(403, "Forbidden")
            return
        self.server.bye_at = time.monotonic()
        self.send_response(204)
        self.end_headers()

    def _handle_ai_locate(self) -> None:
        """用视觉模型给一张照片猜地名。

        模型只出地名，坐标由 /api/geocode 反查——
        模型给的坐标一定是编的，不能直接写进旁车文件。
        """
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("session") != self.server.session:
            self.send_error(409, "Stale Session")
            return
        key = payload.get("key")
        if not key:
            self.send_error(400, "Bad Request")
            return
        source = self.server.library.source_of(key)
        if source is None:
            self.send_error(404, "Not Found")
            return

        from . import ai

        ok, reason = ai.available()
        if not ok:
            self.send_error(501, reason.encode("latin-1", "replace")[:200])
            return

        try:
            image = encode_full_image(source)
        except Exception as exc:
            log.warning("准备图片失败 %s: %s", source.name, exc)
            self.send_error(500, "Internal Server Error")
            return

        context = ""
        row = next(
            (r for r in self.server.library.rows()["photos"] if r["key"] == key), None
        )
        if row and row.get("taken_at"):
            context = f"拍摄时间 {row['taken_at']}，文件名 {row['name']}"

        try:
            suggestions = ai.suggest_places(image, context=context)
        except Exception as exc:
            log.warning("AI 识别失败: %s", exc)
            self.send_error(502, f"AI request failed: {exc}".encode("latin-1", "replace")[:200])
            return

        print(
            f"[{time.strftime('%H:%M:%S')}] AI 识别：{source.name} → {suggestions}",
            flush=True,
        )
        self._send_json({"ok": True, "key": key, "suggestions": suggestions})

    def log_request(self, code="-", size="-") -> None:
        """只记路径，不记 query —— query 里可能带着密钥（页面上手填的那种）
        和用户搜的地址。按固定字符串去脱敏靠不住（参数名可以百分号编码），
        所以干脆不记 query。"""
        path = urlsplit(self.path).path
        self.log_message('"%s" %s %s', path, code, size)

    def log_message(self, fmt: str, *args) -> None:
        log.debug("%s - %s", self.address_string(), _redact_secrets(fmt % args))

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        frame_ancestors: str | None = None,
        status: int = 200,
    ) -> None:
        # 照片列表动辄 2MB，gzip 之后只剩几百 KB，页面加载快得多。
        # JPEG/PNG 本身已经压过，再压一遍只是白烧 CPU（一页几千张图时非常明显）。
        wants_gzip = (
            len(data) >= GZIP_MIN_SIZE
            and content_type.startswith(("text/", "application/json", "application/javascript", "image/svg"))
            and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        )
        if wants_gzip:
            data = gzip.compress(data, compresslevel=6)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if wants_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if frame_ancestors == "none":
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        else:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if frame_ancestors:
                self.send_header(
                    "Content-Security-Policy", f"frame-ancestors '{frame_ancestors}'"
                )
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        self._send_bytes(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            MIME_TYPES[".json"],
            status=status,
        )

    def _send_error_json(self, status: int, error: str) -> None:
        """带中文说明的错误响应。

        不能用 send_error()：它把 message 塞进状态行，而状态行是按 ISO-8859-1
        严格编码的，中文会直接抛 UnicodeEncodeError。
        """
        self._send_json({"ok": False, "error": error}, status=status)

    def _read_json(self, max_bytes: int | None = None) -> dict | None:
        """读请求体里的 JSON；解析失败时已经回过 400。

        max_bytes 是请求体上限，超了不读直接 413——导入照片时 base64 能有几十 MB，
        先读完再判断就白白把它整份塞进内存了。默认 None 表示不限（其余端点行为不变）。
        """
        # 只接受 application/json：跨站的「简单请求」发不了这个类型，
        # 挡掉一类不经过预检的 CSRF
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.send_error(415, "Unsupported Media Type")
            return None
        length = int(self.headers.get("Content-Length") or 0)
        if max_bytes is not None and length > max_bytes:
            self.send_error(413, "Payload Too Large")
            return None
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self.send_error(400, "Bad Request")
            return None
        return payload if isinstance(payload, dict) else None

    def _send_file(self, relative: str) -> None:
        root = self.server.assets_dir.resolve()
        target = (root / relative).resolve()
        # 目录穿越防护：解析后的路径必须仍在资源目录内
        if not target.is_relative_to(root) or not target.is_file():
            self.send_error(404, "Not Found")
            return
        content_type = MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send_bytes(target.read_bytes(), content_type)

    def _send_full(self, name: str) -> None:
        source = self.server.library.source_of(name)
        if source is None or not source.is_file():
            self.send_error(404, "Not Found")
            return
        cached = self.server.full_cache.get(name)
        if cached is None:
            cached = encode_full_image(source)
            self.server.full_cache.put(name, cached)
        self._send_bytes(cached, MIME_TYPES[".jpg"])

    def _send_media(self, name: str) -> None:
        """给 <video> 用的原始视频流：支持 Range、按块写出，绝不整读进内存。"""
        source = self.server.library.source_of(name)
        if source is None or not source.is_file():
            self.send_error(404, "Not Found")
            return
        mime = _video_mime(source)
        if mime is None:
            self.send_error(404, "Not Found")
            return
        self._stream_file(source, mime)

    def _send_transcode(self, name: str) -> None:
        """播放用：H.264 直接流式原文件；其它编码按需转码成 H.264 后缓存播放。"""
        source = self.server.library.source_of(name)
        if source is None or not source.is_file():
            self.send_error(404, "Not Found")
            return
        mime = _video_mime(source)
        if mime is None:
            self.send_error(404, "Not Found")
            return
        # 编码、尺寸、音频类型一次扫描拿全，不用为每个判断重扫一遍 MP4
        info = probe_video(source)
        dims = info.dimensions
        too_large = dims is not None and max(dims) > 1920
        if info.codec in ("avc1", "mp4v") and not too_large and not info.pcm_audio:
            self._stream_file(source, mime)
            return
        library = self.server.library
        cached = library.assets_dir / "transcoded" / f"{name}.mp4"
        if not cached.exists():
            with self.server.transcode_lock(name):
                if not cached.exists():
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    if not _server_dep("transcode_h264")(source, cached):
                        self.send_error(503, "Transcode Failed")
                        return
        _prune_cache(cached.parent, TRANSCODE_CACHE_BYTES, keep=cached)
        self._stream_file(cached, "video/mp4")

    def _send_livp(self, name: str) -> None:
        """播放 livp 内嵌视频：先解压缓存，再按编码直接流式或转码。"""
        source = self.server.library.source_of(name)
        if source is None or source.suffix.lower() != ".livp":
            self.send_error(404, "Not Found")
            return
        library = self.server.library
        cached = library.assets_dir / "livp" / f"{name}.mov"
        if not cached.exists():
            cached.parent.mkdir(parents=True, exist_ok=True)
            # 流式落盘，不把整段视频读进内存
            part = cached.with_name(f"{cached.stem}.part{cached.suffix}")
            if not extract_livp_video_to(source, part):
                self.send_error(404, "No Video")
                return
            replace_with_retry(part, cached)
        info = probe_video(cached)
        if info.codec in ("avc1", "mp4v") and not info.pcm_audio:
            self._stream_file(cached, "video/quicktime")
            return
        transcoded = library.assets_dir / "transcoded" / f"livp-{name}.mp4"
        if not transcoded.exists():
            with self.server.transcode_lock("livp-" + name):
                if not transcoded.exists():
                    transcoded.parent.mkdir(parents=True, exist_ok=True)
                    if not _server_dep("transcode_h264")(cached, transcoded):
                        self.send_error(503, "Transcode Failed")
                        return
        _prune_cache(transcoded.parent, TRANSCODE_CACHE_BYTES, keep=transcoded)
        self._stream_file(transcoded, "video/mp4")

    def _stream_file(self, source: Path, mime: str) -> None:
        """按 Range 流式发送一个文件。"""
        size = source.stat().st_size
        start, end = 0, size - 1
        partial = False
        range_header = self.headers.get("Range")
        if range_header:
            parsed = self._parse_range(range_header, size)
            if parsed is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start, end = parsed
            partial = True

        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        # 文件名可能是中文，而 send_header 只认 latin-1；用 RFC 5987 编码
        self.send_header(
            "Content-Disposition", f"inline; filename*=UTF-8''{quote(source.name)}"
        )
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        with source.open("rb") as fp:
            fp.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fp.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    @staticmethod
    def _parse_range(header: str, size: int) -> tuple[int, int] | None:
        """解析 `bytes=a-b` / `bytes=a-` / `bytes=-n`；不支持多段与非法值。"""
        if not header.startswith("bytes="):
            return None
        spec = header[len("bytes="):].strip()
        if "," in spec:
            return None
        if "-" not in spec:
            return None
        start_text, end_text = spec.split("-", 1)
        try:
            if start_text:
                start = int(start_text)
                end = int(end_text) if end_text else size - 1
            else:
                if not end_text:
                    return None
                suffix = int(end_text)
                if suffix <= 0:
                    return None
                start = max(0, size - suffix)
                end = size - 1
        except ValueError:
            return None
        if start < 0 or start >= size or start > end:
            return None
        return start, min(end, size - 1)

    def _send_original(self, name: str) -> None:
        source = self.server.library.source_of(name)
        if source is None or not source.is_file():
            self.send_error(404, "Not Found")
            return
        data = source.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "Content-Disposition", f'attachment; filename="{source.name}"'
        )
        self.end_headers()
        self.wfile.write(data)


class TokenStore:
    """定位确认的一次性令牌。

    只有真正打开过确认浮层的页面才拿得到令牌，写入坐标时必须带上它，
    这样任何「浮层没打开却提交了坐标」的路径都会被拒掉。
    """

    def __init__(self, ttl: float = 300.0):
        self.ttl = ttl
        self._tokens: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def issue(self, key: str) -> str:
        token = uuid4().hex
        now = time.time()
        with self._lock:
            for old in [t for t, (_, exp) in self._tokens.items() if exp < now]:
                del self._tokens[old]
            self._tokens[token] = (key, now + self.ttl)
        return token

    def consume(self, token: str, key: str) -> bool:
        """校验并作废令牌；不存在、过期或绑定的不是这张照片都算失败。"""
        with self._lock:
            entry = self._tokens.pop(token, None)
        if entry is None:
            return False
        bound_key, expires = entry
        return bound_key == key and expires >= time.time()

    def check(self, token: str, key: str) -> bool:
        """只校验，不作废。

        批量写入时先整体验一遍：任何一张不合法就整批拒掉，
        不能写了一半才失败。
        """
        with self._lock:
            entry = self._tokens.get(token)
        if entry is None:
            return False
        bound_key, expires = entry
        return bound_key == key and expires >= time.time()


class LiveServer(ThreadingHTTPServer):
    daemon_threads = True
    # 默认 backlog 只有 5：页面上千张图同时请求时，新连接会被直接拒掉
    # （浏览器报 ERR_CONNECTION_REFUSED）
    request_queue_size = 128

    def __init__(self, address, handler, library, assets_dir, shell, full_cache):
        super().__init__(address, handler)
        # 最近一次请求时间 + 页面关闭信号（启动器靠这两个判断网页还在不在）
        self.last_activity = time.monotonic()
        self.bye_at: float | None = None
        self.library = library
        self.assets_dir = Path(assets_dir)
        self.shell = shell
        self.full_cache = full_cache
        # 照片列表的序列化缓存（按版本号失效）
        self.photos_cache = _PhotosCache()
        self.tiles: list[dict] = []
        self.engine_options: dict = {}
        self.poll_ms = 2000
        self.session = ""
        self.tokens = TokenStore()
        self.geocoder = Geocoder()
        # 回收站属于工作目录、不属于某一组照片目录，所以 switch_roots 不动它
        # （assets_dir 就是 <workdir>/files，与 PhotoLibrary._index_file 同一套推法）
        self.trash = TrashStore(Path(assets_dir).parent)
        # 转码缓存：同一个视频的并发请求只让一个真正转码，其余等它
        self._transcode_locks: dict[str, threading.Lock] = {}
        self._transcode_guard = threading.Lock()

    def transcode_lock(self, name: str) -> threading.Lock:
        with self._transcode_guard:
            lock = self._transcode_locks.get(name)
            if lock is None:
                lock = threading.Lock()
                self._transcode_locks[name] = lock
            return lock

    def switch_roots(self, roots: list[Path]) -> None:
        """换一组照片目录：重建库，端口和页面都不用变。"""
        library = self.library
        new_library = PhotoLibrary(
            roots,
            library.assets_dir,
            coord_system=library.coord_system,
            recursive=library.recursive,
            default_location=library.default_location,
            location_table=library.location_table,
            write_exif=library.write_exif,
            backup_dir=library.backup_dir,
        )
        new_library.refresh()
        watcher = getattr(self, "watcher", None)
        if watcher is not None:
            watcher.stop()
            watcher.join(timeout=5)
        self.library = new_library
        if watcher is not None:
            replacement = Watcher(new_library, watcher.interval)
            replacement.start()
            self.watcher = replacement



class Watcher(threading.Thread):
    """后台定时扫描目录，照片有变动就更新库。"""

    def __init__(self, library: PhotoLibrary, interval: float):
        super().__init__(daemon=True)
        self.library = library
        self.interval = max(0.5, interval)
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.wait(self.interval):
            started = time.monotonic()
            try:
                if self.library.refresh():
                    data = self.library.rows()
                    log.info(
                        "照片目录有变化，已定位 %d 张，待确认 %d 张",
                        len(data["photos"]),
                        len(data["pending"]),
                    )
            except Exception:  # pragma: no cover - 轮询不能因单次失败而退出
                log.exception("扫描目录失败")
            finally:
                self._pause(time.monotonic() - started)

    def _pause(self, spent: float) -> None:
        """一次扫描比轮询间隔还久时先歇一下。

        上万个目录扫一次要好几秒，而轮询间隔只有 2 秒——
        不歇的话就变成不间断扫盘，白白占满一个 CPU 核。
        """
        if spent >= self.interval:
            self._stop.wait(min(spent, self.interval * 3))

    def stop(self) -> None:
        self._stop.set()


def build_server(
    root: Path,
    tiles: list[dict],
    workdir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    coord_system: str = "wgs84",
    recursive: bool = True,
    default_location: tuple[float, float] | None = None,
    location_table: dict[str, tuple[float, float]] | None = None,
    poll_ms: int = 2000,
    api_key: str | None = None,
    baidu_ak: str | None = None,
    amap_key: str | None = None,
    amap_js_key: str | None = None,
    amap_js_code: str | None = None,
    write_exif: bool = False,
    progress=None,
) -> LiveServer:
    """搭好服务（不启动监听），供测试与 serve() 使用。"""
    roots = [Path(item) for item in (root if isinstance(root, (list, tuple)) else [root])]
    if not roots:
        raise FileNotFoundError("至少要有一个照片目录")
    missing = [item for item in roots if not item.exists()]
    for item in missing:
        log.warning("照片目录不存在，跳过：%s", item)
    roots = [item for item in roots if item.exists()]
    if not roots:
        raise FileNotFoundError(f"目录不存在: {missing[0] if missing else root}")

    base = Path(workdir) if workdir else default_workdir(roots)
    assets_dir = base / "files"
    install_static_files(assets_dir)

    library = PhotoLibrary(
        roots,
        assets_dir,
        coord_system=coord_system,
        recursive=recursive,
        default_location=default_location,
        location_table=location_table,
        write_exif=write_exif,
        backup_dir=base / "backups",
    )
    library.refresh(progress=progress)

    engine_options = {
        "api_key": api_key or "",
        "ak": baidu_ak or "",
        "amap_js_key": amap_js_key or "",
        "amap_js_code": amap_js_code or "",
    }
    engines = _engine_list(engine_options)
    session = uuid4().hex
    keys = {
        "google": engine_options.get("api_key") or "",
        "baidu": engine_options.get("ak") or "",
        "amap_js_key": engine_options.get("amap_js_key") or "",
        "amap_js_code": engine_options.get("amap_js_code") or "",
    }
    shell = render_shell(engines, tiles, poll_ms, session, keys, ai_available=_ai_available())

    server = LiveServer(
        (host, port),
        LiveHandler,
        library,
        assets_dir,
        shell,
        _FullCache(),
    )
    # 防 DNS rebinding：Host 必须是本机地址（含实际端口）
    server.bind_host = host
    server.listen_port = server.server_address[1]
    server.exposed = host not in LOOPBACK_HOSTS
    if server.exposed:
        log.warning("服务监听在 %s（非本机地址），局域网内其它设备可访问并改写定位", host)
        print(f"警告：服务监听在 {host}，不是本机地址，局域网内其它设备可以访问并改写定位", flush=True)

    server.tiles = tiles
    server.engine_options = engine_options
    server.poll_ms = poll_ms
    server.session = session
    server.workdir = base
    from .geofiles import GeoFileRegistry

    server.geofiles = GeoFileRegistry(base)
    server.geocoder = Geocoder(amap_key=amap_key)
    return server


def _ai_available() -> bool:
    """AI 识别能不能用（装了库且有凭据）。"""
    try:
        from . import ai

        return ai.available()[0]
    except Exception:  # pragma: no cover - 兜底
        return False


# 凭据在 iframe 的 URL 里带着（页面上手填密钥的做法），请求日志里别原样记下来
_CREDENTIAL_PARAMS = ("ak", "api_key", "amap_js_key", "amap_js_code")


def _redact_secrets(text: str) -> str:
    """把请求行里的密钥参数换成 ***（别把密钥写进日志）。"""
    for name in _CREDENTIAL_PARAMS:
        pattern = r'([?&]' + re.escape(name) + r'=)[^&\s"]*'
        text = re.sub(pattern, lambda m: m.group(1) + '***', text)
    return text


def _option_names(spec: dict) -> list[str]:
    """引擎声明的凭据名。一个引擎可能要不止一样（高德官方要 key + 安全密钥）。"""
    option = spec.get("option")
    if not option:
        return []
    return [option] if isinstance(option, str) else list(option)


def _engine_list(engine_options: dict) -> list[dict]:
    """列出可用的地图引擎，缺密钥的标记为不可用。"""
    result = []
    for engine_id, spec in ENGINES.items():
        names = _option_names(spec)
        required = spec.get("required") or names
        missing = [name for name in required if not engine_options.get(name)]
        if names and not missing:
            reason = ""
        elif not names:
            reason = ""
        elif len(missing) == 1 and missing[0] == "amap_js_code":
            reason = "缺少安全密钥"
        else:
            reason = "缺少密钥"
        result.append(
            {
                "id": engine_id,
                "label": spec["label"],
                "available": not missing if names else True,
                "reason": reason,
                "option": names,
                "required": list(required),
            }
        )
    return result


def serve(
    root: Path,
    tiles: list[dict],
    workdir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    coord_system: str = "wgs84",
    recursive: bool = True,
    default_location: tuple[float, float] | None = None,
    location_table: dict[str, tuple[float, float]] | None = None,
    poll_ms: int = 2000,
    api_key: str | None = None,
    baidu_ak: str | None = None,
    amap_key: str | None = None,
    amap_js_key: str | None = None,
    amap_js_code: str | None = None,
    write_exif: bool = False,
    open_browser: bool = True,
) -> None:
    """启动服务并一直运行。"""
    server = build_server(
        root,
        tiles,
        workdir=workdir,
        host=host,
        port=port,
        coord_system=coord_system,
        recursive=recursive,
        default_location=default_location,
        location_table=location_table,
        poll_ms=poll_ms,
        api_key=api_key,
        baidu_ak=baidu_ak,
        amap_key=amap_key,
        amap_js_key=amap_js_key,
        amap_js_code=amap_js_code,
        write_exif=write_exif,
    )

    watcher = Watcher(server.library, poll_ms / 1000.0)
    watcher.start()
    server.watcher = watcher

    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"照片地图服务已启动：{url}")
    print(f"  照片目录：{Path(root).resolve()}")
    print(f"  工作目录：{server.workdir}")
    print(f"  底图：{'、'.join(t['name'] for t in tiles) or '无'}")
    print(f"  地图引擎：{'、'.join(e['label'] for e in _engine_list(server.engine_options))}")
    if write_exif:
        print("  确认位置后会同时改写原文件的 EXIF（原文件备份在工作目录的 backups/）")
    print("按 Ctrl+C 停止")

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        watcher.stop()
        server.shutdown()
        server.server_close()
