"""导出高德官方地图网页。需要高德 JS API 的 Key 与安全密钥。"""

from __future__ import annotations

import os

from .html_base import HtmlExporter

ENV_KEY = "AMAP_JS_KEY"
ENV_CODE = "AMAP_JS_CODE"


class AmapMapExporter(HtmlExporter):
    name = "amap_maps"
    template_name = "amap_maps.html"
    coord_system = "gcj02"

    def __init__(
        self,
        amap_js_key: str | None = None,
        amap_js_code: str | None = None,
        **options,
    ):
        resolved_key = amap_js_key or os.environ.get(ENV_KEY, "")
        resolved_code = amap_js_code or os.environ.get(ENV_CODE, "")
        super().__init__(
            amap_js_key=resolved_key,
            amap_js_code=resolved_code,
            **options,
        )
        self.amap_js_key = resolved_key
        self.amap_js_code = resolved_code
