"""ffmpeg 封装：抽帧与转码。"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from photonmap.ffmpeg_tools import extract_frame, get_ffmpeg, transcode_h264


def test_get_ffmpeg_returns_existing_path():
    path = get_ffmpeg()
    if not path:
        pytest.skip("no ffmpeg")
    assert Path(path).exists()


def test_get_ffmpeg_falls_back_to_path(monkeypatch, tmp_path):
    """imageio-ffmpeg 不可用时，退而用 PATH 里的系统 ffmpeg。"""
    import photonmap.ffmpeg_tools as tools

    fake = tmp_path / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    fake.write_bytes(b"")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)  # 让 import 失败
    monkeypatch.setattr(tools.shutil, "which", lambda name: str(fake))
    monkeypatch.setattr(tools, "_ffmpeg_path", False)  # 清掉进程内缓存

    assert tools.get_ffmpeg() == str(fake)


def test_get_ffmpeg_none_when_nothing_available(monkeypatch):
    """既没有 imageio-ffmpeg，PATH 里也没有 ffmpeg：返回 None（调用方降级）。"""
    import photonmap.ffmpeg_tools as tools

    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    monkeypatch.setattr(tools, "_ffmpeg_path", False)

    assert tools.get_ffmpeg() is None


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


def test_find_bundled_ffmpeg(tmp_path):
    """打包出来的 exe 里 ffmpeg 在包目录的 binaries/ 下，要能找到。"""
    from photonmap.ffmpeg_tools import _find_bundled_ffmpeg

    pkg = tmp_path / "imageio_ffmpeg"
    (pkg / "binaries").mkdir(parents=True)
    exe = pkg / "binaries" / "ffmpeg-win-x86_64-v9.0.2.exe"
    exe.write_bytes(b"stub")
    assert _find_bundled_ffmpeg(pkg) == str(exe)


def test_find_bundled_ffmpeg_missing(tmp_path):
    """没有 binaries 目录或目录里没有 ffmpeg 时返回 None。"""
    from photonmap.ffmpeg_tools import _find_bundled_ffmpeg

    assert _find_bundled_ffmpeg(tmp_path / "nothing") is None
    pkg = tmp_path / "imageio_ffmpeg"
    (pkg / "binaries").mkdir(parents=True)
    assert _find_bundled_ffmpeg(pkg) is None
