@echo off
echo ========================================
echo PhotonMap 安装包构建工具
echo ========================================
echo.

echo 检查 Inno Setup...
where iscc >nul 2>&1
if %errorlevel% neq 0 (
    echo 未找到 Inno Setup，正在自动下载安装...

    echo 下载 Inno Setup 安装程序...
    powershell -Command "Invoke-WebRequest -Uri 'https://jrsoftware.org/download.php/is-6.3.2.exe' -OutFile 'inno_setup_installer.exe'"

    if %errorlevel% neq 0 (
        echo 下载失败！请手动下载 Inno Setup:
        echo https://jrsoftware.org/isinfo.php
        pause
        exit /b 1
    )

    echo 开始安装 Inno Setup...
    echo 请在安装过程中选择默认选项...
    start /wait inno_setup_installer.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART

    echo 清理安装文件...
    del inno_setup_installer.exe

    echo 重新检查 Inno Setup...
    where iscc >nul 2>&1
    if %errorlevel% neq 0 (
        echo 安装失败！请手动安装 Inno Setup:
        echo https://jrsoftware.org/isinfo.php
        pause
        exit /b 1
    )

    echo Inno Setup 安装完成！
)

echo 检查 PyInstaller 输出...
if not exist "dist\PhotonMap\PhotonMap.exe" (
    echo 错误: 未找到目录版本的 PhotonMap.exe
    echo 请先运行: .venv\Scripts\python.exe -m PyInstaller packaging\photonmap.spec
    pause
    exit /b 1
)

echo.
echo 开始构建安装包...
iscc "packaging\photonmap.iss"

if %errorlevel% equ 0 (
    echo.
    echo ========================================
    echo 安装包构建完成！
    echo 输出文件: dist\PhotonMap_Setup_0.1.0.exe
    echo ========================================
) else (
    echo.
    echo ========================================
    echo 安装包构建失败！
    echo ========================================
)

echo.
pause
