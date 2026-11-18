import io

import pytest
from PIL import Image

from photonmap import importer
from photonmap.importer import (
    MAX_IMPORT_BATCH,
    MAX_IMPORT_BYTES,
    import_photo,
    resolve_subfolder,
    safe_filename,
    unique_path,
)


def _jpeg_bytes(size=(8, 8)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def test_limits():
    assert MAX_IMPORT_BYTES == 50 * 1024 * 1024
    assert MAX_IMPORT_BATCH == 50


def test_safe_filename_strips_path():
    """浏览器给的 name 可能带 fakepath，也可能是恶意构造的绝对路径。"""
    assert safe_filename("C:\\fakepath\\a.jpg") == "a.jpg"
    assert safe_filename("../../etc/passwd.jpg") == "passwd.jpg"
    assert safe_filename("/abs/a.jpg") == "a.jpg"
    assert safe_filename("a.jpg") == "a.jpg"


@pytest.mark.parametrize(
    "bad",
    ["", "   ", ".", "..", "CON.jpg", "nul", "a\x00b.jpg", "a\nb.jpg", "...", "LPT1.heic"],
)
def test_safe_filename_rejects_bad_names(bad):
    with pytest.raises(ValueError):
        safe_filename(bad)


def test_unique_path_does_not_overwrite(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"1")
    assert unique_path(tmp_path, "a.jpg").name == "a (1).jpg"
    (tmp_path / "a (1).jpg").write_bytes(b"2")
    assert unique_path(tmp_path, "a.jpg").name == "a (2).jpg"


def test_unique_path_returns_name_when_free(tmp_path):
    assert unique_path(tmp_path, "a.jpg") == tmp_path / "a.jpg"


def test_resolve_subfolder_creates_missing_dirs(tmp_path):
    """用户手工建过又删掉的子相册：导入时要能重新建出来，不能 500。"""
    got = resolve_subfolder(tmp_path, "2026/杭州")
    assert got.is_dir()
    assert got == (tmp_path / "2026" / "杭州").resolve()


def test_resolve_subfolder_accepts_backslash(tmp_path):
    got = resolve_subfolder(tmp_path, "2026\\杭州")
    assert got == (tmp_path / "2026" / "杭州").resolve()


def test_resolve_subfolder_empty_returns_root(tmp_path):
    assert resolve_subfolder(tmp_path, "") == tmp_path.resolve()
    assert resolve_subfolder(tmp_path, "   ") == tmp_path.resolve()


@pytest.mark.parametrize(
    "sub", ["../outside", "a/../../outside", "/etc", "\\Windows", "C:\\Windows", "a/../../../x"]
)
def test_resolve_subfolder_rejects_escape(tmp_path, sub):
    with pytest.raises(ValueError):
        resolve_subfolder(tmp_path, sub)


def test_import_photo_writes_file(tmp_path):
    got = import_photo(_jpeg_bytes(), "a.jpg", tmp_path)
    assert got.is_file()
    assert got.read_bytes()[:2] == b"\xff\xd8"
    assert list(tmp_path.iterdir()) == [got]  # 没有 .part 残渣


def test_import_photo_rejects_non_image(tmp_path):
    """伪装成 jpg 的可执行文件：后缀过了，内容过不了。"""
    with pytest.raises(ValueError):
        import_photo(b"MZ\x90\x00 this is not an image", "evil.jpg", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_import_photo_rejects_bad_extension(tmp_path):
    with pytest.raises(ValueError):
        import_photo(_jpeg_bytes(), "a.exe", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_import_photo_rejects_oversize(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "MAX_IMPORT_BYTES", 16)
    with pytest.raises(ValueError):
        import_photo(b"0" * 100, "a.jpg", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_import_photo_keeps_existing_on_name_clash(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"ORIGINAL")
    got = import_photo(_jpeg_bytes(), "a.jpg", tmp_path)
    assert got.name == "a (1).jpg"
    assert (tmp_path / "a.jpg").read_bytes() == b"ORIGINAL"


def test_import_photo_creates_folder(tmp_path):
    target = tmp_path / "not" / "yet"
    got = import_photo(_jpeg_bytes(), "a.jpg", target)
    assert got.parent == target
    assert got.is_file()


def test_import_photo_sanitizes_name(tmp_path):
    got = import_photo(_jpeg_bytes(), "../../evil.jpg", tmp_path)
    assert got.name == "evil.jpg"
    assert got.parent == tmp_path
    assert not (tmp_path.parent / "evil.jpg").exists()
