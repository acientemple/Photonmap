"""地理编码：地名搜索与逆地理。

从 :mod:`photonmap.live` 的 LiveHandler 拆出来（2026-12-04）。
"""

from __future__ import annotations

import logging
from urllib.parse import parse_qs

from .common import ENGINES

log = logging.getLogger("photonmap.server")


class GeocodeApi:
    """地理编码：地名搜索与逆地理。"""


    # -- 各个响应 ---------------------------------------------------------

    def _geocode_payload(self, parsed) -> dict:
        """地址搜索。坐标一律 WGS-84，由前端按当前底图的基准换算。"""
        query = parse_qs(parsed.query).get("q", [""])[0].strip()
        if not query:
            return {"ok": False, "error": "缺少搜索词"}
        limit = parse_qs(parsed.query).get("limit", ["5"])[0]
        try:
            limit = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            limit = 5
        # 搜索跟着当前选中的地图引擎走：高德/百度用国内 POI，其余用 OSM
        engine = parse_qs(parsed.query).get("engine", [""])[0].strip().lower()
        if engine not in ENGINES:
            engine = None
        results = self.server.geocoder.search(query, limit, engine=engine)
        return {
            "ok": True,
            "query": query,
            "engine": engine or "",
            "results": results,
            "source": results[0]["source"] if results else "",
        }

    def _geocode_reverse_payload(self, parsed) -> dict:
        """坐标 → 地名，用于给导出的视野文件命名。坐标一律 WGS-84。"""
        query = parse_qs(parsed.query)
        try:
            lat = float(query.get("lat", [""])[0])
            lon = float(query.get("lon", [""])[0])
        except (TypeError, ValueError):
            return {"ok": False, "error": "坐标无效"}
        engine = query.get("engine", [""])[0].strip().lower()
        if engine not in ENGINES:
            engine = None
        result = self.server.geocoder.reverse(lat, lon, engine=engine)
        if result is None:
            return {"ok": False, "label": "", "error": "反查不到地名"}
        return {"ok": True, "label": result["label"], "detail": result.get("detail", ""),
                "source": result.get("source", "")}

