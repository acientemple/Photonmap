# -*- coding: utf-8 -*-
"""离线校验 Jinja2 模板：真的渲染一遍，而不是只 parse。

为什么不用 `Environment().parse()`：它只认标签拼写错误，
`{% if %}` 忘了 `{% endif %}` 这类块不配对照样通过 —— 而那正是改模板时
最常犯的错。只有真正渲染才会暴露。

用法：
    python tools/check_templates.py
退出码非 0 表示有模板坏了。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jinja2 import TemplateError  # noqa: E402

from photonmap.api.common import (  # noqa: E402
    AMAP_TILES,
    ENGINES,
    GOOGLE_TILES,
)
from photonmap.library import ASSET_PREFIX  # noqa: E402
from photonmap.live import make_env  # noqa: E402

# 渲染每个模板要用的假上下文。
# 故意给空列表 / 空字典：模板里的循环与条件分支都要真的走到，
# 否则某些分支里的语法错误仍然抓不到。
FAKE_OPTIONS = {
    "live": True,
    "api_key": "TESTKEY",
    "ak": "TESTAK",
    "amap_js_key": "TESTAMAPKEY",
    "amap_js_code": "TESTAMAPCODE",
    "coord_system": "wgs84",
    "coord_label": "WGS-84",
    "pending": [],
}

FAKE_PHOTOS = [
    {
        "key": "k0",
        "name": "p0.jpg",
        "title": "p0.jpg",
        "lat": 30.0,
        "lon": 120.0,
        "wgs_lat": 30.0,
        "wgs_lon": 120.0,
        "thumb": "/files/thumbs/k0.jpg",
        "marker": "/files/markers/k0.jpg",
        "full": "/files/full/k0",
        "kind": "photo",
        "status": "located",
        "source": "exif",
        "taken_at": "2024-05-01 10:00:00",
        "folder": "旅行/2024",
        "size": 1024,
        "altitude": None,
        "livp": False,
        "livp_media": "",
        "original": "api/original/k0",
        "media": "/api/transcode/k0",
    }
]

FAKE_PENDING = [
    {
        "key": "k1",
        "name": "p1.jpg",
        "title": "p1.jpg",
        "candidate": {"lat": 30.1, "lon": 120.1},
        "thumb": "/files/thumbs/k1.jpg",
        "marker": "/files/markers/k1.jpg",
        "kind": "photo",
        "taken_at": "2024-05-01 11:00:00",
        "folder": "",
    }
]


def _base_context() -> dict:
    """所有模板都要的公共变量。"""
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
            {
                "id": "leaflet",
                "name": "Leaflet",
                "available": True,
                "reason": "",
                "option": [],
            }
        ],
        "tiles": [],
        "amap_tiles": AMAP_TILES,
        "google_tiles": GOOGLE_TILES,
    }


def render_all() -> list[str]:
    """渲染每一个模板，返回错误信息列表（空列表 = 全过）。"""
    env = make_env()
    problems: list[str] = []

    # 壳页面
    try:
        env.get_template("shell.html").render(**_base_context())
    except TemplateError as err:
        problems.append(f"shell.html: {err}")

    # 四个地图引擎页面
    for engine, spec in ENGINES.items():
        template_name = spec.get("template")
        if not template_name:
            continue
        ctx = _base_context()
        # 各引擎页的 options 字段不一样，逐个补齐
        ctx["options"] = dict(FAKE_OPTIONS)
        try:
            env.get_template(template_name).render(**ctx)
        except TemplateError as err:
            problems.append(f"{template_name}（引擎 {engine}）: {err}")

    return problems


def main() -> int:
    problems = render_all()
    if problems:
        print("模板渲染失败：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("全部模板渲染正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
