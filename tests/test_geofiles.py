import json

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
    assert again.list() == [{"path": str(path.resolve()), "folder": "旅行"}]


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
    assert registry.list()[0]["folder"] == "乙"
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
