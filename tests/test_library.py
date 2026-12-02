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


def test_library_keeps_only_photos_with_gps(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    assert library.refresh() is True

    rows = library.rows()["photos"]
    assert len(rows) == 3
    assert all(row["name"] != "no_gps.jpg" for row in rows)
    # 坐标直接来自 EXIF，WGS-84
    assert rows[0]["lat"] == pytest.approx(31.2304, abs=1e-4)
    assert rows[0]["wgs_lat"] == pytest.approx(31.2304, abs=1e-4)


def test_library_orders_by_taken_at(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    library.refresh()

    names = [row["name"] for row in library.rows()["photos"]]
    assert names == ["IMG_0001.jpg", "IMG_0002.jpg", "IMG_0003.jpg"]


def test_library_detects_new_and_removed_photos(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    library.refresh()
    first_version = library.version

    # 没有变化时不应更新版本号
    assert library.refresh() is False
    assert library.version == first_version

    write_gps_photo(photo_dir / "IMG_0004.jpg", 31.5, 121.9, datetime(2024, 5, 3, 8, 0, 0))
    assert library.refresh() is True
    assert len(library.rows()["photos"]) == 4
    assert library.version == first_version + 1

    (photo_dir / "IMG_0004.jpg").unlink()
    assert library.refresh() is True
    assert len(library.rows()["photos"]) == 3


def test_asset_key_is_stable_and_unique(photo_dir, tmp_path):
    a = asset_key(photo_dir / "IMG_0001.jpg")
    b = asset_key(photo_dir / "IMG_0002.jpg")
    assert a == asset_key(photo_dir / "IMG_0001.jpg")
    assert a != b


def test_derived_assets_use_stable_names(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    library.refresh()

    rows = library.rows()["photos"]
    for row in rows:
        assert row["marker"].startswith("/files/markers/")
        assert row["thumb"].startswith("/files/thumbs/")
        # 大图由服务端按需转码，不落盘
        assert row["full"].startswith("/files/full/")
        assert row["original"].startswith("api/original/")

    # 3 张已定位 + 1 张待确认，都会生成标记图
    markers = list((tmp_path / "files" / "markers").glob("*.jpg"))
    assert len(markers) == 4

    # 再扫描一次不应重新生成（文件名不变）
    names_before = sorted(p.name for p in markers)
    library.refresh()
    assert sorted(p.name for p in (tmp_path / "files" / "markers").glob("*.jpg")) == names_before


def test_library_splits_located_and_pending(photo_dir, tmp_path):
    """没有 GPS 的照片进待确认队列，并给出候选位置。"""
    write_timed_photo(photo_dir / "no_gps.jpg", datetime(2024, 5, 1, 12, 40, 0))
    library = _library(photo_dir, tmp_path)
    library.refresh()

    data = library.rows()
    assert len(data["photos"]) == 3
    assert len(data["pending"]) == 1

    waiting = data["pending"][0]
    assert waiting["name"] == "no_gps.jpg"
    assert waiting["status"] == "pending"
    # 目标照片夹在两张已定位照片之间 → 首选时间插值出来的点
    assert waiting["candidate"]["kind"] == "interpolated"
    assert "IMG_0001.jpg" in waiting["candidate"]["source_name"]
    # 备选里是两张邻近的照片本身
    sources = [c["source_name"] for c in waiting["candidates"]]
    assert "IMG_0001.jpg" in sources
    assert "IMG_0002.jpg" in sources


def test_pending_without_time_has_no_candidate(photo_dir, tmp_path):
    """连拍摄时间都没有的，就给不出候选位置。"""
    library = _library(photo_dir, tmp_path)
    library.refresh()

    waiting = library.rows()["pending"][0]
    assert waiting["candidate"] is None
    assert waiting["candidates"] == []


def test_pending_becomes_located_after_sidecar_written(photo_dir, tmp_path):
    """写入旁车文件后，这张照片从待确认变成已定位。"""
    write_timed_photo(photo_dir / "no_gps.jpg", datetime(2024, 5, 1, 12, 40, 0))
    library = _library(photo_dir, tmp_path)
    library.refresh()
    assert len(library.rows()["pending"]) == 1

    target = photo_dir / "no_gps.jpg"
    write_sidecar(target, 30.5, 120.2)
    library.refresh()

    data = library.rows()
    assert len(data["pending"]) == 0
    row = next(r for r in data["photos"] if r["name"] == "no_gps.jpg")
    assert row["lat"] == pytest.approx(30.5, abs=1e-4)
    assert row["lon"] == pytest.approx(120.2, abs=1e-4)


def test_library_falls_back_to_default_location(photo_dir, tmp_path):
    """没有 GPS 的照片用兜底坐标顶上。"""
    library = PhotoLibrary(photo_dir, tmp_path / "files", default_location=(31.0, 121.0))
    library.refresh()

    rows = {row["name"]: row for row in library.rows()["photos"]}
    assert "no_gps.jpg" in rows
    assert rows["no_gps.jpg"]["lat"] == pytest.approx(31.0, abs=1e-4)


def test_library_uses_per_file_location_table(photo_dir, tmp_path):
    """--locations 逐张指定的坐标优先于默认坐标。"""
    library = PhotoLibrary(
        photo_dir,
        tmp_path / "files",
        default_location=(31.0, 121.0),
        location_table={"no_gps.jpg": (22.5, 114.0)},
    )
    library.refresh()

    rows = {row["name"]: row for row in library.rows()["photos"]}
    assert rows["no_gps.jpg"]["lat"] == pytest.approx(22.5, abs=1e-4)
    assert rows["IMG_0001.jpg"]["lat"] == pytest.approx(31.2304, abs=1e-4)


def test_refresh_reports_progress(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    seen = []
    library.refresh(progress=lambda done, total: seen.append((done, total)))
    assert seen and seen[-1] == (4, 4)
    assert all(done <= total for done, total in seen)


def test_marker_is_generated_from_thumbnail(photo_dir, tmp_path, monkeypatch):
    import photonmap.server as server_module

    sources = []
    real = server_module.make_square_thumbnail

    def spy(source, destination, *args, **kwargs):
        sources.append(Path(source))
        return real(source, destination, *args, **kwargs)

    monkeypatch.setattr(server_module, "make_square_thumbnail", spy)
    library = _library(photo_dir, tmp_path)
    library.refresh()

    assert sources
    assert all(source.parent.name == "thumbs" for source in sources)


def test_index_cache_reused_on_second_open(photo_dir, tmp_path, monkeypatch):
    workdir = tmp_path / "work"
    first = PhotoLibrary(photo_dir, workdir / "files")
    assert first.refresh() is True
    assert (workdir / "index.json").exists()

    calls = []
    real = PhotoLibrary._read_record

    def spy(self, path):
        calls.append(path)
        return real(self, path)

    monkeypatch.setattr(PhotoLibrary, "_read_record", spy)
    second = PhotoLibrary(photo_dir, workdir / "files")
    assert second.refresh() is True
    assert calls == []
    rows = second.rows()
    assert len(rows["photos"]) == 3
    assert len(rows["pending"]) == 1


def test_index_cache_invalidated_when_file_changes(photo_dir, tmp_path, monkeypatch):
    workdir = tmp_path / "work"
    PhotoLibrary(photo_dir, workdir / "files").refresh()

    target = Path(photo_dir) / "IMG_0001.jpg"
    write_gps_photo(target, 30.0, 120.0, datetime(2024, 5, 1, 12, 30, 0))
    stat = target.stat()
    os.utime(target, (stat.st_atime, stat.st_mtime + 10))

    calls = []
    real = PhotoLibrary._read_record

    def spy(self, path):
        calls.append(Path(path).name)
        return real(self, path)

    monkeypatch.setattr(PhotoLibrary, "_read_record", spy)
    second = PhotoLibrary(photo_dir, workdir / "files")
    second.refresh()
    assert calls == ["IMG_0001.jpg"]
    rows = {row["name"]: row for row in second.rows()["photos"]}
    assert rows["IMG_0001.jpg"]["lat"] == pytest.approx(30.0, abs=1e-4)


def test_index_cache_ignores_corrupt_file(photo_dir, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir(parents=True)
    (workdir / "index.json").write_text("{not json", encoding="utf-8")
    library = PhotoLibrary(photo_dir, workdir / "files")
    assert library.refresh() is True
    assert len(library.rows()["photos"]) == 3


def test_index_cache_regenerates_missing_thumbnail(photo_dir, tmp_path):
    workdir = tmp_path / "work"
    PhotoLibrary(photo_dir, workdir / "files").refresh()

    thumbs = sorted((workdir / "files" / "thumbs").iterdir())
    victim = thumbs[0]
    deleted_name = victim.name
    victim.unlink()

    second = PhotoLibrary(photo_dir, workdir / "files")
    second.refresh()
    assert (workdir / "files" / "thumbs" / deleted_name).exists()


def test_apply_sidecars_updates_without_rescan(photo_dir, tmp_path, monkeypatch):
    library = _library(photo_dir, tmp_path)
    library.refresh()
    target = Path(photo_dir) / "no_gps.jpg"
    write_sidecar(target, 30.0, 120.0)

    import photonmap.server as server_module

    def boom(*args, **kwargs):
        raise AssertionError("不应该重新遍历目录")

    monkeypatch.setattr(server_module, "scan_directory", boom)

    assert library.apply_sidecars([target]) == 1
    rows = library.rows()
    assert rows["pending"] == []
    located = {row["name"]: row for row in rows["photos"]}
    assert located["no_gps.jpg"]["lat"] == pytest.approx(30.0, abs=1e-6)
    assert located["no_gps.jpg"]["lon"] == pytest.approx(120.0, abs=1e-6)


def test_apply_sidecars_after_clear_returns_to_pending(photo_dir, tmp_path):
    library = _library(photo_dir, tmp_path)
    library.refresh()
    target = Path(photo_dir) / "no_gps.jpg"

    write_sidecar(target, 30.0, 120.0)
    assert library.apply_sidecars([target]) == 1
    assert library.rows()["pending"] == []

    remove_sidecar(target)
    assert library.apply_sidecars([target]) == 1
    assert [row["name"] for row in library.rows()["pending"]] == ["no_gps.jpg"]


def test_library_prepares_thumbnails_on_multiple_threads(photo_dir, tmp_path, monkeypatch):
    """首次扫描的解码/编码要并行，否则上百张的新目录要等几分钟。"""
    import threading
    import time as _time

    seen = set()
    lock = threading.Lock()
    real = PhotoLibrary._prepare

    def slow_prepare(self, record, name):
        with lock:
            seen.add(threading.current_thread().name)
        _time.sleep(0.05)
        return real(self, record, name)

    # 多准备几张照片才有并行的空间
    for index in range(10):
        write_gps_photo(
            photo_dir / f"extra{index}.jpg",
            31.0 + index * 0.001,
            121.0 + index * 0.001,
            datetime(2024, 5, 1, 14, index, 0),
        )

    monkeypatch.setattr(PhotoLibrary, "_prepare", slow_prepare)
    library = _library(photo_dir, tmp_path)
    library.refresh()

    assert len(seen) > 1


def test_groups_are_cached_by_version(photo_dir, tmp_path, monkeypatch):
    """分组推断要好几秒，同一个版本不该每次请求都重算。"""
    import photonmap.server as server_module

    calls = []
    real = server_module.build_groups

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(server_module, "build_groups", counting)
    library = PhotoLibrary(photo_dir, tmp_path / "files")
    library.refresh()
    first = library.groups()
    second = library.groups()
    assert first == second
    assert len(calls) == 1

    # 写了一张照片 → 版本号变了 → 重新推断
    target = Path(photo_dir) / "no_gps.jpg"
    write_sidecar(target, 30.0, 120.0)
    library.apply_sidecars([target])
    library.groups()
    assert len(calls) == 2


def test_groups_expose_folder(photo_dir, tmp_path):
    """分组带上照片所在文件夹，侧栏可以按「同一地点（相册）」合并。"""
    album = photo_dir / "albums" / "trip"
    write_gps_photo(album / "a.jpg", 31.0, 121.0, datetime(2024, 5, 1, 10, 0, 0))
    write_timed_photo(album / "b.jpg", datetime(2024, 5, 1, 10, 30, 0))
    library = _library(photo_dir, tmp_path)
    library.refresh()
    folders = {group["folder"].replace("\\", "/") for group in library.groups()}
    assert "albums/trip" in folders


def test_rows_include_folder(photo_dir, tmp_path):
    """每行带上照片所在文件夹：导入对话框要拿它当默认目标目录。"""
    album = photo_dir / "trip"
    write_gps_photo(album / "IMG_1000.jpg", 31.3, 121.7, datetime(2024, 5, 4, 9, 0, 0))
    write_timed_photo(album / "nogps.jpg", datetime(2024, 5, 4, 9, 5, 0))
    library = _library(photo_dir, tmp_path)
    library.refresh()

    rows = {row["name"]: row for row in library.rows()["photos"]}
    assert rows["IMG_1000.jpg"]["folder"] == "trip"
    assert rows["IMG_0001.jpg"]["folder"] == ""
    pending = {row["name"]: row for row in library.rows()["pending"]}
    assert pending["nogps.jpg"]["folder"] == "trip"


def test_rows_keep_folder_across_coord_systems(photo_dir, tmp_path):
    """前端总是带 ?system= 取照片，换算基准时不能把 folder 弄丢。"""
    album = photo_dir / "trip"
    write_gps_photo(album / "IMG_1000.jpg", 31.3, 121.7, datetime(2024, 5, 4, 9, 0, 0))
    library = _library(photo_dir, tmp_path)
    library.refresh()

    rows = {row["name"]: row for row in library.rows("gcj02")["photos"]}
    assert rows["IMG_1000.jpg"]["folder"] == "trip"


def test_library_supports_multiple_roots(tmp_path):
    """一个库可以同时看多个照片目录，文件夹标签带根目录名。"""
    first = tmp_path / "album_a"
    second = tmp_path / "album_b"
    write_gps_photo(first / "a.jpg", 31.0, 121.0, datetime(2024, 5, 1, 10, 0, 0))
    write_gps_photo(second / "sub" / "b.jpg", 30.0, 120.0, datetime(2024, 5, 2, 10, 0, 0))
    write_timed_photo(second / "sub" / "c.jpg", datetime(2024, 5, 2, 10, 30, 0))

    library = PhotoLibrary([first, second], tmp_path / "files")
    assert library.refresh() is True
    rows = library.rows()
    assert sorted(row["name"] for row in rows["photos"]) == ["a.jpg", "b.jpg"]
    assert [row["name"] for row in rows["pending"]] == ["c.jpg"]
    folders = {group["folder"] for group in library.groups()}
    assert "album_a" in folders
    assert "album_b/sub" in folders  # 目录分隔符按平台


def test_same_named_roots_get_distinct_labels(tmp_path):
    """两个同名根目录（a/photos、b/photos）的文件夹标签不能撞车。"""
    first = tmp_path / "a" / "photos"
    second = tmp_path / "b" / "photos"
    write_gps_photo(first / "one.jpg", 31.0, 121.0, datetime(2024, 5, 1, 10, 0, 0))
    write_gps_photo(second / "two.jpg", 30.0, 120.0, datetime(2024, 5, 2, 10, 0, 0))
    library = PhotoLibrary([first, second], tmp_path / "files")
    library.refresh()
    labels = {group["folder"] for group in library.groups()}
    assert len(labels) == 2
    assert any("#1" in label or "#2" in label for label in labels)


def test_rows_snapshot_returns_version_and_token(photo_dir, tmp_path):
    """版本号给前端判断要不要重画，数据代号给缓存判断能不能复用。"""
    library = _library(photo_dir, tmp_path)
    library.refresh()

    version, token, data = library.rows_snapshot()
    assert version == library.version
    assert token >= 1
    assert len(data["photos"]) == 3
    assert len(data["pending"]) == 1


def test_rows_snapshot_token_changes_with_rows(photo_dir, tmp_path):
    """行内容变了（哪怕版本号没动），代号必须跟着变。"""
    library = _library(photo_dir, tmp_path)
    library.refresh()
    _, before, _ = library.rows_snapshot()

    row = library.rows()["photos"][0]
    library.set_video_thumb(
        row["key"], tmp_path / "files" / "thumbs" / "x.jpg", tmp_path / "files" / "markers" / "x.jpg"
    )
    _, after, _ = library.rows_snapshot()
    assert after > before


def test_rows_snapshot_shifted_cache_matches_direct_conversion(photo_dir, tmp_path):
    """非库基准走缓存，结果要和每次现算的一致。"""
    library = _library(photo_dir, tmp_path)
    library.refresh()

    _, _, first = library.rows_snapshot("gcj02")
    _, _, second = library.rows_snapshot("gcj02")
    assert first["photos"] == second["photos"]

    origin = library.rows("wgs84")["photos"][0]
    shifted = library.rows("gcj02")["photos"][0]
    expected = coords.convert(origin["lat"], origin["lon"], "gcj02", source="wgs84")
    assert abs(shifted["lat"] - expected[0]) < 1e-6
    assert abs(shifted["lon"] - expected[1]) < 1e-6
