"""交互式菜单的测试。

菜单只负责收集参数、拼出 argv，真正干活的还是 cli 的各子命令，
所以这里把 ``photonmap.interactive._run`` 换掉，断言拼出来的参数对不对，
不用联网、也不碰真实文件。
"""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from photonmap import interactive
from photonmap.cloud.yike import YikeAlbum


class FakeInput:
    """按顺序回答 input() 的问题；问完了就抛 EOFError。"""

    def __init__(self, *lines: str) -> None:
        self.lines = list(lines)
        self.prompts: list[str] = []

    def __call__(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


@pytest.fixture
def recorded(monkeypatch):
    """接管 _run：记录 argv，不真的执行子命令。"""
    calls: list[list[str]] = []

    def fake_run(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr(interactive, "_run", fake_run)
    return calls


@pytest.fixture(autouse=True)
def no_cookie(monkeypatch, tmp_path):
    """别去读用户机器上的真实 Cookie。"""
    monkeypatch.delenv("YIKE_COOKIE_FILE", raising=False)
    monkeypatch.delenv("YIKE_COOKIE", raising=False)
    monkeypatch.setattr(interactive, "DEFAULT_COOKIE_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(interactive, "_open_gui", lambda directory: False)


# ---------------------------------------------------------------- 菜单骨架


def test_exit_returns_zero(recorded):
    fake = FakeInput("0")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(builtins, "input", fake)
    try:
        assert interactive.run_interactive() == 0
    finally:
        monkeypatch.undo()
    assert recorded == []


def test_eof_ends_menu(recorded):
    """输入流断了（管道、重定向）也要能正常退出，不能抛栈。"""
    fake = FakeInput()  # 立刻 EOF
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(builtins, "input", fake)
    try:
        assert interactive.run_interactive() == 0
    finally:
        monkeypatch.undo()


def test_unknown_choice_keeps_menu(recorded):
    fake = FakeInput("9", "0")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(builtins, "input", fake)
    try:
        assert interactive.run_interactive() == 0
    finally:
        monkeypatch.undo()
    assert recorded == []


def test_menu_item_failure_does_not_kill_menu(recorded, monkeypatch):
    """一个菜单项炸了，菜单还得能用。"""

    def boom(argv):
        raise RuntimeError("炸了")

    calls = {"n": 0}

    def flaky(argv):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("炸了")
        recorded.append(argv)
        return 0

    monkeypatch.setattr(interactive, "_run", flaky)
    # 第一次选 2 跑炸了（目录照问），回到菜单再选一次 2，这次成功
    fake = FakeInput("2", "C:/photos", "2", "D:/photos2", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [["scan", "D:/photos2"]]


# ---------------------------------------------------------------- 各菜单项


def test_scan_item(recorded, monkeypatch):
    fake = FakeInput("2", "C:/photos", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [["scan", "C:/photos"]]


def test_export_item(recorded, monkeypatch):
    fake = FakeInput("3", "C:/photos", "C:/out", "kml geojson", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [
        ["export", "C:/photos", "-o", "C:/out", "-f", "kml", "-f", "geojson"]
    ]


def test_export_strips_quotes(recorded, monkeypatch):
    """从资源管理器复制路径会带引号，得去掉。"""
    fake = FakeInput("3", '"C:\\My Photos"', '"C:\\out"', "", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded[0][1] == "C:\\My Photos"
    assert recorded[0][3] == "C:\\out"


def test_locate_apply_candidates(recorded, monkeypatch):
    fake = FakeInput("5", "C:/photos", "1", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [["locate", "C:/photos", "--apply-candidates"]]


def test_locate_set_with_files(recorded, monkeypatch):
    fake = FakeInput("5", "C:/photos", "2", "30.1,120.2", "a.jpg,b.jpg", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [
        [
            "locate",
            "C:/photos",
            "--set",
            "30.1,120.2",
            "--files",
            "a.jpg,b.jpg",
        ]
    ]


def test_locate_set_all(recorded, monkeypatch):
    fake = FakeInput("5", "C:/photos", "2", "30.1,120.2", "", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [
        ["locate", "C:/photos", "--set", "30.1,120.2", "--all"]
    ]


def test_locate_clear(recorded, monkeypatch):
    fake = FakeInput("5", "C:/photos", "3", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == [["locate", "C:/photos", "--clear", "--all"]]


# ---------------------------------------------------------------- 一刻相册


class FakeClient:
    def __init__(self, cookie: str, bdstoken: str = "") -> None:
        self.cookie = cookie

    def list_albums(self, limit: int = 0):
        return [
            YikeAlbum(album_id="111", tid=1, title="网盘导入", file_count=36908),
            YikeAlbum(album_id="222", tid=2, title="地点相册", file_count=12),
        ]


@pytest.fixture
def fake_client(monkeypatch):
    """记录 YikeClient 拿到的 Cookie 内容。"""
    seen: list[str] = []

    class Recording(FakeClient):
        def __init__(self, cookie: str, bdstoken: str = "") -> None:
            seen.append(cookie)
            super().__init__(cookie, bdstoken)

    monkeypatch.setattr("photonmap.cloud.yike.YikeClient", Recording)
    return seen


def test_yike_client_gets_cookie_content(fake_client, recorded, monkeypatch, tmp_path):
    """回归：Cookie 在文件里时，客户端必须拿到**内容**，不能是空串。"""
    cookie_file = tmp_path / "cookie.txt"
    cookie_file.write_text("BDUSS=abc; STOKEN=def", encoding="utf-8")
    monkeypatch.setattr(interactive, "DEFAULT_COOKIE_FILE", cookie_file)

    fake = FakeInput("1", "1", "C:/out", "", "", "n", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert fake_client == ["BDUSS=abc; STOKEN=def"]


def test_yike_env_cookie_goes_to_temp_file(fake_client, recorded, monkeypatch, tmp_path):
    """只有字符串（环境变量 YIKE_COOKIE）时，明文不许进 argv。"""
    monkeypatch.setenv("YIKE_COOKIE", "BDUSS=secret")
    fake = FakeInput("1", "1", "C:/out", "", "", "n", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0

    argv = recorded[-1]
    assert "BDUSS=secret" not in " ".join(argv)
    assert "--cookie-file" in argv
    temp_path = Path(argv[argv.index("--cookie-file") + 1])
    assert not temp_path.exists()  # 用完就删了


def test_yike_item_builds_argv(recorded, monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookie.txt"
    cookie_file.write_text("BDUSS=x", encoding="utf-8")
    monkeypatch.setattr(interactive, "DEFAULT_COOKIE_FILE", cookie_file)
    monkeypatch.setattr("photonmap.cloud.yike.YikeClient", FakeClient)

    fake = FakeInput("1", "1", "C:/out", "30", "", "n", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0

    argv = recorded[0]
    assert argv[0] == "yike"
    assert argv[1:3] == ["--album", "111"]
    assert "-o" in argv and argv[argv.index("-o") + 1] == "C:/out"
    assert argv[argv.index("--limit") + 1] == "30"
    assert argv[argv.index("--cookie-file") + 1] == str(cookie_file)
    assert "--force" not in argv


def test_yike_item_force(recorded, monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookie.txt"
    cookie_file.write_text("BDUSS=x", encoding="utf-8")
    monkeypatch.setattr(interactive, "DEFAULT_COOKIE_FILE", cookie_file)
    monkeypatch.setattr("photonmap.cloud.yike.YikeClient", FakeClient)

    fake = FakeInput("1", "2", "C:/out", "", "y", "n", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded[0][:3] == ["yike", "--album", "222"]
    assert "--force" in recorded[0]


def test_yike_item_without_cookie_returns(recorded, monkeypatch):
    """没 Cookie 时直接退出这个功能，不能炸。"""
    fake = FakeInput("1", "", "0")
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == []


def test_yike_cookie_never_lands_in_argv(recorded, monkeypatch, tmp_path):
    """明文 Cookie 不许出现在 argv 里（进程列表能看见）。"""
    monkeypatch.setattr("photonmap.cloud.yike.YikeClient", FakeClient)
    fake = FakeInput("1", "1", "C:/out", "", "", "n", "0")
    # 第一问是「Cookie 文件路径」，这里回车跳过 → 没有 cookie
    monkeypatch.setattr(builtins, "input", fake)
    assert interactive.run_interactive() == 0
    assert recorded == []
