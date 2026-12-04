# -*- coding: utf-8 -*-
"""扫仓库里有没有硬编码的密钥。

为什么自己写而不用 gitleaks：gitleaks-action 不接受输入参数，它内部固定的
扫描命令与当前 gitleaks 版本不兼容（报 "failed to scan Git repository"）；
而引第三方二进制又要多一条下载链路。本项目的密钥形态很明确——地图 key、
访问令牌、Cookie——自己扫反而更准，误报更少。

扫的范围：
1. 工作树里的所有文本文件
2. Git 历史里的每一版内容

用法：
    python tools/scan_secrets.py
退出码非 0 表示发现了疑似密钥。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 目录与文件：跳过
SKIP_DIRS = {
    ".git", ".venv", "venv", "build", "dist", "tmp", "out", "out_photos",
    "node_modules", "__pycache__", ".pytest_cache", ".workbuddy", ".claude",
    ".remember", ".superpowers", ".playwright-mcp", ".serena",
}
SKIP_SUFFIX = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".tiff",
    ".zip", ".gz", ".exe", ".dll", ".pyd", ".pyc", ".whl", ".pdf",
    ".woff", ".woff2", ".ttf", ".mp4", ".mov", ".livp", ".heic",
}

# 疑似密钥的规则：(正则, 说明)
# 只收「看起来像真密钥」的：足够长的随机串、带明确前缀的令牌。
# 短串、明显的占位符（TESTKEY / xxxxx / your-key-here）一律不算。
RULES: list[tuple[re.Pattern[str], str]] = [
    # Anthropic / OpenAI 风格的令牌
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{40,}"), "Anthropic API key"),
    (re.compile(r"\bsk-[A-Za-z0-9]{32,}"), "OpenAI 风格 API key"),
    # GitHub 个人访问令牌
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "GitHub token"),
    # AWS access key id
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "AWS access key id"),
    # Google API key（AIza 开头，35 位）
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "Google API key"),
    # 高德 / 百度地图 key（32 位十六进制或 base64 风格）
    (re.compile(r"\b[0-9a-f]{32}\b"), "疑似 32 位十六进制密钥"),
    # Gitee / GitLab 私人令牌
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), "GitLab token"),
    (re.compile(r"\bgitee_[A-Za-z0-9]{32,}"), "Gitee token"),
    # Slack / Stripe 这类带明确前缀的
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), "Slack token"),
    (re.compile(r"\b[pk|rk]_live_[A-Za-z0-9]{20,}"), "Stripe key"),
]

# 明显的占位符：命中这些就放过
PLACEHOLDER = re.compile(
    r"(TEST|test|dummy|fake|example|sample|placeholder|your[_-]?|xxxx|"
    r"changeme|redacted|\.\.\.|<[^>]*>|\{\{[^}]*\}\})",
    re.IGNORECASE,
)


def _is_placeholder(text: str) -> bool:
    """整行或命中片段里出现占位符词，就算不是真密钥。"""
    return bool(PLACEHOLDER.search(text))


def scan_text(text: str) -> list[str]:
    """在一段文本里找疑似密钥，返回命中说明列表。"""
    hits: list[str] = []
    for pattern, label in RULES:
        for match in pattern.finditer(text):
            # 取所在行：占位符常出现在同一行（如注释里的示例）
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            if line_end < 0:
                line_end = len(text)
            line = text[line_start:line_end]
            if _is_placeholder(line):
                continue
            hits.append(f"{label}: {match.group(0)[:12]}…（行 {text[:match.start()].count(chr(10)) + 1}）")
    return hits


def scan_worktree() -> list[str]:
    """扫工作树里的文本文件。"""
    problems: list[str] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIX:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for hit in scan_text(text):
            rel = path.relative_to(ROOT).as_posix()
            problems.append(f"{rel} — {hit}")
    return problems


def scan_history() -> list[str]:
    """扫 Git 历史里的每一版内容。

    密钥常常是很久以前提交进来的，只扫当前工作树会漏掉。
    用 `git log -p` 把所有补丁拿出来扫。
    """
    problems: list[str] = []
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-p", "--all", "--no-color"],
            capture_output=True,
            text=True,
            timeout=300,
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as err:
        return [f"读不了 Git 历史：{err}"]

    if result.returncode != 0:
        return [f"git log 失败：{result.stderr[:200]}"]

    current_file = ""
    for line in result.stdout.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            continue
        if not line.startswith("+") or current_file in SKIP_DIRS:
            continue
        if any(part in SKIP_DIRS for part in Path(current_file).parts):
            continue
        for hit in scan_text(line[1:]):
            problems.append(f"历史提交 {current_file} — {hit}")
    return problems


def main() -> int:
    print("扫工作树…")
    worktree = scan_worktree()
    print("扫 Git 历史…")
    history = scan_history()

    problems = worktree + history
    if problems:
        print("发现疑似密钥：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        print(f"\n共 {len(problems)} 处。确认是占位符的话，把关键词加进 "
              f"tools/scan_secrets.py 的 PLACEHOLDER。", file=sys.stderr)
        return 1

    print("未发现硬编码的密钥")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
