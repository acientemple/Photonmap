# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：无控制台的 PhotonMap（onedir：dist\\PhotonMap\\）。

用法（仓库根目录）：.venv/Scripts/python.exe -m PyInstaller packaging/photonmap.spec
"""

from pathlib import Path

import os

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "photonmap" / "templates"), "photonmap/templates")],
    hiddenimports=["piexif", "pillow_heif"],
    excludes=["anthropic", "pytest", "_pytest"],
)

# ffmpeg 一起打进包里：HEVC 的 livp（vivo 拍的动图）要转成 H.264
# 浏览器才播得出来，靠用户自己装 ffmpeg 不现实（用户多半没装）。
# 二进制有 100MB，是这个包体变大的主因；去掉这一段 exe 会小一半，
# 但 HEVC 动图就播不了（用户自己装了 ffmpeg 的话仍然能用）。
_ffmpeg_datas, _ffmpeg_binaries, _ffmpeg_hidden = collect_all("imageio_ffmpeg")


def _as_toc(entries, typecode):
    """collect_* 给的是 (src, dest_dir)，PyInstaller 要的是 (dest, src, typecode)。"""
    out = []
    for src, dest in entries:
        if src.lower().endswith(".py") or "dist-info" in src.lower():
            continue  # .py 已经是模块，dist-info 只是安装元数据
        if os.path.isdir(src):
            out.append((dest, src, typecode))
        else:
            out.append((os.path.join(dest, os.path.basename(src)), src, typecode))
    return out


a.datas += _as_toc(_ffmpeg_datas, "DATA")
a.binaries += _as_toc(_ffmpeg_binaries, "BINARY")
a.hiddenimports += _ffmpeg_hidden

# libx265 **不能删**：pillow_heif 的 _pillow_heif.pyd 在导入时就要加载它，
# 缺了它连 HEIC/LIVP 解码都起不来（灯箱大图直接 500）。
# PIL._avif 是 AVIF 支持，扫描器根本不收 .avif，可以安全剔除。
_DROP_BINARIES = ("_avif",)
a.binaries = [
    entry for entry in a.binaries
    if not any(part in entry[0].lower() for part in _DROP_BINARIES)
]

# 文档不参与运行，别打进包里
a.datas = [entry for entry in a.datas if not entry[0].lower().endswith(".md")]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    name="PhotonMap",
    icon=str(ROOT / "packaging" / "app.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    console=False,
    upx=False,
    exclude_binaries=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="PhotonMap",
    upx=False,
)
