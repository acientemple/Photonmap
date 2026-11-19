"""livp（vivo Live Photo）容器里的视频提取。"""

from conftest import write_livp
from photonmap.imaging import extract_livp_video


def test_extract_livp_video(tmp_path):
    path = write_livp(tmp_path / "a.livp", 30.1, 120.2)
    data = extract_livp_video(path)
    assert data is not None
    assert b"moov" in data


def test_extract_livp_video_returns_none_without_video(tmp_path):
    import zipfile

    path = tmp_path / "b.livp"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("IMG.LIVE.jpg", b"not really a jpeg")
    assert extract_livp_video(path) is None


def test_livp_gps_from_embedded_video(tmp_path):
    """静态图没有 GPS、但内嵌视频有时，应该直接定位而不是进待确认。"""
    from photonmap.exif_reader import read_photo

    path = write_livp(tmp_path / "v.livp", 30.1234, 120.5678, static_gps=False)
    record = read_photo(path)
    assert record is not None
    assert round(record.lat, 4) == 30.1234
    assert round(record.lon, 4) == 120.5678
