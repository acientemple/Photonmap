"""底图瓦片配置。

**为什么不用 OpenStreetMap 官方公共瓦片**：
OSM 的瓦片使用政策不允许应用直接嵌入它们的公共瓦片服务器
（https://operations.osmfoundation.org/policies/tiles/），一旦被识别出来
会直接返回 403「Access blocked」整页黄黑图。本项目早期就用它当默认底图，
结果「Leaflet」页签在应用里完全不可用。

ArcGIS 的 World Imagery / World Street Map 免密钥、WGS-84、国内可达，
正好顶替这个位置——「原始坐标」页签要的就是 WGS-84 底图。

注意 ArcGIS 的瓦片路径顺序是 {z}/{y}/{x}（行在前列在后），
和 OSM 的 {z}/{x}/{y} 相反，写反了会拿到错位置的瓦片。
"""

from __future__ import annotations

ARCGIS_ATTRIBUTION = (
    "Esri, Maxar, Earthstar Geographics, and the GIS User Community"
)

ARCGIS_TILES = [
    {
        "name": "卫星",
        "url": (
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ),
        "attribution": ARCGIS_ATTRIBUTION,
        "maxZoom": 19,
        "coord_system": "wgs84",
    },
    {
        "name": "街道",
        "url": (
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Street_Map/MapServer/tile/{z}/{y}/{x}"
        ),
        "attribution": ARCGIS_ATTRIBUTION,
        "maxZoom": 19,
        "coord_system": "wgs84",
    },
]


def tiles_with_max_zoom(max_zoom: int) -> list[dict]:
    """复制一份底图列表并统一设置最大缩放级别。"""
    out = []
    for tile in ARCGIS_TILES:
        item = dict(tile)
        item["maxZoom"] = max_zoom
        out.append(item)
    return out
