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
    assert any(label in h for h in hits), f"抓到了但标签不对：{hits}"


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


def test_history_scan_finds_nothing_in_clean_repo():
    """扫当前仓库的历史不该有东西 —— 有就说明仓库不干净。"""
    from scan_secrets import scan_history

    problems = scan_history()
    assert problems == [], "历史里有疑似密钥：" + "; ".join(problems[:5])
