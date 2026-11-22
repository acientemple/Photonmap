# 下载并校验 Inno Setup 安装包，供 build_installer.bat 调用。
# 只从发行方自己的 GitHub 发布页取，SHA-256 写死（取自 jrsoftware/issrc 的 Release API）；
# 摘要或数字签名对不上就删掉文件、返回非零退出码——没校验过的二进制绝不执行。
$ErrorActionPreference = "Stop"

$downloadUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
$expectedSha256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"
$signerKeywords = @("Pyrsys", "JR Software")
$dest = Join-Path $env:TEMP "innosetup_install.exe"

try {
    Write-Host "下载中：$downloadUrl"
    Invoke-WebRequest -Uri $downloadUrl -OutFile $dest -ErrorAction Stop

    $actual = (Get-FileHash -Path $dest -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSha256) {
        Remove-Item $dest -Force -ErrorAction SilentlyContinue
        Write-Host "SHA-256 校验失败：期望 $expectedSha256，实际 $actual" -ForegroundColor Red
        Write-Host "已删除下载文件，不执行。" -ForegroundColor Red
        exit 1
    }
    Write-Host "SHA-256 校验通过"

    $sig = Get-AuthenticodeSignature -FilePath $dest
    $signerOk = $false
    if ($sig.Status -eq "Valid" -and $sig.SignerCertificate) {
        foreach ($kw in $signerKeywords) {
            if ($sig.SignerCertificate.Subject -like "*$kw*") { $signerOk = $true }
        }
    }
    if (-not $signerOk) {
        Remove-Item $dest -Force -ErrorAction SilentlyContinue
        Write-Host "数字签名校验失败（$($sig.Status) / $($sig.SignerCertificate.Subject)），已删除下载文件。" -ForegroundColor Red
        exit 1
    }
    Write-Host "数字签名校验通过：$($sig.SignerCertificate.Subject)"
    Write-Host "安装包位置：$dest"
    exit 0
} catch {
    Remove-Item $dest -Force -ErrorAction SilentlyContinue
    Write-Host "下载失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
