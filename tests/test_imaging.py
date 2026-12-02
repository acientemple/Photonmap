"""图像解码路径的测试：降采样、方向校正、livp 视频落盘。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import piexif
from PIL import Image

from photonmap.imaging import (
    draft_downscale,
    extract_livp_video,
    extract_livp_video_to,
    fit_box,
    open_oriented,
    orient,
)


def _write_jpeg(path: Path, size=(4000, 3000), orientation: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (30, 90, 160))
    if orientation is None:
        img.save(path, "JPEG", quality=90)
        return path
    exif = {"0th": {piexif.ImageIFD.Orientation: orientation}}
    img.save(path, exif=piexif.dump(exif))
    return path


def test_fit_box_keeps_aspect():
    assert fit_box((4000, 3000), 320) == (320, 240)
    assert fit_box((3000, 4000), 320) == (240, 320)
    # 比目标还小的图不动
    assert fit_box((100, 80), 320) == (100, 80)
    # 正方形
    assert fit_box((1000, 1000), 200) == (200, 200)


def test_open_oriented_decodes_at_reduced_resolution(tmp_path):
    """给了 max_size 就该按小图解码，而不是把原图整个读进内存。"""
    src = _write_jpeg(tmp_path / "big.jpg")
    with open_oriented(src, max_size=320) as img:
        assert img.size[0] <= 640
        assert img.size[1] <= 640
        assert img.size[0] < 4000
    with open_oriented(src) as img:
        assert img.size == (4000, 3000)


def test_open_oriented_without_max_size_keeps_full_size(tmp_path):
    src = _write_jpeg(tmp_path / "big.jpg", size=(640, 480))
    with open_oriented(src) as img:
        assert img.size == (640, 480)


def test_orient_applies_exif_rotation(tmp_path):
    """EXIF 说是转 90°，打开时就该转过来。"""
    src = _write_jpeg(tmp_path / "rot.jpg", size=(400, 200), orientation=6)
    with open_oriented(src) as img:
        assert img.size == (200, 400)


def test_orient_without_orientation_keeps_size(tmp_path):
    src = _write_jpeg(tmp_path / "plain.jpg", size=(400, 200))
    with Image.open(src) as img:
        assert orient(img).size == (400, 200)


def test_draft_downscale_is_noop_for_unknown_format(tmp_path):
    path = tmp_path / "x.png"
    Image.new("RGB", (100, 100)).save(path)
    with Image.open(path) as img:
        # PNG 没有 draft，函数要老实返回 False 而不是抛异常
        assert draft_downscale(img, (50, 50)) is False


def test_extract_livp_video_to_writes_file(tmp_path):
    payload = b"fake-mov-bytes" * 100
    livp = tmp_path / "a.livp"
    with zipfile.ZipFile(livp, "w") as archive:
        archive.writestr("IMG.LIVE.jpg", b"jpeg")
        archive.writestr("IMG.LIVE.mov", payload)
    dest = tmp_path / "out" / "a.mov"
    assert extract_livp_video_to(livp, dest) is True
    assert dest.read_bytes() == payload
    # 跟整读进内存的那个接口结果一致
    assert extract_livp_video(livp) == payload


def test_extract_livp_video_to_without_video(tmp_path):
    livp = tmp_path / "b.livp"
    with zipfile.ZipFile(livp, "w") as archive:
        archive.writestr("IMG.LIVE.jpg", b"jpeg")
    assert extract_livp_video_to(livp, tmp_path / "b.mov") is False


def test_make_thumbnail_keeps_orientation(tmp_path):
    """缩略图的方向要和原图一致（EXIF 转 90° 的照片，缩略图也得是竖的）。"""
    from photonmap.thumbnail import make_thumbnail

    src = _write_jpeg(tmp_path / "rot.jpg", size=(400, 200), orientation=6)
    dest = tmp_path / "t.jpg"
    assert make_thumbnail(src, dest) is not None
    with Image.open(dest) as img:
        assert img.height > img.width


def test_make_square_thumbnail_is_square(tmp_path):
    from photonmap.thumbnail import make_square_thumbnail

    src = _write_jpeg(tmp_path / "rot.jpg", size=(400, 200), orientation=6)
    dest = tmp_path / "m.jpg"
    assert make_square_thumbnail(src, dest) is not None
    with Image.open(dest) as img:
        assert img.size == (96, 96)


def test_encode_full_image_caps_long_side(tmp_path):
    from photonmap.live import encode_full_image

    src = _write_jpeg(tmp_path / "big.jpg", size=(4000, 3000))
    data = encode_full_image(src)
    with Image.open(io.BytesIO(data)) as img:
        assert max(img.size) <= 2000
        assert img.size == (2000, 1500)
