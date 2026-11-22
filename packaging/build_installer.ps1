# PhotonMap 安装包构建脚本
Write-Host "========================================" -ForegroundColor Green
Write-Host "PhotonMap 安装包构建工具" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

# 检查 Inno Setup
$isccPath = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $isccPath) {
    Write-Host "未找到 Inno Setup，正在自动下载安装..." -ForegroundColor Yellow

    # 下载 Inno Setup
    $downloadUrl = "https://jrsoftware.org/download.php/is-6.3.2.exe"
    $installerPath = "inno_setup_installer.exe"

    Write-Host "下载 Inno Setup 安装程序..." -ForegroundColor Cyan
    try {
        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -ErrorAction Stop
        Write-Host "下载完成！" -ForegroundColor Green
    } catch {
        Write-Host "下载失败！请手动下载 Inno Setup:" -ForegroundColor Red
        Write-Host "https://jrsoftware.org/isinfo.php" -ForegroundColor Yellow
        Read-Host "按 Enter 键退出"
        exit 1
    }

    # 安装 Inno Setup
    Write-Host "开始安装 Inno Setup..." -ForegroundColor Cyan
    Write-Host "（静默安装，请稍候...）" -ForegroundColor Gray
    Start-Process -FilePath $installerPath -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait

    # 清理安装文件
    Remove-Item $installerPath -ErrorAction SilentlyContinue

    # 重新检查
    $isccPath = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $isccPath) {
        Write-Host "安装失败！请手动安装 Inno Setup:" -ForegroundColor Red
        Write-Host "https://jrsoftware.org/isinfo.php" -ForegroundColor Yellow
        Read-Host "按 Enter 键退出"
        exit 1
    }

    Write-Host "Inno Setup 安装完成！" -ForegroundColor Green
}

Write-Host "找到 Inno Setup: $isccPath" -ForegroundColor Green

# 检查 PyInstaller 输出
if (-not (Test-Path "dist\PhotonMap\PhotonMap.exe")) {
    Write-Host "错误: 未找到目录版本的 PhotonMap.exe" -ForegroundColor Red
    Write-Host "请先运行: .venv\Scripts\python.exe -m PyInstaller packaging\photonmap.spec" -ForegroundColor Yellow
    Read-Host "按 Enter 键退出"
    exit 1
}

Write-Host "找到 PhotonMap.exe" -ForegroundColor Green

# 检查许可证文件
if (-not (Test-Path "LICENSE")) {
    Write-Host "警告: 未找到 LICENSE 文件" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "开始构建安装包..." -ForegroundColor Cyan

# 构建 Inno Setup 安装包
& $isccPath "packaging\photonmap.iss"

if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host "========================================" -ForegroundColor Green
    Write-Host "安装包构建完成！" -ForegroundColor Green
    Write-Host "输出文件: dist\PhotonMap_Setup_0.1.0.exe" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green
    
    # 显示文件大小
    $outputFile = "dist\PhotonMap_Setup_0.1.0.exe"
    if (Test-Path $outputFile) {
        $size = (Get-Item $outputFile).Length / 1MB
        Write-Host "安装包大小: $([Math]::Round($size, 1)) MB" -ForegroundColor Cyan
    }
} else {
    Write-Host ""
    Write-Host "========================================" -ForegroundColor Red
    Write-Host "安装包构建失败！" -ForegroundColor Red
    Write-Host "========================================" -ForegroundColor Red
}

Write-Host ""
Read-Host "按 Enter 键退出"
