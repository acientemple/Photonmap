"""连接复用 opener 的单测：注入假的连接工厂，不联网。"""

from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from photonmap.cloud import yike


class FakeRawResponse:
    """假的 http.client 响应。"""

    def __init__(self, status: int = 200, headers: dict | None = None, body: bytes = b""):
        self.status = status
        self.reason = "OK"
        self.headers = headers or {}
        self._body = body

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            body, self._body = self._body, b""
            return body
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def close(self) -> None:
        pass


class FakeConn:
    """假的 http.client.HTTPSConnection。"""

    def __init__(self, host, port, timeout=None, script=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.script = list(script or [])
        self.requests: list[tuple] = []
        self.closed = False

    def request(self, method, path, headers=None, body=None):
        self.requests.append((method, path, headers or {}))

    def getresponse(self):
        if self.script:
            return self.script.pop(0)
        return FakeRawResponse()

    def close(self):
        self.closed = True


def make_opener(script_per_conn, **kwargs):
    """返回一个 opener 和它创建的连接列表。"""
    created: list[FakeConn] = []

    def factory(host, port, timeout=None):
        conn = FakeConn(host, port, timeout=timeout, script=list(script_per_conn))
        created.append(conn)
        return conn

    return yike._KeepAliveOpener(conn_factory=factory, **kwargs), created


def test_keepalive_reuses_one_connection():
    opener, created = make_opener([
        FakeRawResponse(200, {}, b"a"),
        FakeRawResponse(200, {}, b"b"),
    ])
    req = urllib.request.Request("https://photo.baidu.com/youai/x", headers={"User-Agent": "UA"})

    opener.open(req).read()
    opener.open(req).read()

    assert len(created) == 1              # 第二次没新建连接
    assert created[0].requests[0][1] == "/youai/x"
    assert created[0].requests[0][2]["User-Agent"] == "UA"


def test_keepalive_does_not_follow_redirect_by_default():
    opener, created = make_opener([
        FakeRawResponse(302, {"Location": "https://cdn.example/x.jpg"}, b""),
    ])
    req = urllib.request.Request("https://photo.baidu.com/youai/download", method="HEAD")

    resp = opener.open(req)

    assert resp.headers.get("Location") == "https://cdn.example/x.jpg"
    assert len(created[0].requests) == 1   # 没有跟着跳


def test_keepalive_follows_redirect_when_asked():
    opener, created = make_opener([
        FakeRawResponse(302, {"Location": "https://cdn.example/x.jpg"}, b""),
        FakeRawResponse(200, {}, b"data"),
    ], follow_redirects=True)
    req = urllib.request.Request("https://photo.baidu.com/youai/download")

    resp = opener.open(req)

    assert resp.read() == b"data"
    # 跳到别的 host 就换一条连接
    assert len(created) == 2
    assert created[1].requests[0][1] == "/x.jpg"
    assert created[1].requests[0][2]["Host"] == "cdn.example"


def test_keepalive_raises_http_error_on_4xx():
    opener, _ = make_opener([FakeRawResponse(403, {}, b"no")])
    req = urllib.request.Request("https://photo.baidu.com/youai/x")

    with pytest.raises(urllib.error.HTTPError) as excinfo:
        opener.open(req)

    assert excinfo.value.code == 403


def test_keepalive_maps_connection_failure_to_urlerror():
    class Boom(FakeConn):
        def request(self, method, path, headers=None, body=None):
            raise OSError("连接被重置")

    opener = yike._KeepAliveOpener(
        conn_factory=lambda host, port, timeout=None: Boom(host, port, timeout=timeout)
    )
    req = urllib.request.Request("https://photo.baidu.com/youai/x")

    with pytest.raises(urllib.error.URLError):
        opener.open(req)


def test_normalize_headers_canonical_case():
    out = yike._normalize_headers({"User-agent": "UA", "referer": "R", "content-length": "3"})

    assert out == {"User-Agent": "UA", "Referer": "R"}
