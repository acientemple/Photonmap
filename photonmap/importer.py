"""把上传的图片安全地落进照片目录。

只管「校验 + 落盘」，不写坐标、不碰 HTTP：坐标由 server 用与 /api/locate
完全相同的一套（write_sidecar / write_exif_gps）写，路径校验与内容校验在这里。

这个模块是 photonmap 唯一一处「往用户目录里写新文件」的地方，
所以校验从严：文件名一律净化成纯 basename，目标目录必须仍在照片根目录之内，
内容必须真的能被解码成图片——只校验后缀的话，任何拿到 session 的页面
都能往照片目录里塞一个 virus.jpg（其实是个 exe）。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .fsutil import discard, replace_with_retry
from .imaging import open_image
from .scanner import IMAGE_EXTENSIONS

log = logging.getLogger(__name__)

# 单张原图上限。JSON + base64 传输会让体积涨 37%、且整份进内存，
# 这个上限是按「服务端内存峰值可接受」定的，不是按照片大小定的。
MAX_IMPORT_BYTES = 50 * 1024 * 1024

# 一次导入的张数上限（前端串行上传，这里只是给界面一个明确的批次上限）
MAX_IMPORT_BATCH = 50

# Windows 保留设备名：写 CON.jpg / NUL.heic 会有奇怪行为，直接拒
_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{index}" for prefix in ("com", "lpt") for index in range(1, 10)
}

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")

_UNIQUE_PATH_LIMIT = 10000


def safe_filename(name: str) -> str:
    """把浏览器给的文件名净化成纯 basename；不合法就抛 ValueError。

    浏览器的 input[type=file] 给的是 "C:\\fakepath\\a.jpg" 这种形式，
    但也可能有人手工构造 "../../evil.jpg"，所以两种分隔符都要切。
    含控制字符（尤其是 NUL）的一律拒绝，不做静默剔除——那是攻击信号，
    剔掉之后反而看不出来原本想干什么。
    """
    text = str(name or "").replace("\\", "/")
    base = text.rsplit("/", 1)[-1]
    if _CONTROL_CHARS.search(base):
        raise ValueError(f"文件名含非法字符：{name!r}")
    # Windows 不允许结尾的点和空格，先去掉再判空
    base = base.strip().strip(".")
    if not base:
        raise ValueError("文件名为空")
    if Path(base).stem.lower() in _RESERVED:
        raise ValueError(f"文件名是 Windows 保留设备名：{base}")
    return base


def unique_path(folder: Path, name: str) -> Path:
    """目标目录里已有同名文件时加 (1) (2)… 后缀，与资源管理器一致。

    绝不覆盖已有文件——导入的照片和用户的原图撞名时，
    覆盖掉的是不可恢复的那一份。
    """
    folder = Path(folder)
    target = folder / name
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(1, _UNIQUE_PATH_LIMIT + 1):
        candidate = folder / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise ValueError(f"同名文件太多，无法为 {name} 找到可用文件名")


def resolve_subfolder(root: Path, sub: str = "") -> Path:
    """把「照片根目录 + 可选子路径」解析成真实目录，并校验仍在 root 之内。

    子目录不存在就创建（用户手工删掉过整个相册时，导入不该直接失败）。
    绝对路径形式与 ".." 一律提前拒掉，不靠 resolve 之后的比对兜底；
    resolve 之后仍再校验一次，挡掉符号链接 / junction 把子路径指到外面的情况。
    """
    root = Path(root).resolve()
    text = str(sub or "").strip()
    if not text:
        return root
    normalized = text.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX.match(normalized):
        raise ValueError(f"子文件夹不能是绝对路径：{sub!r}")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError(f"子文件夹不能包含 ..：{sub!r}")
    if not parts:
        return root
    target = root.joinpath(*parts)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"无法创建子文件夹：{exc}") from exc
    resolved = target.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"子文件夹超出了照片目录：{sub!r}")
    return resolved


def import_photo(data: bytes, name: str, folder: Path) -> Path:
    """校验内容确实是图片，原子写入 folder，返回最终路径。

    临时文件名保留真实扩展名（<stem>.part<suffix>）：imaging.open_image()
    按 .livp 后缀分派到 zip 解包，写成 ".livp.part" 就走不进那个分支了。
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("文件内容必须是字节")
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError(f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)}MB 上限")

    filename = safe_filename(name)
    suffix = Path(filename).suffix.lower()
    if suffix not in IMAGE_EXTENSIONS:
        raise ValueError(f"不支持的文件类型：{suffix or '（无扩展名）'}")

    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"无法创建目标目录：{exc}") from exc

    target = unique_path(folder, filename)
    temp = target.with_name(target.stem + ".part" + target.suffix)
    try:
        temp.write_bytes(bytes(data))
    except OSError as exc:
        discard(temp)
        raise ValueError(f"写入失败：{exc}") from exc

    # 内容校验：打得开、且能完整解码，才算是一张图片。
    # 顺便挡掉云盘只同步了一半的文件。
    try:
        with open_image(temp) as image:
            image.load()
    except Exception as exc:
        discard(temp)
        raise ValueError("不是可识别的图片") from exc

    try:
        replace_with_retry(temp, target)
    except OSError as exc:
        discard(temp)
        raise ValueError(f"写入失败：{exc}") from exc
    log.info("已导入：%s", target)
    return target
