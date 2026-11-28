# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：无控制台的 PhotonMap（onedir：dist\\PhotonMap\\）。

用法（仓库根目录）：.venv/Scripts/python.exe -m PyInstaller packaging/photonmap.spec
"""

from pathlib import Path

import os

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent

a = Analysis(
    [
        str(ROOT / "packaging" / "entry.py"),
        str(ROOT / "packaging" / "cli_entry.py"),
    ],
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

# 两个入口共用一份 PYZ：
#   PhotonMap.exe     —— 无控制台的图形界面（双击用）
#   PhotonMapCli.exe  —— 有控制台的命令行（scan / export / serve / locate / yike）
# GUI 那个的 launcher 只把第一个参数当目录，跑不了子命令；命令行走后者。
#
# 注意：运行时钩子（pyi_rth__*，比如 pyi_rth__tkinter 负责设 TCL_LIBRARY）
# 也混在 a.scripts 里，不能只按脚本名挑——漏掉它们 tkinter 就会报
# "Can't find a usable init.tcl"。所以每个 exe 都要带上钩子。
def _runtime_hooks():
    return [s for s in a.scripts if str(s[0]).startswith("pyi_rth")]


def _scripts_for(name):
    return [s for s in a.scripts if os.path.basename(str(s[1])).lower() == name]


exe = EXE(
    pyz,
    _runtime_hooks() + _scripts_for("entry.py"),
    name="PhotonMap",
    icon=str(ROOT / "packaging" / "app.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    console=False,
    upx=False,
    exclude_binaries=True,
)
exe_cli = EXE(
    pyz,
    _runtime_hooks() + _scripts_for("cli_entry.py"),
    name="PhotonMapCli",
    icon=str(ROOT / "packaging" / "app.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    console=True,
    upx=False,
    exclude_binaries=True,
)
coll = COLLECT(
    exe,
    exe_cli,
    a.binaries,
    a.datas,
    name="PhotonMap",
    upx=False,
)
