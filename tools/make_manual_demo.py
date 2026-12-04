"""生成使用说明书截图用的演示照片目录（合成数据，不涉及真实照片）。

用法：
    python tools/make_manual_demo.py [--force] [--out DIR]

默认输出到用户目录下的两个文件夹（杭州、上海 / 北京）：
    %USERPROFILE%\\PhotonMapDemo\\
    %USERPROFILE%\\PhotonMapDemo-B\\

也可以用 ``--out`` 指定根目录（会在底下建 Demo-A / Demo-B 两个子目录）。

所有照片都是程序生成的纯色/渐变图，GPS 坐标使用公共地标附近的值，
仅用于说明界面效果。目录里会写 DEMO-README.txt 说明这一点。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import piexif
from PIL import Image, ImageDraw

# 默认落在用户目录下，不写死盘符 —— 硬编码的 D:\ 路径既不可移植，
# 又把生成机器的目录结构带进了公开仓库。
DEFAULT_ROOT = Path.home() / "PhotonMapDemo"
MARKER = ".photonmap-demo"

# 公共地标附近（WGS-84），不是任何人的真实位置
HANGZHOU = (30.2590, 120.1300)     # 西湖
HANGZHOU_NORTH = (30.2605, 120.1320)
HANGZHOU_EAST = (30.2500, 120.1500)
SHANGHAI = (31.2397, 121.4900)     # 外滩
SHANGHAI_SOUTH = (31.2340, 121.4750)
BEIJING = (39.9163, 116.3972)      # 故宫

TEXT = """PhotonMap 使用说明书演示数据

这里的照片全部由 tools/make_manual_demo.py 程序生成，
不是真实照片；坐标取自杭州西湖、上海外滩、北京故宫等公共地标附近，
用于演示界面效果。
"""


def _dms(value: float) -> tuple:
    a = abs(value)
    total = a * 3600
    d = int(total // 3600)
    m = int((total - d * 3600) // 60)
    s = total - d * 3600 - m * 60
    return ((d, 1), (m, 1), (int(round(s * 10000)), 10000))


def _exif(lat: float | None, lon: float | None, taken_at: datetime) -> bytes:
    stamp = taken_at.strftime("%Y:%m:%d %H:%M:%S")
    exif = {
        "0th": {piexif.ImageIFD.Make: b"PhotonMap Demo", piexif.ImageIFD.DateTime: stamp.encode()},
        "Exif": {piexif.ExifIFD.DateTimeOriginal: stamp.encode()},
        "GPS": {},
    }
    if lat is not None and lon is not None:
        exif["GPS"] = {
            piexif.GPSIFD.GPSLatitudeRef: b"N" if lat >= 0 else b"S",
            piexif.GPSIFD.GPSLatitude: _dms(lat),
            piexif.GPSIFD.GPSLongitudeRef: b"E" if lon >= 0 else b"W",
            piexif.GPSIFD.GPSLongitude: _dms(lon),
        }
    return piexif.dump(exif)


def make_photo(
    path: Path,
    label: str,
    taken_at: datetime,
    lat: float | None = None,
    lon: float | None = None,
    color: tuple[int, int, int] = (40, 110, 180),
) -> None:
    """生成一张带说明文字的演示照片；lat/lon 为 None 时表示没有 GPS。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = 480, 360
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    # 简单渐变，让胶卷里的缩略图之间有区别
    for y in range(height):
        ratio = y / height
        shade = tuple(int(c + (255 - c) * ratio * 0.45) for c in color)
        draw.line([(0, y), (width, y)], fill=shade)
    draw.rectangle([16, height - 96, width - 16, height - 16], fill=(0, 0, 0))
    draw.text((28, height - 82), label, fill=(255, 255, 255))
    draw.text((28, height - 56), taken_at.strftime("%Y-%m-%d %H:%M"), fill=(200, 200, 200))
    draw.text((28, height - 34), "GPS" if lat is not None else "NO GPS", fill=(240, 180, 60))
    img.save(path, "JPEG", quality=85, exif=_exif(lat, lon, taken_at))


def series(
    folder: Path,
    prefix: str,
    base: datetime,
    step_minutes: int,
    count: int,
    origin: tuple[float, float],
    spread: float,
    color: tuple[int, int, int],
) -> None:
    """在一个文件夹里按时间排一串已定位照片。"""
    for index in range(count):
        taken_at = base + timedelta(minutes=step_minutes * index)
        label = f"{prefix}-{index + 1:02d}"
        name = f"{prefix}_{index + 1:02d}.jpg"
        # 用很小的偏移模拟“几乎同一点”，同时在屏幕上保持可分辨
        lat = origin[0] + spread * ((index % 4) - 1.5) / 3
        lon = origin[1] + spread * ((index % 3) - 1) / 3
        make_photo(folder / name, label, taken_at, lat, lon, color)


def no_gps(folder: Path, prefix: str, times: list[datetime], color: tuple[int, int, int]) -> None:
    """按给定时间补几张没有 GPS 的照片（进入待确认队列）。"""
    for index, taken_at in enumerate(times, start=1):
        label = f"{prefix}-P{index:02d}"
        make_photo(folder / f"{label}.jpg", label, taken_at, color=color)


def build(force: bool, root_a: Path, root_b: Path) -> None:
    for root in (root_a, root_b):
        if root.exists():
            if not (root / MARKER).exists() and not force:
                raise SystemExit(f"{root} 已存在且不是本脚本生成的演示目录，加 --force 才会覆盖")
            shutil.rmtree(root)

    root_a.mkdir(parents=True)
    root_b.mkdir(parents=True)
    (root_a / MARKER).write_text("demo", encoding="utf-8")
    (root_b / MARKER).write_text("demo", encoding="utf-8")
    (root_a / "DEMO-README.txt").write_text(TEXT, encoding="utf-8")
    (root_b / "DEMO-README.txt").write_text(TEXT, encoding="utf-8")

    hz = root_a / "杭州"
    sh = root_a / "上海"
    bj = root_b / "北京"

    # H1：8 张几乎同点（zoom 15 散开成圈）+ 3 张待确认
    series(hz, "H1", datetime(2024, 5, 1, 9, 0), 5, 8, HANGZHOU, 0.00005, (40, 110, 180))
    no_gps(hz, "H1", [datetime(2024, 5, 1, 9, 7), datetime(2024, 5, 1, 9, 22),
                      datetime(2024, 5, 1, 9, 37)], (40, 110, 180))
    # H2：18 张挤在同一小片（放大仍聚合，角标 18）+ 4 张待确认
    series(hz, "H2", datetime(2024, 5, 1, 16, 0), 2, 18, HANGZHOU_NORTH, 0.00003, (60, 130, 90))
    no_gps(hz, "H2", [datetime(2024, 5, 1, 16, 5), datetime(2024, 5, 1, 16, 15),
                      datetime(2024, 5, 1, 16, 25), datetime(2024, 5, 1, 16, 33)], (60, 130, 90))
    # H3：第二天早上，与前一天间隔 >2h，独立时间簇
    series(hz, "H3", datetime(2024, 5, 2, 8, 0), 3, 2, HANGZHOU_EAST, 0.00004, (150, 110, 60))
    no_gps(hz, "H3", [datetime(2024, 5, 2, 8, 6)], (150, 110, 60))

    # S1/S2：上海两段，间隔 >2h
    series(sh, "S1", datetime(2024, 5, 3, 10, 0), 5, 8, SHANGHAI, 0.00005, (110, 80, 150))
    no_gps(sh, "S1", [datetime(2024, 5, 3, 10, 8), datetime(2024, 5, 3, 10, 18),
                      datetime(2024, 5, 3, 10, 28), datetime(2024, 5, 3, 10, 38)], (110, 80, 150))
    series(sh, "S2", datetime(2024, 5, 3, 19, 0), 6, 3, SHANGHAI_SOUTH, 0.00004, (150, 60, 90))
    no_gps(sh, "S2", [datetime(2024, 5, 3, 19, 20), datetime(2024, 5, 3, 19, 26)], (150, 60, 90))

    # B1：第二个照片根目录
    series(bj, "B1", datetime(2024, 5, 5, 9, 0), 5, 5, BEIJING, 0.00005, (90, 90, 160))
    no_gps(bj, "B1", [datetime(2024, 5, 5, 9, 8), datetime(2024, 5, 5, 9, 14),
                      datetime(2024, 5, 5, 9, 22)], (90, 90, 160))

    # 一张离所有照片都超过 24 小时的无 GPS 照片：没有候选位置
    make_photo(bj / "N1_01.jpg", "N1-01", datetime(2024, 1, 1, 8, 0), color=(120, 120, 120))

    total = sum(1 for _ in list(root_a.rglob("*.jpg")) + list(root_b.rglob("*.jpg")))
    print(f"演示数据已生成：{root_a}、{root_b}，共 {total} 张")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成说明书演示照片")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的非演示目录")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="输出根目录（底下建 Demo-A / Demo-B）。默认用用户目录",
    )
    args = parser.parse_args(argv)

    if args.out is None:
        root_a = DEFAULT_ROOT
        root_b = DEFAULT_ROOT.with_name(DEFAULT_ROOT.name + "-B")
    else:
        root_a = args.out / "Demo-A"
        root_b = args.out / "Demo-B"
    build(args.force, root_a, root_b)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
