"""从 MOV/MP4 里读地理坐标与拍摄时间，只用标准库。

只按 box 的 size 跳读，绝不读 `mdat`（视频正文可能上 GB）：

- GPS 常见位置：`moov/udta/©xyz`，值是一个 ISO 6709 字符串；
- iOS 还会写在 `moov/meta/ilst` 的 `com.apple.quicktime.location.ISO6709`；
- 拍摄时间取 `moov/mvhd` 的 creation_time（1904 纪元）。
"""

from __future__ import annotations

import io
import re
import struct
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# 1904-01-01 到 1970-01-01 之间的秒数
_QT_EPOCH_OFFSET = 2082844800

# ±DD.DDDD±DDD.DDDD[±AAA.AAA]/  —— 纬度在前、经度在后、海拔可选
_ISO6709_RE = re.compile(
    r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)(?:([+-]\d+(?:\.\d+)?))?/?$"
)


@dataclass(frozen=True)
class VideoLocation:
    lat: float
    lon: float
    altitude: float | None = None
    taken_at: datetime | None = None


def parse_iso6709(text: str) -> tuple[float, float, float | None] | None:
    """解析 ISO 6709 坐标串；格式不对或超出范围返回 None。"""
    if not text:
        return None
    match = _ISO6709_RE.match(text.strip())
    if not match:
        return None
    lat = float(match.group(1))
    lon = float(match.group(2))
    altitude = float(match.group(3)) if match.group(3) else None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon, altitude


def _iter_boxes(fp, start: int, end: int):
    """逐个产出 (type, payload_start, payload_end)，按 size 跳过不关心的内容。"""
    pos = start
    while pos + 8 <= end:
        fp.seek(pos)
        header = fp.read(8)
        if len(header) < 8:
            return
        size, typ = struct.unpack(">I4s", header)
        header_len = 8
        if size == 1:
            large = fp.read(8)
            if len(large) < 8:
                return
            size = struct.unpack(">Q", large)[0]
            header_len = 16
        elif size == 0:
            size = end - pos
        if size < header_len or pos + size > end:
            return
        yield typ, pos + header_len, pos + size
        pos += size


def _data_text(fp, start: int, end: int) -> str | None:
    """从一个 data box 的 payload 里取字符串（前 8 字节是类型标志与 locale）。"""
    length = end - start
    if length <= 8 or length > 4096:
        return None
    fp.seek(start + 8)
    raw = fp.read(length - 8)
    return raw.decode("utf-8", "ignore").strip("\x00")


def _xyz_text(fp, start: int, end: int) -> str | None:
    """`©xyz` 的 payload 是一个 data box。"""
    for typ, inner_start, inner_end in _iter_boxes(fp, start, end):
        if typ == b"data":
            return _data_text(fp, inner_start, inner_end)
    return None


def _collect_data_texts(fp, start: int, end: int, depth: int = 0) -> list[str]:
    """递归收集容器里的 data 文本（用于 meta/ilst）。

    ilst 下面是「编号 item box」，盒子类型不是固定名字，所以对未知容器也向下
    走一层。限制深度，免得构造出来的文件把解析器递归到爆栈。
    """
    texts: list[str] = []
    if depth > 4:
        return texts
    for typ, inner_start, inner_end in _iter_boxes(fp, start, end):
        if typ == b"data":
            text = _data_text(fp, inner_start, inner_end)
            if text:
                texts.append(text)
        else:
            texts.extend(_collect_data_texts(fp, inner_start, inner_end, depth + 1))
    return texts


def _search_udta(fp, start: int, end: int) -> str | None:
    for typ, inner_start, inner_end in _iter_boxes(fp, start, end):
        if typ == b"\xa9xyz":
            text = _xyz_text(fp, inner_start, inner_end)
            if text:
                return text
    return None


def _search_meta(fp, start: int, end: int) -> str | None:
    """meta 的布局有两种：ISO 的 FullBox（带 4 字节 version/flags），
    以及 QuickTime/vivo 常见的「直接就是子 box」。两种都试一遍。"""
    for offset in (0, 4):
        for typ, inner_start, inner_end in _iter_boxes(fp, start + offset, end):
            if typ in (b"ilst", b"keys"):
                for text in _collect_data_texts(fp, inner_start, inner_end):
                    if parse_iso6709(text):
                        return text
    return None


def _read_creation_time(fp, start: int, end: int) -> datetime | None:
    fp.seek(start)
    version_flags = fp.read(4)
    if len(version_flags) < 4:
        return None
    if version_flags[0] == 1:
        raw = fp.read(8)
        if len(raw) < 8:
            return None
        value = struct.unpack(">Q", raw)[0]
    else:
        raw = fp.read(4)
        if len(raw) < 4:
            return None
        value = struct.unpack(">I", raw)[0]
    # 0 与 1904 纪元本身都表示「没有时间」
    unix = value - _QT_EPOCH_OFFSET
    if unix <= 0:
        return None
    try:
        return datetime.fromtimestamp(unix)  # 转成本地 naive 时间，与 EXIF 对齐
    except (OverflowError, OSError, ValueError):
        return None


def _scan_stream(fp, size: int) -> tuple[str | None, datetime | None]:
    for typ, start, end in _iter_boxes(fp, 0, size):
        if typ != b"moov":
            continue
        coords: str | None = None
        created: datetime | None = None
        for inner_typ, inner_start, inner_end in _iter_boxes(fp, start, end):
            if inner_typ == b"mvhd":
                created = _read_creation_time(fp, inner_start, inner_end)
            elif inner_typ == b"udta":
                text = _search_udta(fp, inner_start, inner_end)
                if text:
                    coords = text
            elif inner_typ == b"meta":
                if coords is None:
                    text = _search_meta(fp, inner_start, inner_end)
                    if text:
                        coords = text
        return coords, created
    return None, None


def _build_location(coords: str | None, created: datetime | None) -> VideoLocation | None:
    if not coords:
        return None
    parsed = parse_iso6709(coords)
    if not parsed:
        return None
    lat, lon, altitude = parsed
    return VideoLocation(lat=lat, lon=lon, altitude=altitude, taken_at=created)


def read_video_location(path: Path) -> VideoLocation | None:
    """读视频的坐标与拍摄时间；读不出来返回 None，从不抛异常。"""
    path = Path(path)
    try:
        with path.open("rb") as fp:
            coords, created = _scan_stream(fp, path.stat().st_size)
    except (OSError, struct.error, ValueError):
        return None
    return _build_location(coords, created)


def read_video_location_bytes(data: bytes) -> VideoLocation | None:
    """同上，但直接读内存里的字节（livp 内嵌视频用）。"""
    try:
        coords, created = _scan_stream(io.BytesIO(data), len(data))
    except (struct.error, ValueError):
        return None
    return _build_location(coords, created)


def _read_stsd_info(fp, start: int, end: int):
    """stsd 是 FullBox：跳过 4 字节 version/flags + 4 字节 entry_count。
    第一个样本描述的 type 是编码；VisualSampleEntry 的宽高在 payload 偏移 24/26。"""
    if end - start < 8:
        return None
    for typ, inner_start, inner_end in _iter_boxes(fp, start + 8, end):
        codec = typ.decode("ascii", "ignore").lower()
        width = height = 0
        if inner_end - inner_start >= 28:
            fp.seek(inner_start + 24)
            raw = fp.read(4)
            if len(raw) == 4:
                width, height = struct.unpack(">HH", raw)
        return codec, width, height
    return None


def _find_stsd_info(fp, start: int, end: int, depth: int = 0):
    if depth > 8:
        return None
    for typ, inner_start, inner_end in _iter_boxes(fp, start, end):
        if typ == b"stsd":
            info = _read_stsd_info(fp, inner_start, inner_end)
            if info:
                return info
            continue
        info = _find_stsd_info(fp, inner_start, inner_end, depth + 1)
        if info:
            return info
    return None


# 视频轨在 mdia/hdlr 里标着 'vide'
_VIDEO_HANDLER = b"vide"
# 文件没写 hdlr 时，靠编码名挑出视频轨（音频编码不在这个表里）
_KNOWN_VIDEO_CODECS = {
    "avc1", "avc3", "hvc1", "hev1", "vp08", "vp09", "av01", "mp4v",
}


def _trak_info(fp, start: int, end: int):
    """读一条轨道：返回 (handler 类型, stsd 的编码与宽高)。

    层级是 trak → mdia → {hdlr, minf}，minf → stbl → stsd。
    """
    handler = None
    minf = None
    for typ, s, e in _iter_boxes(fp, start, end):
        if typ != b"mdia":
            continue
        for t2, s2, e2 in _iter_boxes(fp, s, e):
            if t2 == b"hdlr" and e2 - s2 >= 12:
                fp.seek(s2 + 8)
                handler = fp.read(4)
            elif t2 == b"minf":
                minf = (s2, e2)
    info = None
    if minf is not None:
        for t3, s3, e3 in _iter_boxes(fp, minf[0], minf[1]):
            if t3 != b"stbl":
                continue
            for t4, s4, e4 in _iter_boxes(fp, s3, e3):
                if t4 == b"stsd":
                    info = _read_stsd_info(fp, s4, e4)
                    break
            break
    return handler, info


def _video_info(path: Path):
    """读视频轨的编码与宽高。

    **不能**取 moov 里第一个 stsd：很多手机录的视频把音轨排在前面
    （vivo 的 livp 就是 mp4a 在前、avc1 在后），那样读到的是音频编码，
    会误判成「不是 H.264」而白白走一遍转码 —— 没有 ffmpeg 就干脆播不出来。
    """
    path = Path(path)
    try:
        size = path.stat().st_size
        with path.open("rb") as fp:
            for typ, start, end in _iter_boxes(fp, 0, size):
                if typ != b"moov":
                    continue
                return _pick_video_track(fp, start, end)
    except (OSError, struct.error, ValueError):
        return None
    return None


def _pick_video_track(fp, start: int, end: int):
    """在 moov 里挑出视频轨那条的 (编码, 宽, 高)。"""
    first = None
    known = None
    for t2, s2, e2 in _iter_boxes(fp, start, end):
        if t2 != b"trak":
            continue
        handler, info = _trak_info(fp, s2, e2)
        if not info:
            continue
        if handler == _VIDEO_HANDLER:
            return info
        if first is None:
            first = info
        if known is None and info[0] in _KNOWN_VIDEO_CODECS:
            known = info
    return known or first


def video_codec(path: Path) -> str | None:
    """读视频的编码（如 "avc1" / "hvc1"）；读不到返回 None。"""
    info = _video_info(path)
    return info[0] if info else None


def video_dimensions(path: Path) -> tuple[int, int] | None:
    """读视频的画面尺寸；读不到或为 0 返回 None。"""
    info = _video_info(path)
    if not info or not info[1] or not info[2]:
        return None
    return info[1], info[2]


# 未压缩 PCM 音频：浏览器对「MP4 + PCM」这种组合支持很差，往往只出声不出画
_PCM_CODECS = {b"lpcm", b"sowt", b"twos", b"in24", b"in32", b"fl32", b"fl64"}


def _collect_stsd_codecs(fp, start: int, end: int, depth: int = 0, out=None) -> list[bytes]:
    if out is None:
        out = []
    if depth > 8:
        return out
    for typ, inner_start, inner_end in _iter_boxes(fp, start, end):
        if typ == b"stsd":
            if inner_end - inner_start >= 8:
                for codec, _s, _e in _iter_boxes(fp, inner_start + 8, inner_end):
                    out.append(codec)
                    break
            continue
        _collect_stsd_codecs(fp, inner_start, inner_end, depth + 1, out)
    return out


def has_pcm_audio(path: Path) -> bool:
    """音频轨是未压缩 PCM 时返回 True（这种视频交给浏览器多半只有声音）。"""
    path = Path(path)
    try:
        size = path.stat().st_size
        with path.open("rb") as fp:
            for typ, start, end in _iter_boxes(fp, 0, size):
                if typ == b"moov":
                    codecs = _collect_stsd_codecs(fp, start, end)
                    return any(codec in _PCM_CODECS for codec in codecs)
    except (OSError, struct.error, ValueError):
        return False
    return False


@dataclass(frozen=True)
class VideoInfo:
    """视频的基本信息：视频轨的编码与宽高，外加音频轨是不是未压缩 PCM。"""

    codec: str | None = None
    width: int = 0
    height: int = 0
    pcm_audio: bool = False

    @property
    def dimensions(self) -> tuple[int, int] | None:
        if not self.width or not self.height:
            return None
        return self.width, self.height


# 视频探测结果缓存：同一个文件重复问（播放、缩略图、转码判断）没必要反复开文件。
# key 是路径，值是 ((修改时间, 文件大小), 结果)；文件被改写后时间变了，缓存自然失效。
_VIDEO_CACHE: "OrderedDict[str, tuple[tuple[int, int], VideoInfo]]" = OrderedDict()
_VIDEO_CACHE_MAX = 256
_VIDEO_CACHE_LOCK = threading.Lock()


def _scan_video(path: Path) -> VideoInfo:
    """扫一遍文件，把视频轨和音频轨的信息一次拿全。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as fp:
            for typ, start, end in _iter_boxes(fp, 0, size):
                if typ != b"moov":
                    continue
                track = _pick_video_track(fp, start, end)
                codecs = _collect_stsd_codecs(fp, start, end)
                pcm = any(codec in _PCM_CODECS for codec in codecs)
                if track:
                    return VideoInfo(
                        codec=track[0],
                        width=track[1] or 0,
                        height=track[2] or 0,
                        pcm_audio=pcm,
                    )
                return VideoInfo(pcm_audio=pcm)
    except (OSError, struct.error, ValueError):
        return VideoInfo()
    return VideoInfo()


def probe_video(path: Path) -> VideoInfo:
    """一次扫描拿到视频轨编码、宽高和音频类型。

    以前判断「能不能直接播」要分别问三次（编码、尺寸、有没有 PCM 音频），
    每问一次就把 MP4 的 box 树重扫一遍；合成一次扫描，文件也只开一次。
    """
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return VideoInfo()
    stamp = (stat.st_mtime_ns, stat.st_size)
    key = str(path)
    with _VIDEO_CACHE_LOCK:
        cached = _VIDEO_CACHE.get(key)
        if cached is not None:
            if cached[0] == stamp:
                _VIDEO_CACHE.move_to_end(key)
                return cached[1]
    info = _scan_video(path)
    with _VIDEO_CACHE_LOCK:
        _VIDEO_CACHE[key] = (stamp, info)
        _VIDEO_CACHE.move_to_end(key)
        while len(_VIDEO_CACHE) > _VIDEO_CACHE_MAX:
            _VIDEO_CACHE.popitem(last=False)
    return info
