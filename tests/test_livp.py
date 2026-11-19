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
