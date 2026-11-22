# PhotonMap 安装包构建脚本
Write-Host "========================================" -ForegroundColor Green
Write-Host "PhotonMap 安装包构建工具" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

# 检查 Inno Setup
$isccPath = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $isccPath) {
    Write-Host "未找到 Inno Setup，正在自动下载安装..." -ForegroundColor Yellow

    # 下载 Inno Setup：只从发行方自己的 GitHub 发布页取，版本写死。
    # SHA-256 取自 jrsoftware/issrc 的 Release API（发行方发布的摘要）；
    # 不用第三方镜像——镜像被投毒时，摘要校验这一步就能挡住。
    $downloadUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
    $expectedSha256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"
    # 允许的签名发布者：Inno Setup 现在是 Pyrsys B.V.，旧版本是 JR Software
    $signerKeywords = @("Pyrsys", "JR Software")

    # 下载到唯一的临时文件（不放当前目录，避免被别人预先放同名文件顶替）
    $installerPath = [System.IO.Path]::ChangeExtension((New-TemporaryFile).FullName, ".exe")

    Write-Host "下载 Inno Setup 安装程序..." -ForegroundColor Cyan
    try {
        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -ErrorAction Stop
    } catch {
        Write-Host "下载失败！请手动下载 Inno Setup:" -ForegroundColor Red
        Write-Host "https://jrsoftware.org/isinfo.php" -ForegroundColor Yellow
        Remove-Item $installerPath -ErrorAction SilentlyContinue
        Read-Host "按 Enter 键退出"
        exit 1
    }

    # 校验 SHA-256：不符就删掉，绝不执行
    $actual = (Get-FileHash -Path $installerPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSha256) {
        Remove-Item $installerPath -Force -ErrorAction SilentlyContinue
        Write-Host "SHA-256 校验失败，已删除下载文件，绝不执行！" -ForegroundColor Red
        Write-Host "期望: $expectedSha256" -ForegroundColor Yellow
        Write-Host "实际: $actual" -ForegroundColor Yellow
        Read-Host "按 Enter 键退出"
        exit 1
    }
    Write-Host "SHA-256 校验通过" -ForegroundColor Green

    # 再验数字签名，发布者必须是 Pyrsys / JR Software
    $sig = Get-AuthenticodeSignature -FilePath $installerPath
    $signerOk = $false
    if ($sig.Status -eq "Valid" -and $sig.SignerCertificate) {
        foreach ($kw in $signerKeywords) {
            if ($sig.SignerCertificate.Subject -like "*$kw*") { $signerOk = $true }
        }
    }
    if (-not $signerOk) {
        Remove-Item $installerPath -Force -ErrorAction SilentlyContinue
        Write-Host "数字签名校验失败（$($sig.Status) / $($sig.SignerCertificate.Subject)），已删除下载文件！" -ForegroundColor Red
        Read-Host "按 Enter 键退出"
        exit 1
    }
    Write-Host "数字签名校验通过：$($sig.SignerCertificate.Subject)" -ForegroundColor Green

    # 安装 Inno Setup
    Write-Host "开始安装 Inno Setup..." -ForegroundColor Cyan
    Write-Host "（静默安装，请稍候...）" -ForegroundColor Gray
    try {
        Start-Process -FilePath $installerPath -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
    } finally {
        # 清理安装文件
        Remove-Item $installerPath -Force -ErrorAction SilentlyContinue
    }

    # 重新检查
    $isccPath = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $isccPath) {
        Write-Host "安装失败！请手动下载 Inno Setup:" -ForegroundColor Red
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
