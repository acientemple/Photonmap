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


def test_groups_endpoint_lists_clusters(photo_dir, tmp_path):
    """簇列表给出每簇的照片数、待确认数与簇级推断。"""
    write_timed_photo(photo_dir / "no_gps.jpg", datetime(2024, 5, 1, 12, 40, 0))
    server = build_server(photo_dir, TILES, workdir=tmp_path / "work", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(base + "/api/groups") as res:
            payload = json.loads(res.read().decode("utf-8"))
        groups = payload["groups"]
        # 相隔一天的两张照片分成两簇
        assert len(groups) == 2
        group = next(g for g in groups if g["pending_count"] == 1)
        assert group["count"] == 3
        assert group["pending_count"] == 1
        assert len(group["members"]) == 3
        assert len(group["pending_members"]) == 1
        assert group["thumb"].startswith("/files/thumbs/")
        # 簇里有已定位照片，待确认的照片夹在中间 → 插值推断
        assert group["guess"]["kind"] == "interpolated"
        assert group["guess"]["confidence"] == "很可能"
    finally:
        server.shutdown()
        server.server_close()


def test_groups_endpoint_converts_guess_to_requested_system(photo_dir, tmp_path):
    """簇级推断的坐标按请求的基准返回。"""
    write_timed_photo(photo_dir / "no_gps.jpg", datetime(2024, 5, 1, 12, 40, 0))
    server = build_server(photo_dir, TILES, workdir=tmp_path / "work", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(base + "/api/groups?system=gcj02") as res:
            shifted = json.loads(res.read().decode("utf-8"))["groups"][0]["guess"]
        with urllib.request.urlopen(base + "/api/groups?system=wgs84") as res:
            origin = json.loads(res.read().decode("utf-8"))["groups"][0]["guess"]
        expected_lat, expected_lon = coords.convert(origin["lat"], origin["lon"], "gcj02")
        assert shifted["lat"] == pytest.approx(expected_lat, abs=1e-6)
        assert shifted["lon"] == pytest.approx(expected_lon, abs=1e-6)
    finally:
        server.shutdown()
        server.server_close()
