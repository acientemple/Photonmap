"""地理文件管理：记住用户导入过的 KML / GeoJSON 等文件及其分组。

只存路径与分组名，不复制、不修改、不删除原文件。配置写在当前工作目录
的 ``geofiles.json``，服务重启后自动重新加载——用户不主动移除就一直在
地图上显示。

路径安全：只接受绝对路径；读取内容时只认注册过的路径，避免被当成任意
文件读取的入口。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from .fsutil import replace_with_retry

log = logging.getLogger(__name__)

CONFIG_NAME = "geofiles.json"
# 与 geo_import.js 的导入格式保持一致
ALLOWED_SUFFIXES = {".kml", ".kmz", ".gpx", ".geojson", ".json"}


def is_geo_file(path: Path) -> bool:
    return path.suffix.lower() in ALLOWED_SUFFIXES


class GeoFileRegistry:
    """持久化的地理文件列表。线程安全由服务端单点调用保证（轮询不写它）。"""

    def __init__(self, workdir: Path):
        self.path = Path(workdir) / CONFIG_NAME
        self.entries: list[dict[str, str]] = []
        self._load()

    # -- 对外 -------------------------------------------------------------

    def list(self) -> list[dict[str, str]]:
        """返回条目的副本，免得调用方改到内部状态。"""
        return [dict(item) for item in self.entries]

    def add(self, paths: list[str], folder: str = "") -> int:
        """加入文件或整个文件夹（只收其中的地理文件）；返回新增条数。

        文件夹按自身名字作为分组；显式给了 folder 时用它覆盖。
        """
        added = 0
        for raw in paths or []:
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                candidate = Path(raw.strip()).expanduser()
                if not candidate.is_absolute():
                    continue
                candidate = candidate.resolve()
            except (OSError, ValueError):
                continue
            if candidate.is_dir():
                target_folder = folder or candidate.name
                try:
                    with os.scandir(candidate) as entries:
                        children = [entry.path for entry in entries
                                    if is_geo_file(Path(entry.path))]
                except OSError as exc:
                    log.warning("扫描地理文件夹 %s 失败：%s", candidate, exc)
                    continue
                added += self.add(children, target_folder)
                continue
            path = self._validate(raw)
            if path is None:
                continue
            key = str(path)
            existing = next((item for item in self.entries if item["path"] == key), None)
            if existing is not None:
                existing["folder"] = folder
                continue
            self.entries.append({"path": key, "folder": folder})
            added += 1
        if added:
            self._save()
        return added

    def remove(self, path: str) -> bool:
        """仅从列表移除，绝不碰磁盘上的文件。"""
        try:
            key = str(Path(path).resolve())
        except (OSError, TypeError, ValueError):
            return False
        before = len(self.entries)
        self.entries = [item for item in self.entries if item["path"] != key]
        if len(self.entries) != before:
            self._save()
            return True
        return False

    def move(self, path: str, folder: str) -> bool:
        """跨文件夹归类：只改分组名，不动文件。"""
        try:
            key = str(Path(path).resolve())
        except (OSError, TypeError, ValueError):
            return False
        for item in self.entries:
            if item["path"] == key:
                item["folder"] = folder
                self._save()
                return True
        return False

    def content_path(self, path: str) -> Path | None:
        """只放行注册过的文件，供内容读取端点使用。"""
        try:
            key = str(Path(path).resolve())
        except (OSError, TypeError, ValueError):
            return None
        for item in self.entries:
            if item["path"] != key:
                continue
            target = Path(key)
            if not target.is_file() or not is_geo_file(target):
                return None
            return target
        return None

    def folders(self) -> list[str]:
        """现有的分组名（按首次出现顺序），给侧栏的下拉用。"""
        seen: list[str] = []
        for item in self.entries:
            folder = item.get("folder", "")
            if folder and folder not in seen:
                seen.append(folder)
        return seen

    # -- 内部 -------------------------------------------------------------

    @staticmethod
    def _validate(raw: str) -> Path | None:
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            path = Path(raw.strip()).expanduser()
            if not path.is_absolute():
                return None
            path = path.resolve()
        except (OSError, ValueError):
            return None
        if not path.is_file() or not is_geo_file(path):
            return None
        return path

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            log.warning("读取 %s 失败，按空列表处理：%s", self.path, exc)
            return
        items = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            raw = item.get("path")
            if not isinstance(raw, str) or not raw:
                continue
            path = self._validate(raw)
            if path is None:
                # 原文件被移走/删了：条目留在列表里，但地图上画不出来，
                # 侧栏会标成「文件不在」，让用户自己决定移除
                self.entries.append({"path": raw, "folder": str(item.get("folder") or "")})
                continue
            self.entries.append({"path": str(path), "folder": str(item.get("folder") or "")})

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"entries": self.entries}, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".geofiles-", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            replace_with_retry(tmp, self.path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
