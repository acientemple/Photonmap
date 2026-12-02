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


def test_shell_html_has_undo_bar_for_deleted_items():
    """删错了得能捞回来：撤销条与它的按钮不能被后来的改动弄没了。"""
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="geo-undo"' in html, "缺少撤销条"
    assert 'id="geo-undo-btn"' in html, "撤销条缺少撤销按钮"
    assert "showUndoBar" in html, "删除后没有弹出撤销提示"
    assert "'undo'" in html, "撤销动作没有发到服务端"
    # 删除文件夹与移除文件都要接上撤销
    assert html.count("showUndoBar(batch)") >= 2, \
        "删除文件夹与移除文件应当都能撤销"


def test_shell_html_undo_text_is_not_html_string():
    """撤销条里的文件名来自本地磁盘，只能走 textContent。"""
    html = TEMPLATE.read_text(encoding="utf-8")
    # 不许用 innerHTML 拼文件名
    assert "undoText.innerHTML" not in html, "撤销提示不能用 innerHTML 拼路径"
    assert "undoText.textContent" in html, "撤销提示应当用 textContent 写文字"


def test_geo_section_lives_at_the_end_of_settings_panel():
    """地理文件功能要落在设置面板的最后面。

    约定：左栏以后新增的功能一律加在设置面板末尾，
    不要插到已有设置项中间，也不要放回侧栏主区。
    """
    html = TEMPLATE.read_text(encoding="utf-8")
    start = html.index('<div id="settings"')
    end = html.index('<div class="section" id="groups-head"', start)
    panel = html[start:end]

    assert "geo-import-head" in panel, "地理文件入口没在设置面板里"
    assert "places-list" in panel, "地点列表没在设置面板里"

    # 地理文件必须在设置面板的所有既有项目之后（回收站、密钥、EXIF、照片文件夹）
    assert panel.index("trash-head") < panel.index("geo-import-head")
    assert panel.index("key-baidu") < panel.index("geo-import-head")
    assert panel.index("write-exif") < panel.index("geo-import-head")
    assert panel.index("folder-block") < panel.index("geo-import-head")


def test_sidebar_has_a_prominent_dock_button():
    """要有个显眼的「靠边」按钮，别只留一条几像素的缝让用户猜。"""
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="side-dock"' in html, "侧栏缺少「靠边」按钮"
    assert 'id="side-restore"' in html, "收起后左沿缺少把手，用户拉不回来"
    assert "collapseSide" in html and "expandSide" in html, \
        "靠边按钮没有接到收起的逻辑上"
    assert "sideDock.addEventListener('click'" in html, "靠边按钮没绑事件"


def test_sidebar_drag_uses_pointer_events_and_frees_the_iframe():
    """拖动时必须让 iframe 停掉指针事件。

    指针压在 iframe 上时父文档收不到 pointermove，拖拽当场就断 ——
    这就是以前「左右移动不灵活」的真正原因。
    """
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "pointermove" in html, "分隔条还在用 mouse 事件"
    assert "body.side-dragging #mapframe" in html, \
        "拖动时 iframe 仍在抢指针事件，拖拽会断"
    assert "setPointerCapture" in html, "拖动没有捕获指针，移出分隔条就断了"


def test_photo_folders_start_collapsed_and_remember_state():
    """照片文件夹默认收起，点开的状态要记住，重画后不能又合上。"""
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "isOpenFolder(folder)" in html, "照片文件夹没有按记住的状态展开"
    assert "details.open = isOpenFolder(folder)" in html, \
        "照片文件夹没有按记住的状态设置展开"
    assert "photonmap:open-photo-folders" in html, "展开状态没有存进 localStorage"
    # 收起时不建里面的照片节点：几千张全建出来侧栏又长又卡
    assert "if (details.open) fillItems();" in html, \
        "照片文件夹收起时仍在建里面的照片节点"
