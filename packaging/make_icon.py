#!/usr/bin/env python3
"""
生成 PhotonMap 应用图标 packaging/app.ico

设计：蓝色圆角方形底 + 白色地图定位针，多尺寸（16~256）。
用法：.venv/Scripts/python.exe packaging/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "app.ico"
SIZES = [16, 24, 32, 48, 64, 128, 256]
SS = 8  # 超采样倍数，保证边缘平滑


def rounded_mask(size: int, radius: int) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def vertical_gradient(size: int, top, bottom) -> Image.Image:
    grad = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(size - 1, 1)
        grad.putpixel(
            (0, y),
            tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)),
        )
    return grad.resize((size, size), Image.NEAREST)


def draw_icon(size: int) -> Image.Image:
    """在 size 尺寸下绘制一张图（先按 SS 倍超采样）"""
    S = size * SS
    top, bottom = (59, 130, 246), (30, 64, 175)  # blue-500 -> blue-800
    img = vertical_gradient(S, top, bottom)
    img = img.convert("RGBA")

    # 圆角遮罩
    radius = int(S * 0.20)
    img.putalpha(rounded_mask(S, radius))

    d = ImageDraw.Draw(img)
    cx = S / 2

    # 定位针主体：头部圆 + 下方三角
    head_r = S * 0.225
    head_cy = S * 0.415
    d.ellipse(
        [cx - head_r, head_cy - head_r, cx + head_r, head_cy + head_r],
        fill=(255, 255, 255, 255),
    )
    tip_y = S * 0.86
    d.polygon(
        [
            (cx - head_r * 0.93, head_cy + head_r * 0.55),
            (cx + head_r * 0.93, head_cy + head_r * 0.55),
            (cx, tip_y),
        ],
        fill=(255, 255, 255, 255),
    )

    # 头部镂空圆（用渐变底色填充）
    hole_r = S * 0.095
    grad_color = tuple(
        int(top[i] + (bottom[i] - top[i]) * (head_cy / S)) for i in range(3)
    )
    d.ellipse(
        [cx - hole_r, head_cy - hole_r, cx + hole_r, head_cy + hole_r],
        fill=grad_color + (255,),
    )

    # 底部小阴影椭圆，增加立体感
    d.ellipse(
        [cx - S * 0.15, tip_y + S * 0.005, cx + S * 0.15, tip_y + S * 0.06],
        fill=(15, 23, 42, 90),
    )
    # 阴影画在针尖下面会盖住针尖，重新补画针尖
    d.polygon(
        [
            (cx - head_r * 0.93, head_cy + head_r * 0.55),
            (cx + head_r * 0.93, head_cy + head_r * 0.55),
            (cx, tip_y),
        ],
        fill=(255, 255, 255, 255),
    )

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    base = draw_icon(256)
    others = [draw_icon(s) for s in SIZES if s != 256]
    base.save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    # 同时导出一张 PNG 预览
    base.save(OUT.with_suffix(".png"))
    print(f"已生成: {OUT}  尺寸: {SIZES}")
    print(f"预览图: {OUT.with_suffix('.png')}")


if __name__ == "__main__":
    main()
