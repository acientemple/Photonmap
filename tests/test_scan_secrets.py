# -*- coding: utf-8 -*-
"""密钥扫描器的用例。

这个扫描器是 CI 里唯一拦「密钥进仓库」的关卡，它自己退化了就成了摆设。
所以既测「能抓到」，也测「不会误报」。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from scan_secrets import PLACEHOLDER, scan_text  # noqa: E402


@pytest.mark.parametrize(
    "text,label",
    [
        ('key = "sk-ant-api03-' + "a" * 40 + '"', "Anthropic API key"),
        ('token = "ghp_' + "b" * 36 + '"', "GitHub token"),
        ('aws = "AKIA' + "C" * 16 + '"', "AWS access key id"),
        ('k = "AIza' + "d" * 35 + '"', "Google API key"),
        ('t = "gitee_' + "e" * 32 + '"', "Gitee token"),
        ('s = "xoxb-' + "f" * 12 + '"', "Slack token"),
    ],
)
def test_detects_real_looking_keys(text, label):
    """像真密钥的必须抓到。"""
    hits = scan_text(text)
    assert hits, f"没抓到：{text[:40]}"
    assert any(label in h for h, _ in hits), f"抓到了但标签不对：{hits}"


@pytest.mark.parametrize(
    "text",
    [
        'key = "TESTKEY"',
        'key = "your-api-key-here"',
        'ak = "<AMAP_KEY>"',
        'token = "{{ GITHUB_TOKEN }}"',
        "ak = ''",
        '# 密钥走环境变量，不写进代码',
        'cookie = "REDACTED"',
    ],
)
def test_ignores_placeholders(text):
    """占位符不该报警 —— 否则 CI 天天红，就没人看了。"""
    assert scan_text(text) == [], f"误报：{text[:40]} -> {scan_text(text)}"


def test_placeholder_pattern_covers_common_words():
    """占位符词表要覆盖常见的那些。"""
    for word in ("test", "dummy", "fake", "example", "placeholder", "redacted"):
        assert PLACEHOLDER.search(f"value={word}")


def test_ignores_short_hex_strings():
    """短的十六进制串（路径哈希之类）不是密钥。"""
    # asset_key 用的是路径哈希，16 位短，不该命中 32 位的规则
    assert scan_text('asset = "a1b2c3d4e5f6a7b8"') == []


def test_history_scan_finds_no_secrets():
    """扫当前仓库的历史不该有密钥 —— 有就说明仓库不干净。"""
    from scan_secrets import scan_history

    problems = scan_history()
    secrets = [text for severity, text in problems if severity == "secret"]
    assert secrets == [], "历史里有疑似密钥：" + "; ".join(secrets[:5])


def test_history_scan_finds_no_local_paths():
    """历史里也不该有本机路径。

    这条是 2026-12-04 加的：有个提交的信息里写了
    ``C://Users//<本机用户名>//AppData//...``，公开仓库里谁都能看到。
    工具脚本里的默认输出目录也该参数化，别写死盘符。
    """
    from scan_secrets import scan_history

    problems = scan_history()
    paths = [text for severity, text in problems if severity == "path"]
    assert paths == [], "历史里有本机路径：" + "; ".join(paths[:5])


def test_detects_local_paths():
    """本机绝对路径要被认出来（级别是 path，不是 secret）。

    示例路径用拼接拼出来 —— 写成字面量的话，这个测试文件自己会被扫成命中。
    """
    sample = "C:" + chr(92) + "Users" + chr(92) + "someone" + chr(92) + "AppData"
    hits = scan_text(f'ROOT = Path(r"{sample}")')
    assert hits, "没抓到 Windows 用户目录路径"
    assert hits[0][1] == "path", f"级别不对：{hits}"
    assert "路径" in hits[0][0], f"标签不对：{hits}"


def test_ignores_generic_user_path_wording():
    """``C:\\Users\\…\\Temp`` 这种泛指写法不算泄漏。

    文档里说明「用户目录长什么样」时会这么写 —— 它没有抖出任何人的
    真实用户名，不该报警，否则误报多了就没人看这个检查了。
    """
    ellipsis = chr(8230)
    sample = "C:" + chr(92) + "Users" + chr(92) + ellipsis + chr(92) + "Temp"
    assert scan_text(f"路径形如 {sample}") == []

    dots = "C:" + chr(92) + "Users" + chr(92) + "..." + chr(92) + "Temp"
    assert scan_text(f"路径形如 {dots}") == []


def test_worktree_has_no_hardcoded_local_paths():
    """工作树里不该有硬编码的本机路径。

    工具脚本的默认输出目录应该用 ``Path.home()`` 之类，或者干脆做成参数。
    """
    from scan_secrets import scan_worktree

    problems = scan_worktree()
    paths = [text for severity, text in problems if severity == "path"]
    assert paths == [], "工作树里有本机路径：" + "; ".join(paths[:5])
