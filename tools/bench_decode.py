"""对比改造前后：解码缩略图 / 大图的耗时与峰值内存。

用法：.venv/Scripts/python.exe .workbuddy/bench_decode.py
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import io
import os
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageOps  # noqa: E402

from photonmap.imaging import open_oriented  # noqa: E402
from photonmap.live import encode_full_image  # noqa: E402
from photonmap.thumbnail import make_square_thumbnail, make_thumbnail  # noqa: E402


class _COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def peak_rss_mb() -> float:
    try:
        counters = _COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.windll.kernel32.GetCurrentProcess(),
            ctypes.byref(counters),
            counters.cb,
        )
        return counters.PeakWorkingSetSize / 1024 / 1024 if ok else 0.0
    except Exception:
        return 0.0


def make_jpeg(path: Path, width: int = 4000, height: int = 3000) -> Path:
    """造一张高熵大图（照片那样的噪点，压缩后不会缩成一小块）。"""
    rng = random.Random(20261202)
    img = Image.new("RGB", (width, height))
    pixels = img.load()
    for y in range(0, height, 4):
        for x in range(0, width, 4):
            color = (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for dy in range(4):
                for dx in range(4):
                    if x + dx < width and y + dy < height:
                        pixels[x + dx, y + dy] = color
    img.save(path, "JPEG", quality=92)
    return path


# ---------------- 旧实现（改造前的样子） ----------------
def old_make_thumbnail(source: Path, destination: Path, size: int = 320) -> None:
    with Image.open(source) as img:
        img = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        img.thumbnail((size, size), Image.LANCZOS)
        img.save(destination, "JPEG", quality=80, optimize=True)


def old_make_square_thumbnail(source: Path, destination: Path, size: int = 96) -> None:
    with Image.open(source) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        width, height = img.size
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        img = img.crop((left, top, left + side, top + side))
        img = img.resize((size, size), Image.LANCZOS)
        img.save(destination, "JPEG", quality=82, optimize=True)


def old_encode_full_image(path: Path, max_size: int = 2000) -> bytes:
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_size, max_size), Image.LANCZOS)
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=88, optimize=True)
        return buffer.getvalue()


def measure(fn, rounds: int = 5) -> float:
    fn()  # 预热
    started = time.perf_counter()
    for _ in range(rounds):
        fn()
    return (time.perf_counter() - started) / rounds * 1000


def peak_of(src: Path, snippet: str) -> float:
    """在独立子进程里跑一段代码，报它的峰值工作集。"""
    code = (
        "import sys; sys.path.insert(0, %r)\n" % str(ROOT)
        + "from pathlib import Path\n"
        + "import bench_decode as bd\n"
        + "src = Path(%r)\n" % src.as_posix()
        + snippet
        + "\nprint(bd.peak_rss_mb())\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).parent),
    )
    try:
        return float(out.stdout.strip().splitlines()[-1])
    except Exception:
        return 0.0


if __name__ == "__main__":
    work = Path(os.environ.get("TEMP", ".")) / "photonmap_bench"
    work.mkdir(parents=True, exist_ok=True)
    src = work / "big.jpg"
    if not src.exists():
        print("生成测试大图…")
        make_jpeg(src)
    out = work / "out"
    out.mkdir(exist_ok=True)
    print(f"原图：{src}（{src.stat().st_size / 1024:.0f} KB，4000x3000）")

    print("\n=== 耗时（每次取 5 轮平均） ===")
    old_t = measure(lambda: old_make_thumbnail(src, out / "old_t.jpg"))
    new_t = measure(lambda: make_thumbnail(src, out / "new_t.jpg"))
    print(f"缩略图 320px   旧 {old_t:7.1f} ms   新 {new_t:7.1f} ms   提速 {old_t / new_t:.2f}x")

    old_s = measure(lambda: old_make_square_thumbnail(src, out / "old_s.jpg"))
    new_s = measure(lambda: make_square_thumbnail(src, out / "new_s.jpg"))
    print(f"方形标记 96px  旧 {old_s:7.1f} ms   新 {new_s:7.1f} ms   提速 {old_s / new_s:.2f}x")

    old_f = measure(lambda: old_encode_full_image(src))
    new_f = measure(lambda: encode_full_image(src))
    print(f"大图 2000px    旧 {old_f:7.1f} ms   新 {new_f:7.1f} ms   提速 {old_f / new_f:.2f}x")

    print("\n=== 解码分辨率（决定峰值内存） ===")
    with Image.open(src) as img:
        print(
            f"原图              {img.size[0]}x{img.size[1]}"
            f"  = {img.size[0] * img.size[1] * 3 / 1024 / 1024:5.1f} MB RGB"
        )
    with open_oriented(src, max_size=320) as img:
        print(
            f"缩略图 draft 后   {img.size[0]}x{img.size[1]}"
            f"  = {img.size[0] * img.size[1] * 3 / 1024 / 1024:5.1f} MB RGB"
        )
    with open_oriented(src, max_size=96, square=True) as img:
        print(
            f"标记图 draft 后   {img.size[0]}x{img.size[1]}"
            f"  = {img.size[0] * img.size[1] * 3 / 1024 / 1024:5.1f} MB RGB"
        )
    with open_oriented(src, max_size=2000) as img:
        print(
            f"大图 draft 后     {img.size[0]}x{img.size[1]}"
            f"  = {img.size[0] * img.size[1] * 3 / 1024 / 1024:5.1f} MB RGB"
        )

    print(
        "\n注：峰值内存看的是解码出来的像素缓冲。"
        "旧路径还要额外算上 exif_transpose 的整图副本与 convert 的副本。"
    )
