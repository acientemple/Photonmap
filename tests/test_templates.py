# -*- coding: utf-8 -*-
"""模板渲染校验：所有 Jinja2 模板都要能真的渲染出来。

模板是嵌在 HTML 里的 Jinja2，改坏了平时没感觉——只有打开那个引擎的页面时
才炸。CI 与本地都靠这一条兜底。

**为什么必须真渲染，而不是只 parse**：
`Environment().parse()` 只认标签拼写错误（`{% bogus %}`），
`{% if %}` 忘了 `{% endif %}` 这类块不配对照样通过 —— 而那正是改模板时最常犯的错。
只有渲染才会暴露。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from check_templates import FAKE_OPTIONS, FAKE_PENDING, FAKE_PHOTOS  # noqa: E402

from photonmap.api.common import (  # noqa: E402
    AMAP_TILES,
    ENGINES,
    GOOGLE_TILES,
)
from photonmap.library import ASSET_PREFIX  # noqa: E402
from photonmap.live import make_env  # noqa: E402


def _context() -> dict:
    """所有模板的公共渲染上下文。

    照片和待确认各给一条：空列表会让部分分支走不到，
    模板里那些分支里的语法错误就抓不出来了。
    """
    return {
        "photos": FAKE_PHOTOS,
        "pending": FAKE_PENDING,
        "version": 1,
        "options": dict(FAKE_OPTIONS),
        "asset_prefix": ASSET_PREFIX,
        "poll_ms": 2000,
        "coord_label": "WGS-84",
        "coord_system": "wgs84",
        "session": "TESTSESSION",
        "keys": {"google": "", "baidu": "", "amap": "", "amap_js": "", "amap_js_code": ""},
        "ai_available": False,
        "engines": [
            {"id": "leaflet", "name": "Leaflet", "available": True, "reason": "", "option": []}
        ],
        "tiles": [],
        "amap_tiles": AMAP_TILES,
        "google_tiles": GOOGLE_TILES,
    }


def test_shell_template_renders():
    """壳页面必须能渲染出来。"""
    html = make_env().get_template("shell.html").render(**_context())
    assert "<!DOCTYPE html>" in html
    assert len(html) > 1000


@pytest.mark.parametrize("engine", sorted(ENGINES))
def test_engine_template_renders(engine):
    """四个地图引擎的页面都要能渲染出来。"""
    spec = ENGINES[engine]
    template_name = spec.get("template")
    if not template_name:
        pytest.skip(f"引擎 {engine} 没有自己的模板")
    html = make_env().get_template(template_name).render(**_context())
    assert "<!DOCTYPE html>" in html
    # 渲染出来的是完整页面，不是被异常吞掉一半
    assert "</html>" in html


def test_broken_template_is_detected():
    """反向验证：块不配对必须被抓到。

    这条是给校验本身做的体检 —— 哪天这个检查退化成「什么都不报」，
    这条用例会先红。

    注意要写**真的**不配对：`{% if %}` 忘了 `{% endif %}`。
    写成 `{% if %}<div>{% endif %}` 是配对的，Jinja2 不会报错。
    """
    from jinja2 import TemplateError

    env = make_env()
    broken = "{% if x %}<div>没有 endif"
    with pytest.raises(TemplateError):
        env.from_string(broken).render()
