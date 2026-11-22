#!/usr/bin/env python3
"""
PhotonMap 自包含安装程序构建器
将所有依赖和构建流程打包成一个 setup.exe
"""

import os
import sys
import shutil
import subprocess
import requests
import tempfile
from pathlib import Path

def download_file(url, filename):
    """下载文件"""
    print(f"正在下载 {filename}...")
    try:
        response = requests.get(url, stream=True)
        response.raise_for_status()
        total_size = int(response.headers.get('content-length', 0))

        with open(filename, 'wb') as f:
            downloaded = 0
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    percent = (downloaded / total_size) * 100
                    print(f"\r下载进度: {percent:.1f}%", end='')
        print()
        return True
    except Exception as e:
        print(f"\n下载失败: {e}")
        return False

def extract_inno_setup(iscc_path, temp_dir):
    """提取 Inno Setup 编译器"""
    print("提取 Inno Setup 编译器...")

    # 创建临时目录
    inno_temp = temp_dir / "inno_extract"
    inno_temp.mkdir()

    # 解压 Inno Setup
    subprocess.run([str(iscc_path), "/extract", str(inno_temp)], check=True)

    # 找到编译器
    compiler_path = inno_temp / "compiler" / "iscc.exe"
    if not compiler_path.exists():
        print("错误: 未找到 iscc.exe")
        return None

    return str(compiler_path)

def create_setup_exe():
    """创建自包含的 setup.exe"""

    # 获取项目根目录
    project_root = Path(__file__).parent.parent
    dist_dir = project_root / "dist"
    packaging_dir = project_root / "packaging"

    # 创建临时目录
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        # 下载 Inno Setup
        inno_url = "https://jrsoftware.org/download.php/is-6.3.2.exe"
        inno_installer = temp_path / "inno_setup.exe"

        if not download_file(inno_url, str(inno_installer)):
            return False

        # 提取 Inno Setup 编译器
        compiler_path = extract_inno_setup(inno_installer, temp_path)
        if not compiler_path:
            return False

        # 复制项目文件到临时目录
        print("准备项目文件...")
        temp_project = temp_path / "photonmap"
        shutil.copytree(project_root, temp_project, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.git', 'dist'))

        # 确保有 dist 目录
        temp_dist = temp_project / "dist"
        if not temp_dist.exists():
            temp_dist.mkdir()

        # 复制构建好的文件
        if dist_dir.exists():
            for item in dist_dir.iterdir():
                if item.name != "test_lzma":  # 忽略测试目录
                    if item.is_dir():
                        shutil.copytree(item, temp_dist / item.name, dirs_exist_ok=True)
                    else:
                        shutil.copy2(item, temp_dist)

        # 创建构建脚本
        build_script = temp_path / "build_setup.bat"
        build_script.write_text(f"""@echo off
echo ========================================
echo PhotonMap 安装程序构建
echo ========================================
echo.

echo 检查依赖...
if not exist "dist\\PhotonMap\\PhotonMap.exe" (
    echo 错误: 未找到 PhotonMap.exe
    echo 请先运行 PyInstaller 构建
    pause
    exit /b 1
)

echo.
echo 开始构建安装包...
"{compiler_path}" "packaging\\photonmap.iss"

if %errorlevel% equ 0 (
    echo.
    echo ========================================
    echo 构建完成！
    echo 输出文件: dist\\PhotonMap_Setup_0.1.0.exe
    echo ========================================
) else (
    echo.
    echo ========================================
    echo 构建失败！
    echo ========================================
)

echo.
pause
""")

        # 创建启动器
        launcher_path = temp_path / "setup.exe"

        # 使用 PyInstaller 打包启动器
        print("创建安装程序启动器...")
        subprocess.run([
            sys.executable, "-m", "PyInstaller",
            "--onefile",
            "--windowed",
            "--name=PhotonMap_Setup_Builder",
            "--add-data=f'{packaging_dir};packaging'",
            str(packaging_dir / "setup_launcher.py")
        ], cwd=str(temp_path), check=True)

        # 复制启动器到最终位置
        if (temp_path / "dist" / "PhotonMap_Setup_Builder.exe").exists():
            shutil.copy2(temp_path / "dist" / "PhotonMap_Setup_Builder.exe", launcher_path)

            print(f"\n成功创建自包含安装程序: {launcher_path}")
            print("这个文件包含了所有必要的组件，可以独立运行")
            return True
        else:
            print("错误: 未能创建启动器")
            return False

if __name__ == "__main__":
    print("PhotonMap 自包含安装程序构建器")
    print("=" * 50)

    if create_setup_exe():
        print("\n构建完成！")
    else:
        print("\n构建失败！")
        sys.exit(1)