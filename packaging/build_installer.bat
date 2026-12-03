@echo off
echo ========================================
echo PhotonMap 安装包构建工具
echo ========================================
echo.

echo 检查 Inno Setup...
where iscc >nul 2>&1
if %errorlevel% neq 0 (
    echo 未找到 Inno Setup，正在自动下载安装...

    echo 下载并安装 Inno Setup...
    rem 官方 GitHub 发布页 + 写死的 SHA-256 + 数字签名；
    rem 下载到本次运行专属且已收紧权限的临时目录，校验不过就不执行
    powershell -NoProfile -File "packaging\download_inno_setup.ps1"
    if %errorlevel% neq 0 (
        echo 下载、校验或安装失败！请手动下载 Inno Setup:
        echo https://jrsoftware.org/isinfo.php
        pause
        exit /b 1
    )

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
    for /f "tokens=3 delims=^\"" %%v in ('findstr /c:"#define MyAppVersion" "packaging\photonmap.iss"') do set PMVER=%%v
    echo 输出文件: dist\PhotonMap_Setup_%PMVER%.exe
    echo ========================================
) else (
    echo.
    echo ========================================
    echo 安装包构建失败！
    echo ========================================
)

echo.
pause
