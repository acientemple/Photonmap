"""ffmpeg 封装：抽帧与转码。"""

import subprocess
from pathlib import Path

import pytest

from photonmap.ffmpeg_tools import extract_frame, get_ffmpeg, transcode_h264


def test_get_ffmpeg_returns_existing_path():
    path = get_ffmpeg()
    assert path is not None
    assert Path(path).exists()


def _make_video(ffmpeg: str, path: Path, seconds: float = 1.0) -> None:
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10",
            "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        check=True, timeout=120, capture_output=True,
    )


def test_extract_frame_from_real_video(tmp_path):
    ffmpeg = get_ffmpeg()
    if not ffmpeg:
        pytest.skip("no ffmpeg")
    src = tmp_path / "src.mp4"
    _make_video(ffmpeg, src)
    dst = tmp_path / "frame.jpg"
    assert extract_frame(src, dst) is True
    assert dst.exists() and dst.stat().st_size > 0


def test_transcode_h264_from_real_video(tmp_path):
    ffmpeg = get_ffmpeg()
    if not ffmpeg:
        pytest.skip("no ffmpeg")
    src = tmp_path / "src.mp4"
    _make_video(ffmpeg, src)
    dst = tmp_path / "out.mp4"
    assert transcode_h264(src, dst) is True
    assert dst.exists() and dst.stat().st_size > 0


def test_extract_frame_false_for_missing_source(tmp_path):
    assert extract_frame(tmp_path / "missing.mp4", tmp_path / "x.jpg") is False
