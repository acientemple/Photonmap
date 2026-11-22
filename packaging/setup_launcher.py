#!/usr/bin/env python3
"""
PhotonMap 安装程序启动器
自包含安装程序的入口点
"""

import os
import sys
import subprocess
import tempfile
import shutil
from pathlib import Path

def download_inno_setup():
    """下载 Inno Setup"""
    print("正在下载 Inno Setup...")

    # 使用多个镜像源
    mirrors = [
        "https://jrsoftware.org/download.php/is-6.3.2.exe",  # 官方源
        "https://mirrors.tuna.tsinghua.edu.cn/jrsoftware/is-6.3.2.exe",  # 清华镜像
        "https://hub.fastgit.xyz/jrsoftware/download.php/is-6.3.2.exe",  # GitHub 镜像
    ]

    inno_installer = "inno_setup.exe"

    for i, url in enumerate(mirrors):
        print(f"尝试镜像源 {i+1}/{len(mirrors)}: {url}")
        try:
            import requests
            response = requests.get(url, stream=True, timeout=30)
            response.raise_for_status()

            with open(inno_installer, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)

            print("下载完成！")
            return inno_installer

        except Exception as e:
            print(f"下载失败: {e}")
            if os.path.exists(inno_installer):
                os.remove(inno_installer)
            continue

    print("所有镜像源都失败了！")
    print("请手动下载 Inno Setup:")
    print("https://jrsoftware.org/isinfo.php")
    return None

def extract_inno_setup(iscc_path):
    """提取 Inno Setup 编译器"""
    print("提取 Inno Setup 编译器...")

    temp_dir = tempfile.mkdtemp(prefix="inno_extract_")
    temp_path = Path(temp_dir)

    try:
        # 提取文件
        subprocess.run([str(iscc_path), "/extract", str(temp_path)], check=True)

        # 找到编译器
        compiler_path = temp_path / "compiler" / "iscc.exe"
        if compiler_path.exists():
            return str(compiler_path), temp_path
        else:
            print("错误: 未找到 iscc.exe")
            return None, None
    except Exception as e:
        print(f"提取失败: {e}")
        shutil.rmtree(temp_dir, ignore_errors=True)
        return None, None

def build_setup():
    """构建安装程序"""
    print("\n开始构建 PhotonMap 安装程序...")

    # 获取项目目录
    project_root = Path(__file__).parent.parent

    # 检查必要文件
    photonmap_exe = project_root / "dist" / "PhotonMap" / "PhotonMap.exe"
    if not photonmap_exe.exists():
        print("错误: 未找到 PhotonMap.exe")
        print("请先运行: .venv\\Scripts\\python.exe -m PyInstaller packaging\\photonmap.spec")
        return False

    # 下载 Inno Setup
    inno_installer = download_inno_setup()
    if not inno_installer:
        return False

    # 提取编译器
    compiler_path, temp_dir = extract_inno_setup(inno_installer)
    if not compiler_path:
        return False

    try:
        # 构建安装包
        spec_file = project_root / "packaging" / "photonmap.iss"
        if not spec_file.exists():
            print("错误: 未找到 photonmap.iss")
            return False

        print("编译安装包...")
        result = subprocess.run([compiler_path, str(spec_file)],
                              cwd=str(project_root),
                              capture_output=True, text=True)

        if result.returncode == 0:
            output_file = project_root / "dist" / "PhotonMap_Setup_0.1.0.exe"
            if output_file.exists():
                size = output_file.stat().st_size / 1024 / 1024
                print(f"\n构建成功！")
                print(f"安装包位置: {output_file}")
                print(f"安装包大小: {size:.1f} MB")
                return True
            else:
                print("错误: 未找到输出文件")
                return False
        else:
            print(f"编译失败: {result.stderr}")
            return False

    finally:
        # 清理临时文件
        if inno_installer and os.path.exists(inno_installer):
            os.remove(inno_installer)
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)

def main():
    """主函数"""
    print("=" * 60)
    print("PhotonMap 安装程序构建工具")
    print("=" * 60)
    print()

    print("这个工具将:")
    print("1. 自动下载 Inno Setup")
    print("2. 构建 PhotonMap 安装程序")
    print("3. 生成 setup.exe")
    print()

    input("按 Enter 键开始构建...")

    if build_setup():
        print("\n" + "=" * 60)
        print("构建完成！")
        print("现在您有了 PhotonMap_Setup_0.1.0.exe")
        print("这个文件可以分发给其他用户使用")
        print("=" * 60)
    else:
        print("\n" + "=" * 60)
        print("构建失败！")
        print("=" * 60)
        sys.exit(1)

if __name__ == "__main__":
    main()