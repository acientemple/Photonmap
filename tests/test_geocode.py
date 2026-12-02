import pytest

from photonmap import geocode


def test_baidu_mercator_converts_to_hangzhou():
    # 百度网页搜索「西湖」第一条（西湖风景区）返回的 x/y（BD-09 墨卡托，已除以 100）
    lat, lon = geocode.baidu_mc_to_wgs84(13372712.44, 3511297.99)
    assert lat == pytest.approx(30.25, abs=0.3)
    assert lon == pytest.approx(120.13, abs=0.5)


def test_engine_sources_amap_falls_back_to_baidu(monkeypatch):
    geocoder = geocode.Geocoder()
    order = []
    monkeypatch.setattr(geocoder, "_baidu_web", lambda q, n: order.append("baidu") or [])
    monkeypatch.setattr(geocoder, "_nominatim", lambda q, n: order.append("nominatim") or [])
    monkeypatch.setattr(geocoder, "_photon", lambda q, n: order.append("photon") or [])

    geocoder.search("西湖", engine="amap")
    assert order == ["baidu", "nominatim", "photon"]


def test_engine_sources_leaflet_uses_osm(monkeypatch):
    geocoder = geocode.Geocoder()
    order = []
    monkeypatch.setattr(geocoder, "_baidu_web", lambda q, n: order.append("baidu") or [])
    monkeypatch.setattr(geocoder, "_nominatim", lambda q, n: order.append("nominatim") or [])
    monkeypatch.setattr(geocoder, "_photon", lambda q, n: order.append("photon") or [])

    geocoder.search("西湖", engine="leaflet")
    assert order == ["nominatim", "photon"]


def test_amap_key_is_used_first_when_configured(monkeypatch):
    geocoder = geocode.Geocoder(amap_key="key")
    order = []
    monkeypatch.setattr(geocoder, "_amap", lambda q, n: order.append("amap") or [])
    monkeypatch.setattr(geocoder, "_baidu_web", lambda q, n: order.append("baidu") or [])
    monkeypatch.setattr(geocoder, "_nominatim", lambda q, n: order.append("nominatim") or [])
    monkeypatch.setattr(geocoder, "_photon", lambda q, n: order.append("photon") or [])

    geocoder.search("西湖", engine="amap")
    assert order == ["amap", "baidu", "nominatim", "photon"]


def test_place_label_prefers_district_then_city():
    assert geocode._place_label({"city": "杭州市", "city_district": "西湖区"}, "") == "西湖区"
    assert geocode._place_label({"city": "杭州市"}, "") == "杭州市"
    assert geocode._place_label({}, "西湖区, 杭州市, 浙江省") == "西湖区"
    assert geocode._place_label(None, "") == ""


def test_reverse_returns_short_label(monkeypatch):
    geocoder = geocode.Geocoder()
    monkeypatch.setattr(geocoder, "_reverse_nominatim", lambda lat, lon: {
        "label": "西湖区", "detail": "西湖区, 杭州市", "source": "nominatim"
    })
    result = geocoder.reverse(30.25, 120.13, engine="leaflet")
    assert result["label"] == "西湖区"
    assert result["source"] == "nominatim"


def test_reverse_falls_back_to_photon(monkeypatch):
    geocoder = geocode.Geocoder()
    monkeypatch.setattr(geocoder, "_reverse_nominatim", lambda lat, lon: None)
    monkeypatch.setattr(geocoder, "_reverse_photon", lambda lat, lon: {
        "label": "西湖", "detail": "杭州市", "source": "photon"
    })
    assert geocoder.reverse(30.25, 120.13)["source"] == "photon"


def test_reverse_invalid_coords():
    assert geocode.Geocoder().reverse(999, 0) is None
    assert geocode.Geocoder().reverse("x", 0) is None


def test_cache_is_per_engine(monkeypatch):
    geocoder = geocode.Geocoder()
    hits = []

    def fake_baidu(q, n):
        hits.append("baidu")
        return [{"label": "百度", "detail": "", "lat": 30.0, "lon": 120.0, "source": "baidu"}]

    monkeypatch.setattr(geocoder, "_baidu_web", fake_baidu)
    monkeypatch.setattr(geocoder, "_nominatim", lambda q, n: [])
    monkeypatch.setattr(geocoder, "_photon", lambda q, n: [])

    first = geocoder.search("西湖", engine="amap")
    second = geocoder.search("西湖", engine="leaflet")
    assert first and first[0]["source"] == "baidu"
    assert second == []
    assert hits == ["baidu"]
