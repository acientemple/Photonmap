# PhotonMap 安装包构建脚本
Write-Host "========================================" -ForegroundColor Green
Write-Host "PhotonMap 安装包构建工具" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

# 让 Get-Acl 能用：Windows PowerShell 5.1 如果先在 PSModulePath 里找到
# PowerShell 7 的 Microsoft.PowerShell.Security，会因为程序集不兼容而加载失败，
# Get-Acl 直接变成「找不到命令」。机器上的 PSModulePath 常常把 PS7 的目录
# 排在前面（装过 PowerShell 7 就有），所以这里强制让 5.1 先找自己那套模块。
# PowerShell 7 自带兼容模块，不用改。
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $own = @(
        (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'),
        (Join-Path ${env:ProgramFiles} 'WindowsPowerShell\Modules')
    ) -join ';'
    $env:PSModulePath = $own + ';' + $env:PSModulePath
}

# 确认目录 ACL 里「允许」的身份只有：当前用户、SYSTEM、管理员、OWNER RIGHTS。
# 按 SID 判断，不看 icacls 显示的名字——名字在中文系统上是本地化的。
function Test-PrivateDir($target) {
    $allowed = @(
        [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value,
        'S-1-5-18',     # SYSTEM
        'S-1-5-32-544', # Administrators
        'S-1-3-4'       # OWNER RIGHTS
    )
    try {
        $acl = Get-Acl -LiteralPath $target
    } catch {
        Write-Host "读不到 ACL：$($_.Exception.Message)" -ForegroundColor Red
        return $false
    }
    foreach ($ace in $acl.Access) {
        if ($ace.AccessControlType -ne 'Allow') { continue }
        $sid = $null
        try {
            $sid = $ace.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            $sid = $ace.IdentityReference.Value
        }
        if ($allowed -notcontains $sid) {
            Write-Host "外人也有权限：$sid ($($ace.FileSystemRights))" -ForegroundColor Red
            return $false
        }
    }
    return $true
}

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

    # 下载到本次运行专属的目录，并把 ACL 收紧到当前用户 + SYSTEM + 管理员。
    # 别人在「校验完、执行前」没法把文件换掉；执行的也是刚校验过的那个路径。
    # 刻意不用 %TEMP%：临时目录常对别的账户开放 Modify（甚至
    # DeleteSubdirectoriesAndFiles），那样别人能删掉我们的目录再换个假的进来。
    # %LOCALAPPDATA% 只有自己和管理员能动。
    $baseDir = Join-Path $env:LOCALAPPDATA "PhotonMap\build"
    $workDir = Join-Path $baseDir ("innosetup_" + [guid]::NewGuid().ToString("N"))
    $installerPath = Join-Path $workDir "innosetup_install.exe"

    Write-Host "下载 Inno Setup 安装程序..." -ForegroundColor Cyan
    try {
        New-Item -ItemType Directory -Path $baseDir -Force | Out-Null
        New-Item -ItemType Directory -Path $workDir -Force | Out-Null
        # 用 SID 而不是名字——中文 Windows 上内置组名是本地化的。
        # 收不紧就直接放弃：权限没收紧时，别人能在「校验完、执行前」换掉文件。
        $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & icacls $workDir /inheritance:r `
            /grant:r "*${me}:(OI)(CI)F" `
            /grant:r "*S-1-5-18:(OI)(CI)F" `
            /grant:r "*S-1-5-32-544:(OI)(CI)F" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
            Write-Host "错误: 没能收紧临时目录权限（icacls 失败），已放弃下载。" -ForegroundColor Red
            Read-Host "按 Enter 键退出"
            exit 1
        }
        # 确认目录只剩我们自己能进（按 SID 判断）
        if (-not (Test-PrivateDir $workDir)) {
            Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
            Write-Host "错误: 临时目录 ACL 里还有外人能进，已放弃下载。" -ForegroundColor Red
            Read-Host "按 Enter 键退出"
            exit 1
        }

        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -ErrorAction Stop
    } catch {
        Write-Host "下载失败！请手动下载 Inno Setup:" -ForegroundColor Red
        Write-Host "https://jrsoftware.org/isinfo.php" -ForegroundColor Yellow
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
        Read-Host "按 Enter 键退出"
        exit 1
    }

    # 校验 SHA-256：不符就删掉，绝不执行
    $actual = (Get-FileHash -Path $installerPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSha256) {
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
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
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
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
        # 清理下载文件
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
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

# 版本号只从 .iss 里读一处，避免脚本和安装脚本各写一份、升级时对不上
$issText = Get-Content "packaging\photonmap.iss" -Raw
$issVersion = [regex]::Match($issText, '#define MyAppVersion "([^"]+)"').Groups[1].Value
if (-not $issVersion) {
    Write-Host "错误: 没能从 packaging\photonmap.iss 里读到 MyAppVersion" -ForegroundColor Red
    Read-Host "按 Enter 键退出"
    exit 1
}
$outputFile = "dist\PhotonMap_Setup_$issVersion.exe"

if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host "========================================" -ForegroundColor Green
    Write-Host "安装包构建完成！" -ForegroundColor Green
    Write-Host "输出文件: $outputFile" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green

    # 显示文件大小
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
