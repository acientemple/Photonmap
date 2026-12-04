"""照片列表、文件夹浏览、缩略图、导入与照片删除。

从 :mod:`photonmap.live` 的 LiveHandler 拆出来（2026-12-04）。
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qs

from .. import coords
from ..fsutil import replace_with_retry
from ..importer import import_photo, resolve_subfolder
from ..library import asset_key
from ..locate import write_exif_gps
from .common import _server_dep

log = logging.getLogger("photonmap.server")


class PhotosApi:
    """照片列表、文件夹浏览、缩略图、导入与照片删除。"""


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

    def _photos_delta(self) -> None:
        """增量拉取：只回「变了的」和「没了的」。

        前端每两秒轮询一次，几千张照片的全量 JSON 有好几 MB，
        内容没变也要来回传一遍 —— 一轮就是几 MB 的来回。

        客户端把自己已有的 ``{key: 摘要}`` 传上来，服务端只回差异：
        - ``changed``：新增的、内容变了的行
        - ``removed``：客户端有、现在没了的 key

        请求体里没有 ``known`` 时按全量返回（首次加载走这条）。
        """
        payload = self._read_json(max_bytes=8 * 1024**2)
        if payload is None:
            return

        system = payload.get("system")
        if system and system not in coords.SYSTEMS:
            system = None

        known_raw = payload.get("known")
        known: dict[str, str] | None = None
        if isinstance(known_raw, dict):
            known = {str(k): str(v) for k, v in known_raw.items()}

        version, token, delta = self.server.library.rows_delta(system, known)
        body = {
            "version": version,
            "token": token,
            "session": self.server.session,
            "system": system or self.server.library.coord_system,
            "changed": delta["changed"],
            "removed": delta["removed"],
            # 每行的内容摘要：客户端存下来，下次当 known 传回来。
            # 摘要算法只在服务端一处，客户端不必重复实现（两边不一致会一直判「有变化」）。
            "digests": delta["digests"],
        }
        # 全量时把完整列表也带上（客户端第一次没有 known）
        if "photos" in delta:
            body["photos"] = delta["photos"]
            body["pending"] = delta["pending"]
        self._send_json(body)

    def _groups_payload(self, parsed) -> dict:
        """时间簇列表；推断出的坐标按请求的基准返回。"""
        system = parse_qs(parsed.query).get("system", [None])[0]
        if system and system not in coords.SYSTEMS:
            system = None
        return {
            "version": self.server.library.version,
            "groups": self.server.library.groups(system),
        }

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
                            from ..geofiles import is_geo_file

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

