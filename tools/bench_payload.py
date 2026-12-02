"""量化 /api/photos 载荷的序列化开销（改造前 vs 改造后）。

改造前：每 2 秒一次轮询都把整表重新拼一遍再 json.dumps。
改造后：库没变就复用上一次序列化好的字节。
"""
from __future__ import annotations

import json
import os
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from photonmap.coords import convert  # noqa: E402


def make_rows(count: int) -> list[dict]:
    rows = []
    for i in range(count):
        lat = 20.0 + (i % 1000) * 0.001
        lon = 110.0 + (i % 777) * 0.001
        rows.append(
            {
                "key": f"key{i:06d}",
                "name": f"IMG_20261202_{i:06d}.HEIC",
                "lat": lat,
                "lon": lon,
                "folder": f"2026/12/相机/DSC{i % 37:02d}",
                "kind": "photo",
                "thumb": f"/files/thumbs/{i:06d}.jpg",
                "marker": f"/files/markers/{i:06d}.jpg",
                "size": 3_000_000,
                "status": "located",
            }
        )
    return rows


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    rows = make_rows(count)
    print(f"照片数：{count}")

    def build_old(system: str | None):
        payload = {
            "version": 7,
            "session": "abc",
            "system": system or "wgs84",
            "photos": rows,
            "pending": [],
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def build_old_shifted():
        """百度那种非库基准：每行都要换算+拷贝一遍。"""
        shifted = []
        for row in rows:
            moved = dict(row)
            lat, lon = convert(row["lat"], row["lon"], "bd09", source="wgs84")
            moved["lat"] = round(lat, 7)
            moved["lon"] = round(lon, 7)
            shifted.append(moved)
        payload = {
            "version": 7,
            "session": "abc",
            "system": "bd09",
            "photos": shifted,
            "pending": [],
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def cached_hit():
        return cached_bytes

    # 预热
    build_old("wgs84")
    build_old_shifted()
    cached_bytes = build_old("wgs84")

    def timed(label, fn, rounds=5):
        fn()
        started = time.perf_counter()
        for _ in range(rounds):
            fn()
        print(f"{label:40s} {(time.perf_counter() - started) / rounds * 1000:7.1f} ms")

    print("\n=== 一次轮询的耗时 ===")
    timed("旧：整表重新序列化（WGS-84）", lambda: build_old("wgs84"))
    timed("旧：整表换算+序列化（BD-09）", build_old_shifted)
    timed("新：命中缓存，直接取字节", cached_hit)

    print("\n=== 一次轮询的内存峰值（tracemalloc） ===")
    for label, fn in (
        ("旧：整表重新序列化（WGS-84）", lambda: build_old("wgs84")),
        ("旧：整表换算+序列化（BD-09）", build_old_shifted),
        ("新：命中缓存", cached_hit),
    ):
        tracemalloc.start()
        fn()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(f"{label:40s} {peak / 1024 / 1024:6.2f} MB")
