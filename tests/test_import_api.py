import base64
import contextlib
import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest
from conftest import write_gps_photo, write_livp, write_mov, write_timed_photo
from PIL import Image

from photonmap import coords
from photonmap import server as server_module
from photonmap.exif_reader import read_photo
from photonmap.locate import remove_sidecar, sidecar_path, write_sidecar
from photonmap.server import (
    AMAP_TILES,
    GOOGLE_TILES,
    PhotoLibrary,
    asset_key,
    build_server,
)
from test_helpers import (
    TILES,
    _get_json,
    _group_tokens,
    _import,
    _jpeg_b64,
    _library,
    _open_token,
    _open_tokens,
    _post_json,
    _post_thumb,
    _post_trash,
    _raw_get,
    _running,
    _shell_engines,
    _trash_items,
    _video_root,
)


def test_import_adds_photo_with_position(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        before = server.library.version
        data = _import(base, server, lat=30.5, lon=120.2)

        assert data["ok"] is True
        assert (photo_dir / "new.jpg").is_file()
        sidecar = json.loads(sidecar_path(photo_dir / "new.jpg").read_text(encoding="utf-8"))
        assert sidecar["lat"] == pytest.approx(30.5, abs=1e-6)
        assert sidecar["source"] == "import"
        assert server.library.version > before

        rows = {row["name"]: row for row in server.library.rows()["photos"]}
        assert "new.jpg" in rows
        assert rows["new.jpg"]["lat"] == pytest.approx(30.5, abs=1e-4)
        assert data["key"] == rows["new.jpg"]["key"]
        # 带了坐标就直接算已定位，不进待确认队列
        assert "new.jpg" not in {row["name"] for row in server.library.rows()["pending"]}


def test_import_without_coords_goes_pending(photo_dir, tmp_path):
    """不给坐标就只落文件，照片进「待确认」队列等用户之后定位。"""
    write_timed_photo(photo_dir / "anchor.jpg", datetime(2024, 5, 1, 12, 0, 0))
    with _running(photo_dir, tmp_path) as (server, base):
        data = _import(base, server, name="later.jpg")
        assert data["ok"] is True
        assert data["lat"] is None
        assert (photo_dir / "later.jpg").is_file()
        assert not sidecar_path(photo_dir / "later.jpg").exists()
        pending = {row["name"] for row in server.library.rows()["pending"]}
        assert "later.jpg" in pending


def test_import_converts_from_requested_system(photo_dir, tmp_path):
    """页面上的底图可能是高德（GCJ-02），落盘必须是 WGS-84。"""
    with _running(photo_dir, tmp_path) as (server, base):
        expected = coords.convert(30.5, 120.2, "wgs84", source="gcj02")
        _import(base, server, lat=30.5, lon=120.2, system="gcj02")
        sidecar = json.loads(sidecar_path(photo_dir / "new.jpg").read_text(encoding="utf-8"))
        assert sidecar["lat"] == pytest.approx(expected[0], abs=1e-6)
        assert sidecar["lon"] == pytest.approx(expected[1], abs=1e-6)
        assert sidecar["lat"] != pytest.approx(30.5, abs=1e-4)  # 真的换算过了


def test_import_creates_subfolder(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        _import(base, server, sub="2026/杭州", lat=30.5, lon=120.2)
        assert (photo_dir / "2026" / "杭州" / "new.jpg").is_file()
        assert "new.jpg" in {row["name"] for row in server.library.rows()["photos"]}


def test_import_rejects_root_outside_library(photo_dir, tmp_path):
    """root 必须是正在看的照片目录之一，不能借这个端点往任意路径写文件。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, root=str(outside))
        assert excinfo.value.code == 403
        assert list(outside.iterdir()) == []


def test_import_rejects_subfolder_escape(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, sub="../../escaped")
        assert excinfo.value.code == 403
        assert not (photo_dir.parent / "escaped").exists()


def test_import_rejects_absolute_subfolder(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, sub="C:\\Windows")
        assert excinfo.value.code == 403


def test_import_sanitizes_traversal_name(photo_dir, tmp_path):
    """浏览器给的 name 可能带路径：只取 basename，绝不写到目录外面。"""
    with _running(photo_dir, tmp_path) as (server, base):
        data = _import(base, server, name="../evil.jpg")
        assert data["name"] == "evil.jpg"
        assert (photo_dir / "evil.jpg").is_file()
        assert not (photo_dir.parent / "evil.jpg").exists()


def test_import_rejects_reserved_device_name(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, name="CON.jpg")
        assert excinfo.value.code == 400


def test_import_rejects_unsupported_extension(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, name="payload.exe")
        assert excinfo.value.code == 400
        assert not (photo_dir / "payload.exe").exists()


def test_import_rejects_non_image(photo_dir, tmp_path):
    """伪装成 jpg 的可执行文件：后缀过了，内容过不了，且不留 .part 残渣。"""
    junk = base64.b64encode(b"MZ\x90\x00 this is not an image").decode("ascii")
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, name="evil.jpg", data=junk)
        assert excinfo.value.code == 400
        assert not (photo_dir / "evil.jpg").exists()
        assert list(photo_dir.glob("*.part*")) == []


def test_import_rejects_bad_session(photo_dir, tmp_path):
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, session="wrong")
        assert excinfo.value.code == 409
        assert not (photo_dir / "new.jpg").exists()


def test_import_name_clash_keeps_original(photo_dir, tmp_path):
    """撞上已有照片时加 (1) 后缀，绝不覆盖用户的原图。"""
    original = (photo_dir / "IMG_0001.jpg").read_bytes()
    with _running(photo_dir, tmp_path) as (server, base):
        data = _import(base, server, name="IMG_0001.jpg")
        assert data["name"] == "IMG_0001 (1).jpg"
        assert (photo_dir / "IMG_0001.jpg").read_bytes() == original
        assert (photo_dir / "IMG_0001 (1).jpg").is_file()


def test_import_rejects_oversize_body(photo_dir, tmp_path, monkeypatch):
    """Content-Length 预检：不读 body 就 413，免得几十 MB 进内存。"""
    monkeypatch.setattr(server_module, "MAX_IMPORT_BYTES", 100)
    with _running(photo_dir, tmp_path) as (server, base):
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _import(base, server, data="0" * 20000)
        assert excinfo.value.code == 413
        assert not (photo_dir / "new.jpg").exists()


def test_import_writes_exif_when_enabled(photo_dir, tmp_path):
    """--write-exif 模式下导入也改写 EXIF，与「确认位置」同一套逻辑。"""
    with _running(photo_dir, tmp_path, write_exif=True) as (server, base):
        _import(base, server, lat=30.5, lon=120.2)
        record = read_photo(photo_dir / "new.jpg")
        assert record is not None
        assert record.lat == pytest.approx(30.5, abs=1e-4)
        assert record.lon == pytest.approx(120.2, abs=1e-4)
        # 改写前备份的是「刚导入、还没有 GPS」的那一份，正是真正的原文件
        assert list((tmp_path / "work" / "backups").glob("*.bak"))
