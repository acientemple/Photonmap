@echo off
echo ========================================
echo PhotonMap 主安装程序构建工具（国内版）
echo ========================================
echo.

echo 检查 Python 环境...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo 错误: 未找到 Python
    echo 请先安装 Python 3.10 或更高版本
    echo 下载地址: https://www.python.org/downloads/
    pause
    exit /b 1
)

echo 配置国内 PyPI 源...
python -m pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple

echo 检查 PyInstaller...
python -m pip show pyinstaller >nul 2>&1
if %errorlevel% neq 0 (
    echo 正在安装 PyInstaller...
    python -m pip install pyinstaller
)

echo 检查 requests 库...
python -c "import requests" >nul 2>&1
if %errorlevel% neq 0 (
    echo 正在安装 requests...
    python -m pip install requests
)

echo.
echo 开始构建主安装程序...
python packaging\create_master_setup.py

if %errorlevel% equ 0 (
    echo.
    echo ========================================
    echo 主安装程序构建完成！
    echo 输出文件: dist\PhotonMap_Master_Setup.exe
    echo ========================================
) else (
    echo.
    echo ========================================
    echo 主安装程序构建失败！
    echo ========================================
)

echo.
pause