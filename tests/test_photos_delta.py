# -*- coding: utf-8 -*-
"""增量拉取：只回「变了的」和「没了的」。

几千张照片的全量 JSON 有好几 MB，前端每两秒轮询一次，
内容没变也要来回传一遍。增量协议让服务端只回差异。

协议：
    POST /api/photos/delta
    请求体 {"known": {key: 摘要}, "system": "wgs84"}
    响应 {"changed": [...], "removed": [...], "digests": {key: 摘要}}

请求体里没有 known 时按全量返回（首次加载走这条）。
"""

from __future__ import annotations

import json
import urllib.request

from conftest import write_gps_photo
from test_helpers import _running, _post_json


def _delta(base: str, known=None, system="wgs84"):
    payload = {"system": system}
    if known is not None:
        payload["known"] = known
    with _post_json(base, "/api/photos/delta", payload) as res:
        return json.loads(res.read().decode("utf-8"))


def test_delta_without_known_returns_full(photo_dir, tmp_path):
    """没带 known 时给全量，并附上每行的摘要。"""
    write_gps_photo(photo_dir / "a.jpg", 30.1, 120.1)
    write_gps_photo(photo_dir / "b.jpg", 30.2, 120.2)

    with _running(photo_dir, tmp_path) as (server, base):
        data = _delta(base)
        # 夹具自带 3 张带 GPS 的照片，这里又加了 2 张
        assert len(data["photos"]) == 5
        # 夹具里那张没有 GPS 的进待确认
        assert len(data["pending"]) == 1
        assert data["digests"], "全量响应里应当带摘要"
        assert len(data["digests"]) == 6
        # 摘要就是 key → 摘要
        for row in data["photos"] + data["pending"]:
            assert row["key"] in data["digests"]


def test_delta_unchanged_returns_nothing(photo_dir, tmp_path):
    """内容没变时 changed 与 removed 都空。"""
    write_gps_photo(photo_dir / "a.jpg", 30.1, 120.1)

    with _running(photo_dir, tmp_path) as (server, base):
        first = _delta(base)
        known = first["digests"]

        second = _delta(base, known)
        assert second["changed"] == [], "没变就不该有 changed"
        assert second["removed"] == [], "没变就不该有 removed"
        # 摘要保持一致
        assert second["digests"] == known


def test_delta_reports_changed_row(photo_dir, tmp_path):
    """某一行的内容变了，只有它出现在 changed 里。"""
    write_gps_photo(photo_dir / "a.jpg", 30.1, 120.1)
    write_gps_photo(photo_dir / "b.jpg", 30.2, 120.2)

    with _running(photo_dir, tmp_path) as (server, base):
        known = _delta(base)["digests"]

        # 改 a 的坐标。服务端的库要 refresh 才会看到变化。
        write_gps_photo(photo_dir / "a.jpg", 31.5, 121.5)
        server.library.refresh()

        data = _delta(base, known)
        assert len(data["changed"]) == 1, "只该有一行变了"
        assert data["changed"][0]["name"] == "a.jpg"
        # 摘要确实变了
        assert data["digests"] != known


def test_delta_reports_removed_row(photo_dir, tmp_path):
    """照片被删了，它的 key 出现在 removed 里。"""
    path = write_gps_photo(photo_dir / "a.jpg", 30.1, 120.1)

    with _running(photo_dir, tmp_path) as (server, base):
        known = _delta(base)["digests"]
        # 夹具 3 张带 GPS + 1 张待确认 + 这里加的 1 张 = 5
        assert len(known) == 5

        path.unlink()
        server.library.refresh()

        data = _delta(base, known)
        assert data["removed"], "删掉的照片应当报 removed"
        assert len(data["removed"]) == 1
        assert data["changed"] == []


def test_delta_reports_new_row(photo_dir, tmp_path):
    """新加的照片出现在 changed 里。"""
    write_gps_photo(photo_dir / "a.jpg", 30.1, 120.1)

    with _running(photo_dir, tmp_path) as (server, base):
        known = _delta(base)["digests"]

        write_gps_photo(photo_dir / "b.jpg", 30.2, 120.2)
        server.library.refresh()

        data = _delta(base, known)
        assert len(data["changed"]) == 1
        assert data["changed"][0]["name"] == "b.jpg"
        assert data["removed"] == []


def test_delta_is_much_smaller_than_full(photo_dir, tmp_path):
    """数据没变时，增量响应该比全量小一个数量级。

    这是这个改动的全部意义：几千张照片每两秒传一次全量，白白浪费。
    """
    for i in range(60):
        write_gps_photo(photo_dir / f"p{i}.jpg", 30.0 + i * 0.01, 120.0 + i * 0.01)

    with _running(photo_dir, tmp_path) as (server, base):
        full = _delta(base)
        known = full["digests"]

        delta = _delta(base, known)
        full_size = len(json.dumps(full, ensure_ascii=False).encode("utf-8"))
        delta_size = len(json.dumps(delta, ensure_ascii=False).encode("utf-8"))
        # 增量的载荷是摘要字典 + 空列表；全量是六十条完整行
        assert delta_size < full_size / 4, (
            f"增量 {delta_size} 字节 vs 全量 {full_size} 字节，省得不够"
        )


def test_delta_requires_json_content_type(photo_dir, tmp_path):
    """跟别的写接口一样只收 application/json（挡掉简单请求的 CSRF）。"""
    with _running(photo_dir, tmp_path) as (server, base):
        req = urllib.request.Request(
            base + "/api/photos/delta",
            data=b"known=x",
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as err:
            assert err.code == 415
        else:
            raise AssertionError("非 JSON 的请求应当被拒")
