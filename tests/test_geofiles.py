import json
from pathlib import Path

from photonmap.geofiles import GeoFileRegistry


def _geo(tmp_path, name="a.geojson"):
    path = tmp_path / name
    path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return path


def test_add_persists_across_instances(tmp_path):
    path = _geo(tmp_path)
    registry = GeoFileRegistry(tmp_path / "work")
    assert registry.add([str(path)], "旅行") == 1
    assert registry.add([str(path)], "旅行") == 0
    again = GeoFileRegistry(tmp_path / "work")
    entries = again.list()
    assert len(entries) == 1
    assert entries[0]["path"] == str(path.resolve())
    assert entries[0]["folder"] == "旅行"
    assert entries[0]["rel"] == "a.geojson"
    assert entries[0]["source"] == "disk"


def test_remove_only_touches_registry_not_file(tmp_path):
    path = _geo(tmp_path)
    registry = GeoFileRegistry(tmp_path / "work")
    registry.add([str(path)])
    assert registry.remove(str(path)) is True
    assert path.exists()
    assert registry.list() == []
    assert GeoFileRegistry(tmp_path / "work").list() == []


def test_move_changes_folder_only(tmp_path):
    path = _geo(tmp_path)
    registry = GeoFileRegistry(tmp_path / "work")
    registry.add([str(path)], "甲")
    assert registry.move(str(path), "乙") is True
    entry = registry.list()[0]
    assert entry["folder"] == "乙"
    # 归类同时改相对路径的顶层段，侧栏的目录树才和归类对得上
    assert entry["rel"] == "乙/a.geojson"
    assert path.read_text(encoding="utf-8").startswith("{")


def test_add_folder_collects_geo_files(tmp_path):
    folder = tmp_path / "trip"
    folder.mkdir()
    _geo(folder, "a.geojson")
    _geo(folder, "b.kml")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    registry = GeoFileRegistry(tmp_path / "work")
    assert registry.add([str(folder)]) == 2
    assert all(item["folder"] == "trip" for item in registry.list())
    assert registry.folders() == ["trip"]


def test_add_folder_recurses_and_keeps_relative_path(tmp_path):
    folder = tmp_path / "trip"
    (folder / "2024").mkdir(parents=True)
    _geo(folder, "a.geojson")
    _geo(folder / "2024", "b.kml")
    registry = GeoFileRegistry(tmp_path / "work")
    assert registry.add([str(folder)]) == 2
    rels = sorted(item["rel"] for item in registry.list())
    assert rels == ["2024/b.kml", "a.geojson"]


def test_rejects_non_geo_and_relative_paths(tmp_path, monkeypatch):
    registry = GeoFileRegistry(tmp_path / "work")
    txt = tmp_path / "notes.txt"
    txt.write_text("x", encoding="utf-8")
    assert registry.add([str(txt)]) == 0
    assert registry.add(["relative.geojson"]) == 0


def test_content_path_only_allows_registered(tmp_path):
    registered = _geo(tmp_path, "a.geojson")
    other = _geo(tmp_path, "b.geojson")
    registry = GeoFileRegistry(tmp_path / "work")
    registry.add([str(registered)])
    assert registry.content_path(str(registered)) == registered.resolve()
    assert registry.content_path(str(other)) is None


def test_missing_file_kept_in_list_for_user_to_remove(tmp_path):
    path = _geo(tmp_path)
    config = tmp_path / "work" / "geofiles.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"entries": [{"path": str(path), "folder": "x"}]}), encoding="utf-8")
    path.unlink()
    registry = GeoFileRegistry(tmp_path / "work")
    assert registry.list()[0]["path"] == str(path)
    assert registry.content_path(str(path)) is None


# ---------------- 导入副本 ----------------


def test_store_saves_copy_and_keeps_relative_path(tmp_path):
    registry = GeoFileRegistry(tmp_path / "work")
    key = registry.store("旅行/2024/西湖.geojson", b'{"type":"FeatureCollection"}', "旅行")
    assert key is not None
    copy = Path(key)
    assert copy.exists()
    assert copy.read_bytes() == b'{"type":"FeatureCollection"}'
    entry = registry.list()[0]
    assert entry["rel"] == "旅行/2024/西湖.geojson"
    assert entry["folder"] == "旅行"
    assert entry["source"] == "import"


def test_stored_copy_survives_restart(tmp_path):
    registry = GeoFileRegistry(tmp_path / "work")
    key = registry.store("a.kml", b"<kml/>", "")
    again = GeoFileRegistry(tmp_path / "work")
    entries = again.list()
    assert len(entries) == 1
    assert entries[0]["path"] == key
    assert entries[0]["source"] == "import"
    assert Path(key).exists()


def test_remove_deletes_imported_copy_but_never_the_origin(tmp_path):
    origin = _geo(tmp_path, "origin.geojson")
    registry = GeoFileRegistry(tmp_path / "work")
    key = registry.store("origin.geojson", origin.read_bytes(), "")
    assert registry.remove(key) is True
    assert not Path(key).exists()
    assert origin.exists()
    assert registry.list() == []


def test_remove_keeps_disk_file(tmp_path):
    path = _geo(tmp_path)
    registry = GeoFileRegistry(tmp_path / "work")
    registry.add([str(path)])
    assert registry.remove(str(path)) is True
    assert path.exists()


def test_store_rejects_unsupported_suffix(tmp_path):
    registry = GeoFileRegistry(tmp_path / "work")
    assert registry.store("notes.txt", b"x", "") is None
    assert registry.list() == []


def test_same_content_shares_one_copy(tmp_path):
    registry = GeoFileRegistry(tmp_path / "work")
    a = registry.store("甲/a.kml", b"<kml/>", "甲")
    b = registry.store("乙/b.kml", b"<kml/>", "乙")
    assert a == b
    assert len(list((tmp_path / "work" / "geofiles").iterdir())) == 1


def test_move_of_imported_copy_rewrites_relative_path(tmp_path):
    registry = GeoFileRegistry(tmp_path / "work")
    key = registry.store("旅行/2024/西湖.kml", b"<kml/>", "旅行")
    assert registry.move(key, "归档") is True
    entry = registry.list()[0]
    assert entry["folder"] == "归档"
    assert entry["rel"] == "归档/2024/西湖.kml"
    assert Path(key).exists()
