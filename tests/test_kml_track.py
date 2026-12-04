# -*- coding: utf-8 -*-
"""KML 的带时间轨迹（gx:Track）。

Google Earth / 高德 / 百度都能拖时间轴看轨迹，但 gx:Track 是 Google 扩展，
不认它的软件会直接忽略这个 Placemark —— 所以同时保留一条普通 LineString。

**回归点**：gx:coord 是**逗号**分隔的，跟普通 LineString 的 coordinates
（空格分隔）不一样。导入侧早先按空白切，gx:Track 整条被读成空的。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from photonmap.exporters.kml import GX_NS, KML_NS, KmlExporter
from photonmap.models import PhotoRecord


def _photo(tmp_path: Path, name: str, lat: float, lon: float, taken=None) -> PhotoRecord:
    path = tmp_path / name
    path.write_bytes(b"x")   # 只要路径存在
    return PhotoRecord(
        path=path, lat=lat, lon=lon, taken_at=taken, kind="photo"
    )


def _export(tmp_path: Path, photos) -> str:
    out = tmp_path / "out"
    KmlExporter().export_kml_only(photos, out)
    return (out / "photos.kml").read_text(encoding="utf-8")


def test_kml_declares_gx_namespace(tmp_path):
    """gx 命名空间必须声明，否则 XML 解析器不认这个前缀。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 10, 0)),
    ]
    kml = _export(tmp_path, photos)
    assert "http://www.google.com/kml/ext/2.2" in kml


def test_kml_has_track_with_when_and_coord(tmp_path):
    """gx:Track 里 when 与 gx:coord 数量一致，且一一对应。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 11, 30)),
        _photo(tmp_path, "c.jpg", 32.0, 122.0, datetime(2024, 5, 3, 9, 15)),
    ]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)
    track = root.find(f".//{{{GX_NS}}}Track")
    assert track is not None, "应当有 gx:Track"

    whens = track.findall(f"{{{KML_NS}}}when")
    coords = track.findall(f"{{{GX_NS}}}coord")
    assert len(whens) == 3
    assert len(coords) == 3, "when 与 coord 必须一一对应"

    assert whens[0].text == "2024-05-01T10:00:00"
    assert whens[1].text == "2024-05-02T11:30:00"


def test_track_coords_are_lon_lat_alt(tmp_path):
    """gx:coord 的顺序是 lon,lat,alt（KML 约定）。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.5, 121.5, datetime(2024, 5, 2, 10, 0)),
    ]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)
    coords = root.findall(f".//{{{GX_NS}}}coord")
    first = [float(x) for x in coords[0].text.split(",")]
    second = [float(x) for x in coords[1].text.split(",")]
    assert first[0] == 120.0, "经度在前"
    assert first[1] == 30.0, "纬度在后"
    assert len(first) == 3, "第三个是海拔"
    assert second[0] == 121.5
    assert second[1] == 31.5


def test_track_sorted_by_taken_at(tmp_path):
    """轨迹点按拍摄时间排，不按传入顺序。"""
    photos = [
        _photo(tmp_path, "c.jpg", 32.0, 122.0, datetime(2024, 5, 3, 10, 0)),
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 10, 0)),
    ]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)
    whens = [w.text for w in root.findall(f".//{{{GX_NS}}}Track/{{{KML_NS}}}when")]
    assert whens == [
        "2024-05-01T10:00:00",
        "2024-05-02T10:00:00",
        "2024-05-03T10:00:00",
    ]


def test_keeps_plain_linestring_as_fallback(tmp_path):
    """不认 gx 扩展的软件还能看到普通轨迹线。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 10, 0)),
    ]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)
    lines = root.findall(f".//{{{KML_NS}}}LineString")
    assert lines, "应当还有一条普通 LineString 兜底"
    assert lines[0].find(f"{{{KML_NS}}}coordinates").text


def test_photos_without_time_stay_out_of_track_but_keep_plain_line(tmp_path):
    """没有拍摄时间的照片不进 Track（KML 的 Track 强制要求时间），
    但仍然出现在点位里，也仍然在普通轨迹线上。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 10, 0)),
        _photo(tmp_path, "c.jpg", 32.0, 122.0, None),
    ]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)

    whens = root.findall(f".//{{{GX_NS}}}Track/{{{KML_NS}}}when")
    assert len(whens) == 2, "只有两张有拍摄时间"

    coords = root.findall(f".//{{{GX_NS}}}Track/{{{GX_NS}}}coord")
    assert len(coords) == 2

    # 普通线包含全部三个点
    plain = root.find(f".//{{{KML_NS}}}LineString/{{{KML_NS}}}coordinates").text
    assert plain.count(" ") == 2, "普通轨迹线上有三个点"

    # 点位里三张都在
    assert len(root.findall(f".//{{{KML_NS}}}Point")) == 3


def test_single_photo_makes_no_track(tmp_path):
    """只有一张照片时不画轨迹（两点成线才有意义）。"""
    photos = [_photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0))]
    kml = _export(tmp_path, photos)
    root = ET.fromstring(kml)
    assert root.find(f".//{{{GX_NS}}}Track") is None
    assert root.find(f".//{{{KML_NS}}}LineString") is None


def test_no_route_option_skips_both(tmp_path):
    """--no-route 时两条线都不画。"""
    photos = [
        _photo(tmp_path, "a.jpg", 30.0, 120.0, datetime(2024, 5, 1, 10, 0)),
        _photo(tmp_path, "b.jpg", 31.0, 121.0, datetime(2024, 5, 2, 10, 0)),
    ]
    out = tmp_path / "out2"
    KmlExporter(with_route=False).export_kml_only(photos, out)
    root = ET.fromstring((out / "photos.kml").read_text(encoding="utf-8"))
    assert root.find(f".//{{{GX_NS}}}Track") is None
    assert root.find(f".//{{{KML_NS}}}LineString") is None
