#!/usr/bin/env python3
"""
一键构建 PhotonMap 的 Windows 安装包（setup.exe）

流程：
  1. 检查 dist\\PhotonMap 目录版程序是否存在
  2. 检查 Inno Setup 编译器（ISCC.exe），没有就自动下载并静默安装
  3. 调用 ISCC 编译 packaging\\photonmap.iss
  4. 输出 dist\\PhotonMap_Setup_<版本>.exe

用法：
  python packaging\\create_master_setup.py
"""

import hashlib
import os
import sys
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

VERSION = "0.1.0"

# Inno Setup 官方安装包：只从发行方自己的 GitHub 发布页取，版本写死，
# SHA-256 取自 jrsoftware/issrc 的 Release API（发行方发布的摘要）。
# 不用第三方镜像：镜像被投毒时，摘要校验这一步就能挡住。
INNO_SETUP_FILES = [
    (
        "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe",
        "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c",
    ),
    (
        "https://github.com/jrsoftware/issrc/releases/download/is-6_5_4/innosetup-6.5.4.exe",
        "fa73bf47a4da250d185d07561c2bfda387e5e20db77e4570004cf6a133cc10b1",
    ),
    (
        "https://github.com/jrsoftware/issrc/releases/download/is-6_3_2/innosetup-6.3.2.exe",
        "8230c521688841b590d5f62a21dfa1603db1c7c04c8b652ba237e9a248c40cde",
    ),
]

# 允许的数字签名发布者：Inno Setup 现在的发布者是 Pyrsys B.V.，
# 旧版本是 JR Software。两个都放行，其他一律拒绝。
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

# 常见安装位置。C:\temp 是任何用户都能写的目录，
# 所以下面每个候选都要再验一次数字签名（见 find_iscc）。
ISCC_CANDIDATES = [
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    r"C:\temp\InnoSetup6\ISCC.exe",
]


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256_of(path) -> str:
    """文件的 SHA-256（十六进制小写）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_digest(path, expected: str) -> bool:
    """校验 SHA-256；不匹配就删掉文件并返回 False（没校验过的二进制绝不执行）。"""
    actual = sha256_of(path)
    if actual == expected:
        return True
    log(f"  SHA-256 校验失败：期望 {expected}")
    log(f"               实际 {actual}")
    try:
        os.remove(path)
    except OSError:
        pass
    return False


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
    except Exception as exc:  # 没装 PowerShell 等情况
        log(f"  签名检查跳过：{exc}")
        return True
    status, _, subject = out.partition("|")
    if status != "Valid":
        log(f"  数字签名无效：{status}")
        return False
    if not any(word.lower() in (subject or "").lower() for word in INNO_SIGNER_KEYWORDS):
        log(f"  签名发布者不对：{subject}")
        return False
    return True


def private_temp_dir(prefix: str) -> Path:
    """本次运行专属的临时目录，权限收紧到只有当前用户 + SYSTEM + 管理员。

    收紧失败就抛异常（调用方必须中止并删掉目录）：权限没收紧的目录里
    下载来的可执行文件，可能在「校验完、执行前」被人换掉（TOCTOU）。
    用 SID 而不是名字，因为内置组名在中文 Windows 上是本地化的。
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


def download_inno_setup(dest: Path) -> bool:
    """下载 Inno Setup 安装包到 dest：先校验 SHA-256，再校验数字签名。

    dest 应当位于 private_temp_dir() 建出来的目录里——校验和执行之间
    文件不会被别人换掉。"""
    for url, expected in INNO_SETUP_FILES:
        log(f"  下载 Inno Setup: {url}")
        try:
            with urllib.request.urlopen(url, timeout=120) as resp, open(dest, "wb") as out:
                shutil.copyfileobj(resp, out)
        except Exception as exc:
            log(f"  失败：{exc}")
            dest.unlink(missing_ok=True)
            continue
        if not verify_digest(dest, expected):
            log("  摘要不符，已删除，换下一个版本")
            continue
        if not verify_signature(dest):
            log("  签名不对，已删除，换下一个版本")
            dest.unlink(missing_ok=True)
            continue
        log(f"  校验通过（SHA-256 + 数字签名），{dest.stat().st_size / 1024 / 1024:.1f} MB")
        return True
    return False


def find_iscc():
    """查找 ISCC.exe。两条硬要求：

    1. 必须有有效的数字签名（公共目录里的可执行文件可能被人替换过）；
    2. 不在共享可写目录（如 C:\\temp）里直接执行——先把整个编译器目录
       复制到权限收紧的私有目录，在那边重新验签后再用。

    返回 (编译器路径, 需要清理的私有目录或 None)。"""
    candidates = []
    found = shutil.which("ISCC")
    if found:
        candidates.append(Path(found))
    candidates.extend(Path(p) for p in ISCC_CANDIDATES)
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")
    for candidate in candidates:
        if not candidate.exists():
            continue
        if not verify_signature(candidate):
            log(f"  跳过签名无效的编译器：{candidate}")
            continue
        if acl_allows_others_write(candidate.parent):
            copied = copy_to_private_dir(candidate)
            if copied is None:
                continue
            path, work_dir = copied
            log(f"  编译器所在目录别人也能写，已复制到私有目录后使用：{path}")
            return path, work_dir
        return candidate, None
    return None, None


def is_shared_path(path: Path) -> bool:
    """路径是不是在普通用户可写的目录里（如 C:\\temp）。

    判断依据是目录 ACL：有没有外人能写/删/改权限（按 SID 判断），
    不靠硬编码的路径片段——那些规则既不全也会误伤。
    """
    try:
        return acl_allows_others_write(path)
    except Exception as exc:
        log(f"  （读不到 {path} 的 ACL，按「不安全」处理：{exc}）")
        return True


def copy_to_private_dir(exe: Path):
    """把编译器整个目录复制到权限收紧的私有目录，并在那边重新验签。

    共享目录里的可执行文件在「验签完、执行前」可能被人换掉；
    复制出来的副本带着私有目录的 ACL，就没这个问题了。"""
    try:
        work_dir = private_temp_dir("iscc_")
    except Exception as exc:
        log(f"  没能建私有目录：{exc}")
        return None
    try:
        target = work_dir / exe.parent.name
        shutil.copytree(exe.parent, target, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.tmp", "*.bak"))
        copied = target / exe.name
        if not copied.exists():
            raise RuntimeError(f"复制后找不到 {copied}")
        if not verify_signature(copied):
            raise RuntimeError("复制出来的编译器签名无效")
        return copied, work_dir
    except Exception as exc:
        log(f"  复制到私有目录失败：{exc}")
        shutil.rmtree(work_dir, ignore_errors=True)
        return None


def install_inno_setup(install_dir: Path):
    """下载并静默安装 Inno Setup，返回 (ISCC 路径, 私有目录或 None)"""
    log("未检测到 Inno Setup，正在自动下载安装...")
    try:
        work_dir = private_temp_dir("innosetup_")
    except Exception as exc:
        log(f"错误: 没能建权限收紧的临时目录，放弃下载：{exc}")
        return None, None
    installer = work_dir / "innosetup_silent.exe"
    if not download_inno_setup(installer):
        shutil.rmtree(work_dir, ignore_errors=True)
        log("错误: Inno Setup 下载或校验失败，请检查网络后重试。")
        log("也可手动安装: https://jrsoftware.org/isdl.php")
        return None, None

    log(f"  静默安装到: {install_dir}")
    cmd = [
        str(installer),
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
        f"/DIR={install_dir}",
    ]
    try:
        subprocess.run(cmd, check=True, timeout=300)
    except Exception as e:
        log(f"  安装失败: {e}")
        return None, None
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    iscc = install_dir / "ISCC.exe"
    if iscc.exists():
        log("  Inno Setup 安装成功")
        return iscc, None
    log("  错误: 安装后仍未找到 ISCC.exe")
    return None, None


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    packaging_dir = project_root / "packaging"
    app_dir = project_root / "dist" / "PhotonMap"
    iss_file = packaging_dir / "photonmap.iss"

    log("=" * 56)
    log("PhotonMap 安装包构建工具")
    log("=" * 56)

    # 1. 检查目录版程序
    if not (app_dir / "PhotonMap.exe").exists():
        log("错误: 未找到 dist\\PhotonMap\\PhotonMap.exe")
        log("请先构建目录版程序：")
        log(r"  .venv\Scripts\python.exe -m PyInstaller packaging\photonmap.spec")
        return 1

    if not iss_file.exists():
        log(f"错误: 未找到安装脚本 {iss_file}")
        return 1

    # 1.5 图标不存在则自动生成
    icon = packaging_dir / "app.ico"
    if not icon.exists():
        log("未找到图标，正在生成...")
        subprocess.run(
            [sys.executable, str(packaging_dir / "make_icon.py")],
            check=False,
        )
        if not icon.exists():
            log("错误: 图标生成失败（需要 Pillow）。")
            return 1

    # 2. 查找 Inno Setup
    iscc, work_dir = find_iscc()
    if not iscc:
        # 装到当前用户自己的目录（不是 C:\temp 这类人人可写的地方）
        tools_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PhotonMap" / "tools"
        iscc, work_dir = install_inno_setup(tools_dir / "InnoSetup6")
        if not iscc:
            return 1
    log(f"使用编译器: {iscc}")

    try:
        # 3. 编译（中文语言包随仓库走：packaging\languages\ChineseSimplified.isl，
        #    不联网下载，也不往编译器安装目录里塞文件）
        log("开始编译安装包...")
        result = subprocess.run(
            [str(iscc), str(iss_file)],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=900,
        )
        if result.returncode != 0:
            log("编译失败！输出如下：")
            log(result.stdout[-3000:])
            log(result.stderr[-2000:])
            return 1

        # 4. 报告结果
        output = project_root / "dist" / f"PhotonMap_Setup_{VERSION}.exe"
        if output.exists():
            size = output.stat().st_size / 1024 / 1024
            log("=" * 56)
            log("构建成功！")
            log(f"安装包: {output}")
            log(f"大小:   {size:.1f} MB")
            log("=" * 56)
            return 0

        log("编译完成，但未找到预期输出文件：")
        log(result.stdout[-2000:])
        return 1
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
