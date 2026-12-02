"""侧栏页面（shell.html）的内联脚本要做语法体检。

页面里一个逗号写错，整段脚本就静默失效 —— 侧栏的目录树、导入入口全废，
浏览器只抛一句 SyntaxError，很容易漏。这里把内联脚本抠出来，把 Jinja
占位符换成 null，再用 node --check 过一遍语法。
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = (Path(__file__).resolve().parents[1] / "photonmap"
            / "templates" / "shell.html")
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="需要 node 才能做语法体检")

SCRIPT_RE = re.compile(r"<script>\s*(.*?)\s*</script>", re.S)


def test_shell_html_inline_script_parses(tmp_path):
    html = TEMPLATE.read_text(encoding="utf-8")
    scripts = [m.group(1) for m in SCRIPT_RE.finditer(html)]
    assert scripts, "shell.html 里没找到内联脚本"
    for index, body in enumerate(scripts):
        # 占位符换成 null：只关心语法，不需要真值
        source = re.sub(r"\{\{.*?\}\}", "null", body, flags=re.S)
        target = tmp_path / f"shell_inline_{index}.js"
        target.write_text(source, encoding="utf-8")
        result = subprocess.run([NODE, "--check", str(target)],
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr


def test_shell_html_keeps_folder_collapse_and_delete():
    """目录树的两个新能力不能被后来的改动悄悄弄没了。"""
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "place-caret" in html, "文件夹缺少收起/展开的按钮"
    assert "remove-folder" in html, "文件夹缺少删除入口"
    assert "group.display" in html, "目录树没有照显示路径还原层级"


def test_shell_html_shows_file_name_not_embedded_place_name():
    """地点行显示的必须是文件名，不是文件内部记的旧地名。

    导出时写进 KML 的地名（崇头镇）常与用户后来改的文件名（云和梯田）不一致，
    显示时要跟着文件名走，旧地名只留作悬停提示。
    """
    html = TEMPLATE.read_text(encoding="utf-8")
    # 地点行的显示名赋值：必须以 place.name 开头
    assigns = re.findall(r"label\.textContent = ([^;]+);", html)
    assert assigns, "没找到地点行的显示名赋值"
    assert any(text.strip().startswith("place.name") for text in assigns), \
        "地点行没有优先显示文件名，实际是：" + repr(assigns)
    assert not any(text.strip().startswith("place.place") for text in assigns), \
        "地点行仍在用文件内部记的旧地名当显示名"
    assert "原记录地名" in html, "旧地名没有降级为悬停提示"
