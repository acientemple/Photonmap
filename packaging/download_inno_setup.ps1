# 下载、校验并安装 Inno Setup，供 build_installer.bat 调用。
#
# 三道防线：
#   1. 只从发行方自己的 GitHub 发布页取，版本写死（SHA-256 取自
#      jrsoftware/issrc 的 Release API），不用任何第三方镜像；
#   2. 下载后校验 SHA-256 与 Authenticode 数字签名（发布者必须是
#      Pyrsys B.V. / JR Software），任一不过就删掉、绝不执行；
#   3. 下载到本次运行专属的目录，并把 ACL 收紧到当前用户 + SYSTEM +
#      管理员，杜绝别人在「校验完、执行前」把文件换掉。
param(
    # 只下载不安装：把校验过的安装包路径打到标准输出
    [switch]$DownloadOnly
)

$ErrorActionPreference = "Stop"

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

$downloadUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
$expectedSha256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"
$signerKeywords = @("Pyrsys", "JR Software")

# 本次运行专属目录：名字随机，别的进程猜不到。
# 刻意不用 %TEMP%：临时目录常对别的账户开放 Modify（甚至
# DeleteSubdirectoriesAndFiles），那样别人能删掉我们的工作目录再换个假的进来。
# %LOCALAPPDATA% 只有自己和管理员能动。
$baseDir = Join-Path $env:LOCALAPPDATA "PhotonMap\build"
$workDir = Join-Path $baseDir ("innosetup_" + [guid]::NewGuid().ToString("N"))
$dest = Join-Path $workDir "innosetup_install.exe"

function Remove-WorkDir {
    if (Test-Path $workDir) {
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# 确认目录 ACL 里「允许」的身份只有：当前用户、SYSTEM、管理员、OWNER RIGHTS。
# 按 SID 判断，不看 icacls 显示的名字——名字在中文系统上是本地化的，
# 按名字排除既会漏（本地化名字对不上）也会误伤。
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

try {
    New-Item -ItemType Directory -Path $baseDir -Force | Out-Null
    New-Item -ItemType Directory -Path $workDir -Force | Out-Null

    # 收紧 ACL：只有当前用户、SYSTEM、管理员能碰这个目录。
    # 用 SID 而不是名字——中文 Windows 上内置组名是本地化的。
    # 收不紧就直接放弃：权限没收紧时，别人能在「校验完、执行前」换掉文件。
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls $workDir /inheritance:r `
        /grant:r "*${me}:(OI)(CI)F" `
        /grant:r "*S-1-5-18:(OI)(CI)F" `
        /grant:r "*S-1-5-32-544:(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Remove-WorkDir
        Write-Host "错误: 没能收紧临时目录权限（icacls 失败），已放弃下载。" -ForegroundColor Red
        Write-Host "权限没收紧时，别人能在校验完、执行前把安装包换掉。" -ForegroundColor Red
        exit 1
    }
    if (-not (Test-PrivateDir $workDir)) {
        Remove-WorkDir
        Write-Host "错误: 临时目录 ACL 里还有外人能进，已放弃下载。" -ForegroundColor Red
        exit 1
    }

    Write-Host "下载中：$downloadUrl"
    Invoke-WebRequest -Uri $downloadUrl -OutFile $dest -ErrorAction Stop

    # 校验 SHA-256
    $actual = (Get-FileHash -Path $dest -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSha256) {
        Remove-WorkDir
        Write-Host "SHA-256 校验失败：期望 $expectedSha256，实际 $actual" -ForegroundColor Red
        Write-Host "已删除下载文件，不执行。" -ForegroundColor Red
        exit 1
    }
    Write-Host "SHA-256 校验通过"

    # 校验数字签名
    $sig = Get-AuthenticodeSignature -FilePath $dest
    $signerOk = $false
    if ($sig.Status -eq "Valid" -and $sig.SignerCertificate) {
        foreach ($kw in $signerKeywords) {
            if ($sig.SignerCertificate.Subject -like "*$kw*") { $signerOk = $true }
        }
    }
    if (-not $signerOk) {
        Remove-WorkDir
        Write-Host "数字签名校验失败（$($sig.Status) / $($sig.SignerCertificate.Subject)），已删除下载文件。" -ForegroundColor Red
        exit 1
    }
    Write-Host "数字签名校验通过：$($sig.SignerCertificate.Subject)"

    if ($DownloadOnly) {
        # 只下载：把刚校验过的那个文件的完整路径交给调用方
        Write-Host $dest
        exit 0
    }

    # 安装：执行的就是刚才校验过的那个文件（同目录、目录已收紧权限）
    Write-Host "开始静默安装 Inno Setup..."
    Start-Process -FilePath $dest -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
    Remove-WorkDir
    Write-Host "安装完成" -ForegroundColor Green
    exit 0
} catch {
    Remove-WorkDir
    Write-Host "下载失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
