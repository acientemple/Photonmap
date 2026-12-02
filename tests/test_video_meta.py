"""视频元数据解析：ISO 6709 坐标与 QuickTime box 遍历。"""

from datetime import datetime

from conftest import write_gps_photo, write_mov
from photonmap.exif_reader import read_photo
from photonmap.scanner import MEDIA_EXTENSIONS, scan_directory
from photonmap.video_meta import parse_iso6709, read_video_location


def test_parse_iso6709_basic():
    assert parse_iso6709("+30.1234+120.5678/") == (30.1234, 120.5678, None)


def test_parse_iso6709_with_altitude():
    lat, lon, alt = parse_iso6709("+30.1234+120.5678+005.000/")
    assert round(lat, 4) == 30.1234
    assert round(lon, 4) == 120.5678
    assert round(alt, 3) == 5.0


def test_parse_iso6709_rejects_garbage():
    assert parse_iso6709("not a location") is None
    assert parse_iso6709("+999.0+120.0/") is None


def test_read_video_location_from_xyz(tmp_path):
    path = write_mov(
        tmp_path / "a.mov", 30.1234, 120.5678, taken_at=datetime(2024, 5, 1, 12, 0, 0)
    )
    loc = read_video_location(path)
    assert loc is not None
    assert round(loc.lat, 4) == 30.1234
    assert round(loc.lon, 4) == 120.5678
    assert loc.taken_at is not None


def test_read_video_location_none_when_no_coords(tmp_path):
    path = write_mov(tmp_path / "b.mov", 0, 0, with_location=False)
    assert read_video_location(path) is None


def test_read_video_location_skips_huge_mdat(tmp_path):
    path = write_mov(
        tmp_path / "c.mov", 30.1234, 120.5678, extra_mdat_bytes=2_000_000
    )
    loc = read_video_location(path)
    assert loc is not None and round(loc.lat, 4) == 30.1234


def test_read_video_location_handles_64bit_box_size(tmp_path):
    path = write_mov(
        tmp_path / "d.mov", 30.1234, 120.5678, extra_mdat_bytes=1024, mdat_64bit=True
    )
    loc = read_video_location(path)
    assert loc is not None and round(loc.lat, 4) == 30.1234


def test_read_video_location_bad_file_returns_none(tmp_path):
    path = tmp_path / "broken.mov"
    path.write_bytes(b"not a movie at all")
    assert read_video_location(path) is None


def test_read_video_location_from_apple_meta(tmp_path):
    """meta 直接是子 box（QuickTime/vivo 常见）。"""
    path = write_mov(tmp_path / "m.mov", 22.5431, 114.0579, via_meta=True)
    loc = read_video_location(path)
    assert loc is not None
    assert round(loc.lat, 4) == 22.5431
    assert round(loc.lon, 4) == 114.0579


def test_read_video_location_from_apple_meta_fullbox(tmp_path):
    """ISO 风格的 meta 是 FullBox，带 4 字节 version/flags。"""
    path = write_mov(
        tmp_path / "m2.mov", 22.5431, 114.0579, via_meta=True, meta_fullbox=True
    )
    loc = read_video_location(path)
    assert loc is not None
    assert round(loc.lat, 4) == 22.5431


def test_video_codec_reads_stsd(tmp_path):
    from photonmap.video_meta import video_codec

    assert video_codec(write_mov(tmp_path / "a.mov", 1, 2, codec=b"hvc1")) == "hvc1"
    assert video_codec(write_mov(tmp_path / "b.mov", 1, 2, codec=b"avc1")) == "avc1"


def test_video_codec_none_when_absent(tmp_path):
    from photonmap.video_meta import video_codec

    assert video_codec(write_mov(tmp_path / "c.mov", 1, 2)) is None


def test_video_codec_ignores_audio_track_first(tmp_path):
    """音轨排在视频轨前面时，不能把音频编码当成视频编码。

    vivo 的 livp 就是这种结构：音轨（mp4a）在前，视频轨（avc1）在后。
    取错轨道会误判成「不是 H.264」，白白走一遍转码 —— 没有 ffmpeg 就播不出来。
    """
    from photonmap.video_meta import video_codec, video_dimensions

    path = write_mov(
        tmp_path / "audio_first.mov",
        1,
        2,
        codec=b"avc1",
        width=1920,
        height=1080,
        audio_codec=b"mp4a",
        audio_first=True,
        video_handler=b"vide",
        audio_handler=b"soun",
    )
    assert video_codec(path) == "avc1"
    assert video_dimensions(path) == (1920, 1080)


def test_video_codec_falls_back_to_known_video_codec(tmp_path):
    """文件没写 hdlr 时，退而求其次挑一个像视频编码的轨。"""
    from photonmap.video_meta import video_codec

    path = write_mov(
        tmp_path / "no_hdlr.mov",
        1,
        2,
        codec=b"avc1",
        audio_codec=b"mp4a",
        audio_first=True,
    )
    assert video_codec(path) == "avc1"


def test_video_dimensions(tmp_path):
    from photonmap.video_meta import video_dimensions

    path = write_mov(
        tmp_path / "dim.mov", 1, 2, codec=b"avc1", width=3840, height=2160
    )
    assert video_dimensions(path) == (3840, 2160)


def test_video_dimensions_none_without_video(tmp_path):
    from photonmap.video_meta import video_dimensions

    assert video_dimensions(write_mov(tmp_path / "nodim.mov", 1, 2)) is None


def test_has_pcm_audio(tmp_path):
    from photonmap.video_meta import has_pcm_audio

    pcm = write_mov(
        tmp_path / "pcm.mov", 1, 2, codec=b"avc1", audio_codec=b"lpcm"
    )
    assert has_pcm_audio(pcm) is True
    aac = write_mov(
        tmp_path / "aac.mov", 1, 2, codec=b"avc1", audio_codec=b"mp4a"
    )
    assert has_pcm_audio(aac) is False
    assert has_pcm_audio(write_mov(tmp_path / "silent.mov", 1, 2, codec=b"avc1")) is False


def test_video_filename_time_overrides_container(tmp_path):
    """转存后的容器时间可能被改错，时间格式的文件名优先。"""
    path = write_mov(
        tmp_path / "2026-08-25 133534.mov",
        30.0,
        120.0,
        taken_at=datetime(2020, 1, 1, 0, 0, 0),
    )
    record = read_photo(path)
    assert record.taken_at == datetime(2026, 8, 25, 13, 35, 34)


def test_scan_default_excludes_video(tmp_path):
    write_gps_photo(tmp_path / "a.jpg", 30.0, 120.0)
    write_mov(tmp_path / "b.mov", 30.0, 120.0)
    assert [p.name for p in scan_directory(tmp_path)] == ["a.jpg"]


def test_scan_media_includes_video(tmp_path):
    write_gps_photo(tmp_path / "a.jpg", 30.0, 120.0)
    write_mov(tmp_path / "b.mov", 30.0, 120.0)
    names = sorted(p.name for p in scan_directory(tmp_path, extensions=MEDIA_EXTENSIONS))
    assert names == ["a.jpg", "b.mov"]


def test_read_photo_video(tmp_path):
    path = write_mov(tmp_path / "b.mov", 30.1234, 120.5678)
    record = read_photo(path)
    assert record is not None
    assert record.kind == "video"
    assert round(record.lat, 4) == 30.1234


def test_read_photo_video_without_gps_is_skipped_even_with_fallback(tmp_path):
    path = write_mov(tmp_path / "c.mov", 0, 0, with_location=False)
    assert read_photo(path, fallback=(1.0, 2.0)) is None


def test_probe_video_gets_everything_in_one_scan(tmp_path):
    """一次扫描就该把编码、宽高、音频类型都拿到。"""
    from photonmap.video_meta import probe_video

    path = write_mov(
        tmp_path / "probe.mov",
        1,
        2,
        codec=b"avc1",
        width=1920,
        height=1080,
        audio_codec=b"lpcm",
    )
    info = probe_video(path)
    assert info.codec == "avc1"
    assert info.dimensions == (1920, 1080)
    assert info.pcm_audio is True


def test_probe_video_ignores_audio_track_first(tmp_path):
    """音轨排在前面时也要认得出视频轨。"""
    from photonmap.video_meta import probe_video

    path = write_mov(
        tmp_path / "a.mov",
        1,
        2,
        codec=b"avc1",
        width=1920,
        height=1080,
        audio_codec=b"mp4a",
        audio_first=True,
    )
    info = probe_video(path)
    assert info.codec == "avc1"
    assert info.dimensions == (1920, 1080)
    assert info.pcm_audio is False


def test_probe_video_follows_file_changes(tmp_path):
    """文件被改写后缓存要失效，不能拿旧结果糊弄。"""
    from photonmap.video_meta import probe_video

    path = write_mov(tmp_path / "c.mov", 1, 2, codec=b"avc1", width=640, height=480)
    assert probe_video(path).dimensions == (640, 480)
    # 换成另一个尺寸的文件：修改时间变了，缓存必须重算
    write_mov(tmp_path / "c.mov", 1, 2, codec=b"avc1", width=1280, height=720)
    import os

    os.utime(path, (0, 0))
    assert probe_video(path).dimensions == (1280, 720)


def test_probe_video_missing_file_is_empty(tmp_path):
    from photonmap.video_meta import probe_video

    info = probe_video(tmp_path / "nope.mov")
    assert info.codec is None
    assert info.dimensions is None
    assert info.pcm_audio is False
