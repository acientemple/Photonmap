#!/usr/bin/env python3
"""
PhotonMap 自包含安装程序构建器
将所有依赖和构建流程打包成一个 setup.exe
"""

import hashlib
import os
import sys
import shutil
import subprocess
import requests
import tempfile
from pathlib import Path

# Inno Setup 官方安装包：只从发行方自己的 GitHub 发布页取，版本写死，
# SHA-256 取自 jrsoftware/issrc 的 Release API。
# 不用第三方镜像：镜像被投毒时，摘要校验这一步就能挡住。
INNO_SETUP_URL = (
    "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
)
INNO_SETUP_SHA256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"

# 允许的数字签名发布者：Inno Setup 现在的发布者是 Pyrsys B.V.，旧版本是 JR Software。
INNO_SIGNER_KEYWORDS = ("Pyrsys", "JR Software")

# ACL 检查：只有当前用户、SYSTEM、管理员、OWNER RIGHTS 能碰，才算「私有」。
# 其余身份一律视为不可信——包括 Users 这种内置组。
# 判断依据是 SID，不是 icacls 显示的名字：名字在中文系统上是本地化的。
ACL_ALLOWED_SIDS = ("S-1-5-18", "S-1-5-32-544", "S-1-3-4")  # SYSTEM / Administrators / OWNER RIGHTS
# 出现这些权利就意味着别人能改内容
ACL_WRITE_RIGHTS = (
    "Write", "Modify", "FullControl", "Delete", "ChangePermissions",
    "TakeOwnership", "AppendData", "WriteData", "GenericWrite", "GenericAll",
)


def current_user_sid() -> str:
    """当前用户的 SID。"""
    out = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    fields = [part.strip().strip('"') for part in out.split(",")]
    return fields[1] if len(fields) > 1 else ""


def foreign_aces(path) -> list:
    """列出 ACL 里「允许」但不属于当前用户/SYSTEM/管理员的条目。

    返回 [(sid, rights)]；空列表表示只有我们自己能碰这个路径。
    """
    script = (
        "$allowed = @('{sid}', 'S-1-5-18', 'S-1-5-32-544', 'S-1-3-4');"
        "$out = @();"
        "try {{ $acl = Get-Acl -LiteralPath '{path}' }} catch {{ 'ERR'; exit }};"
        "foreach ($ace in $acl.Access) {{"
        "  if ($ace.AccessControlType -ne 'Allow') {{ continue }};"
        "  $sid = $null;"
        "  try {{ $sid = $ace.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }}"
        "  catch {{ $sid = $ace.IdentityReference.Value }};"
        "  if ($allowed -notcontains $sid) {{ $out += ($sid + '|' + $ace.FileSystemRights.ToString()) }}"
        "}};"
        "($out -join ';')"
    ).format(sid=current_user_sid(), path=str(path).replace("'", "''"))
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True, timeout=60,
    )
    text = (result.stdout or "").strip()
    if text == "ERR":
        raise RuntimeError(f"读不到 {path} 的 ACL")
    if not text:
        return []
    entries = []
    for item in text.split(";"):
        sid, _, rights = item.partition("|")
        entries.append((sid, rights))
    return entries


def acl_is_private(path) -> bool:
    """路径上没有外人能进的 ACE（只有我们自己）。"""
    return not foreign_aces(path)


def acl_allows_others_write(path) -> bool:
    """路径上有没有外人能写/删/改权限。"""
    return any(
        any(word in rights for word in ACL_WRITE_RIGHTS)
        for _, rights in foreign_aces(path)
    )

def sha256_of(path) -> str:
    """文件的 SHA-256（十六进制小写）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()

def verify_signature(path) -> bool:
    """检查 Authenticode 数字签名。非 Windows 或调不动 PowerShell 时放行
    （摘要校验已经挡住了内容被替换的情况）。"""
    if os.name != "nt":
        return True
    # 注意：必须用插值把 Status 转成字符串。写成 $s.Status + '|' + ...
    # 会被 PowerShell 当成枚举相加（SignatureStatus + '|'），直接报错。
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath '%s'; "
        '"$($s.Status)|$($s.SignerCertificate.Subject)"'
    ) % str(path).replace("'", "''")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=60,
        )
        out = (result.stdout or "").strip()
    except Exception as exc:
        print(f"签名检查跳过: {exc}")
        return True
    status, _, subject = out.partition("|")
    if status != "Valid":
        print(f"数字签名无效: {status}")
        return False
    if not any(word.lower() in (subject or "").lower() for word in INNO_SIGNER_KEYWORDS):
        print(f"签名发布者不对: {subject}")
        return False
    return True

def download_file(url, filename, expected_sha256=None):
    """下载文件；给了期望摘要就校验，不符就删掉并失败"""
    print(f"正在下载 {filename}...")
    try:
        response = requests.get(url, stream=True, timeout=120)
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
    except Exception as e:
        print(f"\n下载失败: {e}")
        return False

    if expected_sha256:
        actual = sha256_of(filename)
        if actual != expected_sha256:
            print(f"\nSHA-256 校验失败：期望 {expected_sha256}")
            print(f"             实际 {actual}")
            try:
                os.remove(filename)
            except OSError:
                pass
            return False
        print("SHA-256 校验通过")
    return True

def restrict_acl(path) -> None:
    """把目录权限收紧到当前用户 + SYSTEM + 管理员。收不紧就抛异常。

    否则别人能在「校验完、执行前」把里面的文件换掉（TOCTOU）。
    用 SID 而不是名字——内置组名在中文 Windows 上是本地化的。"""
    if os.name != "nt":
        return
    whoami = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    fields = [part.strip().strip('"') for part in whoami.split(",")]
    sid = fields[1] if len(fields) > 1 else ""
    if not sid:
        raise RuntimeError("取不到当前用户的 SID，无法收紧临时目录权限")
    result = subprocess.run(
        ["icacls", str(path), "/inheritance:r",
         "/grant:r", f"*{sid}:(OI)(CI)F",
         "/grant:r", "*S-1-5-18:(OI)(CI)F",
         "/grant:r", "*S-1-5-32-544:(OI)(CI)F"],
        capture_output=True, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "icacls 失败：" + (result.stderr or b"").decode("utf-8", "ignore").strip()
        )
    # 收紧之后还要确认真的只剩我们能碰（按 SID 判断，不看显示名）
    if not acl_is_private(path):
        raise RuntimeError(f"目录 ACL 里还有外人能进：{foreign_aces(path)}")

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

    # 提取出来的编译器也要验签名：它出的安装包是要发给用户的
    if not verify_signature(compiler_path):
        print("错误: 提取出的 iscc.exe 签名无效")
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
        # 下载与解压都在这个目录里进行，先把权限收紧；
        # 收不紧就放弃构建（别在人人可写的目录里执行下载来的东西）
        try:
            restrict_acl(temp_path)
        except Exception as exc:
            print(f"错误: 没能收紧临时目录权限，放弃构建: {exc}")
            return False

        # 下载 Inno Setup（官方发布页 + 摘要校验 + 签名校验）
        inno_installer = temp_path / "inno_setup.exe"

        if not download_file(INNO_SETUP_URL, str(inno_installer), INNO_SETUP_SHA256):
            return False
        if not verify_signature(inno_installer):
            print("错误: 下载到的安装包签名无效")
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