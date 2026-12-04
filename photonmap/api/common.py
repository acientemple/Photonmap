"""HTTP 层共用到的常量与配置。

从 :mod:`photonmap.live` 拆出来（2026-12-04）：各 API 模块都要用它们，
留在 live.py 里会让 api 包反过来 import live，形成循环依赖。
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from ..imaging import open_oriented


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

# 导入地理文件的上传限制：单次请求体 64MB、单文件 32MB、单次最多 500 个。
# 地理文件都是 KML/GeoJSON 这类文本，base64 后膨胀三分之一，这个量级足够。
MAX_GEO_UPLOAD_BYTES = 64 * 1024**2
MAX_GEO_FILE_BYTES = 32 * 1024**2
MAX_GEO_UPLOAD_FILES = 500

# 灯箱大图的最长边（像素）；原图另存一份，浏览器不必下载几十 MB
FULL_MAX_SIZE = 2000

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


def _server_dep(name: str):
    """取入口模块 ``photonmap.server`` 里的同名协作者（测试会 monkeypatch 它）。

    放在 common 里：几个 API 模块都要用，而 server 又依赖 live（live 依赖 api），
    直接 import 会成环，所以这里用函数内 import。
    """
    from .. import server

    return getattr(server, name)
