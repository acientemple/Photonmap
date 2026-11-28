"""导出 Leaflet 网页：无需任何密钥，用 ArcGIS 的 WGS-84 底图。

不用 OSM 官方公共瓦片：它们的政策不许应用嵌入，会被 403 拦截。
"""

from __future__ import annotations

from ..tiles import tiles_with_max_zoom
from .html_base import HtmlExporter

DEFAULT_TILES = tiles_with_max_zoom(19)


class LeafletExporter(HtmlExporter):
    name = "leaflet"
    template_name = "leaflet.html"
    coord_system = "wgs84"
    tiles = DEFAULT_TILES
