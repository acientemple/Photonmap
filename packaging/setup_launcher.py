#!/usr/bin/env python3
"""
PhotonMap 安装程序启动器
自包含安装程序的入口点
"""

import hashlib
import os
import sys
import subprocess
import tempfile
import shutil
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


def private_temp_dir(prefix: str) -> Path:
    """本次运行专属的临时目录，权限收紧到只有当前用户 + SYSTEM + 管理员。

    收紧失败就抛异常（调用方必须中止并删掉目录）：权限没收紧的目录里
    下载来的可执行文件，可能在「校验完、执行前」被人换掉（TOCTOU）。
    """
    path = Path(tempfile.mkdtemp(prefix=prefix))
    if os.name != "nt":
        return path
    try:
        whoami = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            capture_output=True, text=True, timeout=30,
        ).stdout
        fields = [part.strip().strip('"') for part in whoami.split(",")]
        sid = fields[1] if len(fields) > 1 else ""
        if not sid:
            raise RuntimeError("取不到当前用户的 SID")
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
    except Exception:
        shutil.rmtree(path, ignore_errors=True)
        raise
    return path


def download_inno_setup():
    """下载 Inno Setup 安装包：校验 SHA-256 与数字签名后才返回路径。

    返回 (安装包路径, 存放它的私有目录)。"""
    print("正在下载 Inno Setup...")

    import requests

    try:
        work_dir = private_temp_dir("innosetup_")
    except Exception as exc:
        print(f"错误: 没能建权限收紧的临时目录，放弃下载: {exc}")
        return None, None
    inno_installer = str(work_dir / "innosetup_install.exe")

    try:
        print(f"下载源: {INNO_SETUP_URL}")
        response = requests.get(INNO_SETUP_URL, stream=True, timeout=120)
        response.raise_for_status()
        with open(inno_installer, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
    except Exception as e:
        print(f"下载失败: {e}")
        shutil.rmtree(work_dir, ignore_errors=True)
        return None, None

    actual = sha256_of(inno_installer)
    if actual != INNO_SETUP_SHA256:
        print(f"SHA-256 校验失败：期望 {INNO_SETUP_SHA256}")
        print(f"             实际 {actual}")
        shutil.rmtree(work_dir, ignore_errors=True)
        return None, None
    print("SHA-256 校验通过")

    if not verify_signature(inno_installer):
        print("签名校验失败，已删除下载文件")
        shutil.rmtree(work_dir, ignore_errors=True)
        return None, None

    print("下载完成！")
    return inno_installer, work_dir


def extract_inno_setup(iscc_path):
    """提取 Inno Setup 编译器"""
    print("提取 Inno Setup 编译器...")

    try:
        temp_path = private_temp_dir("inno_extract_")
    except Exception as exc:
        print(f"错误: 没能建权限收紧的临时目录，放弃提取: {exc}")
        return None, None

    try:
        # 提取文件
        subprocess.run([str(iscc_path), "/extract", str(temp_path)], check=True)

        # 找到编译器
        compiler_path = temp_path / "compiler" / "iscc.exe"
        if compiler_path.exists():
            # 提取出来的 iscc.exe 也要验签名：编译器出的安装包是要发给用户的
            if not verify_signature(compiler_path):
                print("错误: 提取出的 iscc.exe 签名无效")
                shutil.rmtree(temp_path, ignore_errors=True)
                return None, None
            return str(compiler_path), temp_path
        else:
            print("错误: 未找到 iscc.exe")
            return None, None
    except Exception as e:
        print(f"提取失败: {e}")
        shutil.rmtree(temp_path, ignore_errors=True)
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
    inno_installer, inno_dir = download_inno_setup()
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
        # 清理临时文件（含下载目录与提取出来的编译器）
        if inno_installer and os.path.exists(inno_installer):
            os.remove(inno_installer)
        if inno_dir:
            shutil.rmtree(inno_dir, ignore_errors=True)
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)


def main():
    """主函数"""
    print("=" * 60)
    print("PhotonMap 安装程序构建工具")
    print("=" * 60)
    print()

    print("这个工具将:")
    print("1. 自动下载 Inno Setup（校验 SHA-256 与数字签名）")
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
