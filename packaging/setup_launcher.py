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

# ACL 检查：只有当前用户、SYSTEM、管理员能碰，才算「私有」。
# 判断依据是 SID，不是 icacls 显示的名字——名字在中文系统上是本地化的，
# 按名字排除既会漏（本地化名字对不上）也会误伤。
ACL_SYSTEM_SID = "S-1-5-18"          # SYSTEM
ACL_ADMINS_SID = "S-1-5-32-544"      # Administrators
ACL_OWNER_RIGHTS_SID = "S-1-3-4"     # OWNER RIGHTS：等价于属主，单独看不可信
ACL_TRUSTED_INSTALLER_SID = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"

# 叶子对象上出现这些权利，别人就能改内容
ACL_WRITE_RIGHTS = (
    "Write", "Modify", "FullControl", "Delete", "DeleteSubdirectoriesAndFiles",
    "ChangePermissions", "TakeOwnership", "AppendData", "WriteData",
    "GenericWrite", "GenericAll",
)
# 祖先目录上出现这些权利，别人就能删掉/替换我们的条目
# （WriteData/AppendData 在祖先上只是「新建别的东西」，动不了我们的，所以不算）
ACL_ANCESTOR_RIGHTS = (
    "Modify", "FullControl", "Delete", "DeleteSubdirectoriesAndFiles",
    "ChangePermissions", "TakeOwnership", "GenericWrite", "GenericAll",
)


# PowerShell 的模块目录必须跟 shell 版本对上：Windows PowerShell 5.1 与
# PowerShell 7 的模块不通用，5.1 如果先在 PSModulePath 里找到 PS7 的
# Microsoft.PowerShell.Security，会因为程序集不兼容而加载失败，Get-Acl 直接
# 变成「找不到命令」。而机器上的 PSModulePath 常常把 PS7 的目录排在前面
# （装过 PowerShell 7 就有），子进程继承它就会踩坑：属主被解析成空串，
# ACL 检查以「目录不可信」的形式误报，真正的错误还被 stderr 丢掉。
def _powershell_module_path(edition: str) -> str:
    """给子进程用的 PSModulePath：只放当前 shell 自己那套模块目录。"""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    if edition == "desktop":
        return ";".join([
            os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "Modules"),
            os.path.join(program_files, "WindowsPowerShell", "Modules"),
        ])
    return os.path.join(program_files, "PowerShell", "7", "Modules")


# (可执行文件, shell 版本)：先 Windows PowerShell 5.1，再退回 PowerShell 7
POWERSHELL_VARIANTS = (("powershell", "desktop"), ("pwsh", "core"))


class PowerShellUnavailable(RuntimeError):
    """机器上根本调不动 PowerShell。"""


def run_powershell(script: str, timeout: int = 60) -> tuple:
    """跑一段 PowerShell，返回 (stdout, stderr)。

    每个 shell 都配自己的 PSModulePath（见 _powershell_module_path）。
    依次试 5.1 和 7，都没有产出才算失败；一个 shell 都没有则抛
    PowerShellUnavailable。
    """
    problems = []
    for exe, edition in POWERSHELL_VARIANTS:
        env = dict(os.environ)
        env["PSModulePath"] = _powershell_module_path(edition)
        try:
            result = subprocess.run(
                [exe, "-NoProfile", "-Command", script],
                capture_output=True, text=True, timeout=timeout, env=env,
            )
        except FileNotFoundError:
            continue  # 没装这个 shell，试下一个
        except OSError as exc:
            problems.append(f"{exe}: {exc}")
            continue
        out = (result.stdout or "").strip()
        err = (result.stderr or "").strip()
        if out:
            return out, err
        detail = err[:200] if err else f"退出码 {result.returncode}"
        problems.append(f"{exe}: {detail}")
    if problems:
        return "", "；".join(problems)
    raise PowerShellUnavailable("找不到 PowerShell（既没有 powershell 也没有 pwsh）")


def current_user_sid() -> str:
    """当前用户的 SID。"""
    out = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    fields = [part.strip().strip('"') for part in out.split(",")]
    return fields[1] if len(fields) > 1 else ""


def trusted_sids() -> tuple:
    """算「自己人」的 SID：当前用户、SYSTEM、管理员、Windows Installer。"""
    return (
        current_user_sid(),
        ACL_SYSTEM_SID,
        ACL_ADMINS_SID,
        ACL_TRUSTED_INSTALLER_SID,
    )


# 同一个路径的 ACL 只读一次（path_is_trusted 会逐级问祖先）
_ACL_CACHE: dict = {}


def acl_info(path) -> tuple:
    """读一个路径的 ACL：返回 (属主 SID, [(允许项 SID, 权限)])。

    一次 PowerShell 调用搞定，属主和允许项都按 SID 拿到。
    """
    key = str(path)
    if key in _ACL_CACHE:
        return _ACL_CACHE[key]
    script = (
        "$o = (Get-Acl -LiteralPath '{path}').Owner;"
        "$owner = '';"
        "try {{ $owner = ([System.Security.Principal.NTAccount]$o)"
        ".Translate([System.Security.Principal.SecurityIdentifier]).Value }}"
        "catch {{ $owner = $o }};"
        "$out = @();"
        "foreach ($ace in (Get-Acl -LiteralPath '{path}').Access) {{"
        "  if ($ace.AccessControlType -ne 'Allow') {{ continue }};"
        "  $sid = $null;"
        "  try {{ $sid = $ace.IdentityReference"
        ".Translate([System.Security.Principal.SecurityIdentifier]).Value }}"
        "  catch {{ $sid = $ace.IdentityReference.Value }};"
        "  $out += ($sid + '|' + $ace.FileSystemRights.ToString())"
        "}};"
        "'OWNER|' + $owner + '|' + ($out -join ';')"
    ).format(path=str(path).replace("'", "''"))
    text, stderr = run_powershell(script)
    if not text.startswith("OWNER|"):
        raise RuntimeError(f"读不到 {path} 的 ACL：{stderr[:200] or text[:200]}")
    _, owner, rest = text.split("|", 2)
    if not owner:
        # Get-Acl 没成功：属主会是空串。宁可在这里报错，也不要让它一路走到
        # 「目录不可信」——那个结论会掩盖真正的错误。
        raise RuntimeError(
            f"读不到 {path} 的属主：{stderr[:200] or 'Get-Acl 没有返回属主'}"
        )
    entries = []
    if rest:
        for item in rest.split(";"):
            sid, _, rights = item.partition("|")
            entries.append((sid, rights))
    _ACL_CACHE[key] = (owner, entries)
    return owner, entries


def owner_is_trusted(path) -> bool:
    """属主是不是当前用户 / SYSTEM / 管理员 / Windows Installer。"""
    owner, _ = acl_info(path)
    return owner in trusted_sids()


def foreign_aces(path, rights_of_interest=None) -> list:
    """ACL 里「允许」但不属于「自己人」的条目。

    OWNER RIGHTS 条目只在属主可信时才算无害。
    返回 [(sid, rights)]；rights_of_interest 给定时只关心含这些关键字的。
    """
    owner, entries = acl_info(path)
    trusted = trusted_sids()
    foreign = []
    for sid, rights in entries:
        if sid in trusted:
            continue
        if sid == ACL_OWNER_RIGHTS_SID and owner in trusted:
            continue  # 等价于属主的权限，属主可信就无害
        if rights_of_interest and not any(w in rights for w in rights_of_interest):
            continue
        foreign.append((sid, rights))
    return foreign


def acl_is_private(path) -> bool:
    """路径上没有外人能进的 ACE，且属主可信。"""
    return not foreign_aces(path) and owner_is_trusted(path)


def acl_allows_others_write(path) -> bool:
    """路径上有没有外人能写/删/改权限。"""
    return bool(foreign_aces(path, ACL_WRITE_RIGHTS))


def path_is_trusted(path) -> bool:
    """路径本身、以及每一级祖先目录，都没有外人能改写/删掉我们的条目，
    属主也都可信。"""
    target = Path(path)
    for index, candidate in enumerate([target, *target.parents]):
        if not owner_is_trusted(candidate):
            return False
        rights = ACL_WRITE_RIGHTS if index == 0 else ACL_ANCESTOR_RIGHTS
        if foreign_aces(candidate, rights):
            return False
    return True


def private_base_dir() -> Path:
    r"""私有工作目录的根：%LOCALAPPDATA%\PhotonMap\build。

    刻意不用 %TEMP%：临时目录经常对别的账户开放 Modify（甚至
    DeleteSubdirectoriesAndFiles），那样别人能删掉我们的工作目录再换个
    假的进来。%LOCALAPPDATA% 只有自己和管理员能动。
    """
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PhotonMap" / "build"
    base.mkdir(parents=True, exist_ok=True)
    if not path_is_trusted(base):
        raise RuntimeError(f"{base} 不可信（属主或权限有问题），不能用它放私有文件")
    return base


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
        out, _ = run_powershell(script)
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
    base = private_base_dir()
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))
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
