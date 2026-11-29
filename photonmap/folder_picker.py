# -*- mode: python ; coding: utf-8 -*-
"""自绘的文件夹选择窗口。

为什么不用 tkinter 的 ``filedialog.askdirectory()``：

Windows 上那个对话框走的是 Vista 风格的 IFileDialog，左侧导航栏只有
「快速访问」（桌面/下载/文档…），**不列盘符**——想选 D 盘得先点开
「此电脑」再选「本地磁盘 (D:)」。用户反馈「只能选 C 盘」，多半就是卡在这。

所以这里自己画一个：左边直接把能用的盘符列出来（D 盘一眼就能看到、一点就到），
右边是当前目录的子文件夹，底下还能直接粘贴完整路径。系统对话框保留成一个
「其它方式」按钮，万一自绘窗口在某个环境起不来，还有退路。
"""

from __future__ import annotations

import os
import string
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

# 上次选过的位置，下次打开就停在那儿
_LAST_DIR_FILE = "last-dir.txt"


def _config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "photonmap"


def list_drives() -> list[str]:
    """列出本机在的盘符，形如 ``C:\\``。

    靠 ``os.path.isdir`` 判断，不存在的盘（光驱没插、映射盘断了）会被跳过。
    """
    drives: list[str] = []
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        try:
            if os.path.isdir(drive):
                drives.append(drive)
        except OSError:  # pragma: no cover - 权限/IO 异常时跳过这一项
            continue
    return drives


def list_subdirs(path: str | os.PathLike[str]) -> list[str]:
    """列出目录下的子文件夹名（不含文件），按名字排序。

    打不开的目录返回空列表，不抛异常——网络盘断了不该把选择器搞崩。
    """
    try:
        names = os.listdir(os.fspath(path))
    except OSError:
        return []
    result: list[str] = []
    for name in names:
        try:
            if os.path.isdir(os.path.join(os.fspath(path), name)):
                result.append(name)
        except OSError:  # pragma: no cover
            continue
    return sorted(result, key=str.lower)


def is_writable(path: str | os.PathLike[str]) -> bool:
    """这个目录能不能写。只读盘（系统分区、光驱）标出来，免得用户白忙。"""
    try:
        return os.access(os.fspath(path), os.W_OK)
    except OSError:  # pragma: no cover
        return False


def _save_last_dir(path: str) -> None:
    try:
        folder = _config_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / _LAST_DIR_FILE).write_text(path, encoding="utf-8")
    except OSError:  # pragma: no cover - 写不进去也别影响选目录
        pass


def load_last_dir() -> str:
    """上次选过的目录；没有或已经没了就返回空串。"""
    try:
        path = (_config_dir() / _LAST_DIR_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not path:
        return ""
    return path if os.path.isdir(path) else ""


def _initial_dir(initial: str = "") -> str:
    """对话框打开时停在哪儿：指定值 → 上次选过的 → 第一个能写的盘 → 用户主目录。"""
    for candidate in (initial, load_last_dir()):
        if candidate and os.path.isdir(candidate):
            return os.path.abspath(candidate)
    for drive in list_drives():
        if is_writable(drive):
            return drive
    return str(Path.home())


class _Picker:
    """选择窗口本体。"""

    def __init__(self, root: tk.Tk, initial: str) -> None:
        self.root = root
        self.result = ""

        root.title("选择照片目录")
        root.geometry("720x480")
        root.minsize(560, 380)
        # 记事本里粘路径常带引号，去掉
        root.bind("<Return>", lambda _event: self._goto())
        root.bind("<Escape>", lambda _event: self._cancel())

        self.path_var = tk.StringVar(value=initial)
        self.status_var = tk.StringVar(value=initial)
        self.hint_var = tk.StringVar(value="")

        top = ttk.Frame(root, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        ttk.Label(top, text="位置").pack(side="left")
        entry = ttk.Entry(top, textvariable=self.path_var)
        entry.pack(side="left", fill="x", expand=True, padx=6)
        entry.select_range(0, "end")
        ttk.Button(top, text="转到", command=self._goto).pack(side="left")

        body = ttk.Frame(root, padding=(10, 0, 10, 0))
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="磁盘").pack(anchor="w", pady=(0, 2))
        self.drives = tk.Listbox(left, width=16, exportselection=False)
        self.drives.pack(fill="y", expand=True)
        self._drive_paths: list[str] = []
        for drive in list_drives():
            self._drive_paths.append(drive)
            label = drive.rstrip("\\")
            if not is_writable(drive):
                label = f"{label} (只读)"
            self.drives.insert("end", label)
        self.drives.bind("<<ListboxSelect>>", self._on_drive)

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, text="文件夹").pack(anchor="w", pady=(0, 2))
        columns = ("name",)
        self.tree = ttk.Treeview(right, columns=columns, show="headings")
        self.tree.heading("name", text="名称")
        self.tree.column("name", width=520, anchor="w")
        scroll = ttk.Scrollbar(right, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_pick)

        bottom = ttk.Frame(root, padding=(10, 4, 10, 10))
        bottom.pack(fill="x")
        ttk.Label(bottom, text="文件夹").pack(side="left")
        self.chosen_var = tk.StringVar(value=initial)
        ttk.Entry(bottom, textvariable=self.chosen_var).pack(
            side="left", fill="x", expand=True, padx=6
        )
        ttk.Button(bottom, text="选择此文件夹", command=self._accept).pack(side="left")
        ttk.Button(bottom, text="取消", command=self._cancel).pack(side="left", padx=(6, 0))

        ttk.Label(
            root,
            textvariable=self.hint_var,
            foreground="#666",
            padding=(10, 0, 10, 8),
            wraplength=690,
        ).pack(fill="x")

        self._load(initial)

    # ---------------------------------------------------------------- 行为

    def _load(self, path: str) -> None:
        """把某个目录显示到右边的列表里。"""
        path = os.path.abspath(path)
        self.path_var.set(path)
        self.chosen_var.set(path)
        self.status_var.set(path)
        self.tree.delete(*self.tree.get_children())
        try:
            names = list_subdirs(path)
        except OSError:  # pragma: no cover
            names = []
        for name in names:
            self.tree.insert("", "end", values=(name,))

    def _goto(self) -> None:
        raw = self.path_var.get().strip().strip('"')
        if not raw:
            return
        if not os.path.isdir(raw):
            self.hint_var.set(f"不是有效的文件夹：{raw}")
            return
        self.hint_var.set("")
        self._load(raw)

    def _on_drive(self, _event=None) -> None:
        selection = self.drives.curselection()
        if not selection:
            return
        index = selection[0]
        if index >= len(self._drive_paths):
            return
        self._load(self._drive_paths[index])

    def _on_pick(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        name = self.tree.item(selection[0], "values")[0]
        current = self.path_var.get()
        self.chosen_var.set(os.path.join(current, name))

    def _on_double_click(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        name = self.tree.item(selection[0], "values")[0]
        self._load(os.path.join(self.path_var.get(), name))

    def _accept(self) -> None:
        raw = self.chosen_var.get().strip().strip('"')
        if not raw or not os.path.isdir(raw):
            self.hint_var.set("请选一个存在的文件夹")
            return
        self.result = os.path.abspath(raw)
        _save_last_dir(self.result)
        self.root.destroy()

    def _cancel(self) -> None:
        self.result = ""
        self.root.destroy()


def pick_directory(initial: str = "", title: str = "选择照片目录") -> str:
    """弹自绘的文件夹选择窗口；取消返回空串。"""
    root = tk.Tk()
    root.withdraw()
    try:
        picker = _Picker(root, _initial_dir(initial))
        root.title(title)
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        # transient() 不带参数 = 对所有窗口 transient（别传屏幕名，
        # 那会被当成窗口路径，抛 "bad window path name"）
        root.transient()
        root.mainloop()
        return picker.result
    finally:
        try:
            root.destroy()
        except tk.TclError:  # pragma: no cover - 已经 destroy 过了
            pass


def pick_directory_system(initial: str = "") -> str:
    """系统自带的选择框（备用退路）。"""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        start = _initial_dir(initial) if initial else load_last_dir()
        return filedialog.askdirectory(
            title="选择照片目录",
            initialdir=start or None,
            parent=root,
        )
    finally:
        root.destroy()
