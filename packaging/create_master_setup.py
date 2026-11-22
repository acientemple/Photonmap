#!/usr/bin/env python3
"""
一键构建 PhotonMap 的 Windows 安装包（setup.exe）

流程：
  1. 检查 dist\\PhotonMap 目录版程序是否存在
  2. 检查 Inno Setup 编译器（ISCC.exe），没有就自动下载并静默安装
  3. 检查中文语言包，没有就自动下载
  4. 调用 ISCC 编译 packaging\\photonmap.iss
  5. 输出 dist\\PhotonMap_Setup_<版本>.exe

用法：
  python packaging\\create_master_setup.py
"""

import os
import sys
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

VERSION = "0.1.0"

# Inno Setup 官方安装包（GitHub 发布页，国内可访问）
INNO_SETUP_URLS = [
    "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe",
    "https://github.com/jrsoftware/issrc/releases/download/is-6_5_4/innosetup-6.5.4.exe",
]

# 非官方简体中文语言包
CHINESE_ISL_URLS = [
    "https://raw.githubusercontent.com/kira-96/Inno-Setup-Chinese-Simplified-Translation/master/ChineseSimplified.isl",
]

# 常见安装位置
ISCC_CANDIDATES = [
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    r"C:\temp\InnoSetup6\ISCC.exe",
]


def log(msg: str) -> None:
    print(msg, flush=True)


def download(urls, dest: Path, label: str) -> bool:
    """依次尝试多个 URL 下载到 dest"""
    for i, url in enumerate(urls, 1):
        log(f"  下载 {label} ({i}/{len(urls)}): {url}")
        try:
            with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f)
            if dest.stat().st_size > 1024:
                log(f"  下载完成: {dest.stat().st_size / 1024 / 1024:.1f} MB")
                return True
        except Exception as e:
            log(f"  失败: {e}")
    return False


def find_iscc():
    """查找 ISCC.exe"""
    # PATH 中
    found = shutil.which("ISCC")
    if found:
        return Path(found)
    # 常见路径
    for p in ISCC_CANDIDATES:
        if Path(p).exists():
            return Path(p)
    # 注册表 / 环境变量
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            p = Path(base) / "Inno Setup 6" / "ISCC.exe"
            if p.exists():
                return p
    return None


def install_inno_setup(install_dir: Path):
    """下载并静默安装 Inno Setup，返回 ISCC 路径"""
    log("未检测到 Inno Setup，正在自动下载安装...")
    installer = Path(tempfile.gettempdir()) / "innosetup_silent.exe"
    if not download(INNO_SETUP_URLS, installer, "Inno Setup"):
        log("错误: Inno Setup 下载失败，请检查网络后重试。")
        log("也可手动安装: https://jrsoftware.org/isdl.php")
        return None

    log(f"  静默安装到: {install_dir}")
    cmd = [
        str(installer),
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
        f"/DIR={install_dir}",
    ]
    try:
        subprocess.run(cmd, check=True, timeout=300)
    except Exception as e:
        log(f"  安装失败: {e}")
        return None

    iscc = install_dir / "ISCC.exe"
    if iscc.exists():
        log("  Inno Setup 安装成功")
        return iscc
    log("  错误: 安装后仍未找到 ISCC.exe")
    return None


def ensure_chinese_isl(iscc: Path) -> None:
    """确保中文语言包存在"""
    lang_dir = iscc.parent / "Languages"
    isl = lang_dir / "ChineseSimplified.isl"
    if isl.exists():
        return
    log("  未找到中文语言包，正在下载...")
    lang_dir.mkdir(parents=True, exist_ok=True)
    if not download(CHINESE_ISL_URLS, isl, "中文语言包"):
        log("  警告: 中文语言包下载失败，将回退为英文界面继续编译。")
        # 删除空/无效文件，避免编译报错
        if isl.exists() and isl.stat().st_size < 1024:
            isl.unlink()


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    packaging_dir = project_root / "packaging"
    app_dir = project_root / "dist" / "PhotonMap"
    iss_file = packaging_dir / "photonmap.iss"

    log("=" * 56)
    log("PhotonMap 安装包构建工具")
    log("=" * 56)

    # 1. 检查目录版程序
    if not (app_dir / "PhotonMap.exe").exists():
        log("错误: 未找到 dist\\PhotonMap\\PhotonMap.exe")
        log("请先构建目录版程序：")
        log(r"  .venv\Scripts\python.exe -m PyInstaller packaging\photonmap.spec")
        return 1

    if not iss_file.exists():
        log(f"错误: 未找到安装脚本 {iss_file}")
        return 1

    # 1.5 图标不存在则自动生成
    icon = packaging_dir / "app.ico"
    if not icon.exists():
        log("未找到图标，正在生成...")
        subprocess.run(
            [sys.executable, str(packaging_dir / "make_icon.py")],
            check=False,
        )
        if not icon.exists():
            log("错误: 图标生成失败（需要 Pillow）。")
            return 1

    # 2. 查找 Inno Setup
    iscc = find_iscc()
    if not iscc:
        iscc = install_inno_setup(Path(r"C:\temp\InnoSetup6"))
        if not iscc:
            return 1
    log(f"使用编译器: {iscc}")

    # 3. 中文语言包
    ensure_chinese_isl(iscc)

    # 4. 编译
    log("开始编译安装包...")
    result = subprocess.run(
        [str(iscc), str(iss_file)],
        cwd=str(project_root),
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        log("编译失败！输出如下：")
        log(result.stdout[-3000:])
        log(result.stderr[-2000:])
        return 1

    # 5. 报告结果
    output = project_root / "dist" / f"PhotonMap_Setup_{VERSION}.exe"
    if output.exists():
        size = output.stat().st_size / 1024 / 1024
        log("=" * 56)
        log("构建成功！")
        log(f"安装包: {output}")
        log(f"大小:   {size:.1f} MB")
        log("=" * 56)
        return 0

    log("编译完成，但未找到预期输出文件：")
    log(result.stdout[-2000:])
    return 1


if __name__ == "__main__":
    sys.exit(main())
