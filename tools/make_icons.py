#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""生成 fancron 的应用图标（与页面品牌标、转子同一套图形语言）。

    python3 tools/make_icons.py

设计约束（与 package/app/ui/index.html 的品牌标、.rotor 转子同源）：
    - 底板：蓝色圆角方块，只做同一色相的竖向渐变（不要紫粉渐变那套）
    - 图形：三片 120° 分布的叶片，与页面里用的是同一条贝塞尔
    - **实心白**：桌面/手机端的图标会缩到 64px 甚至更小，半透明玻璃和发丝描边
      在那个尺寸下会糊成一片白雾 —— 所以图标是实心白，只保留一点点上下明暗
    - **放大**：扇叶外径占图块约 62%，四周留安全区，和飞牛自带图标一样的饱满度
    - **不画刻度环**：1px 的刻度环在 64px 下必然糊成虚线，24 小时的意象留给
      应用里的时段表盘，图标只负责一眼看出「这是个风扇」
    - 叶片的贝塞尔定义与 index.html 里的 SVG 完全相同
      （改一处必须改两处，这里是唯一能保证不漂移的地方）

产出：
    package/ICON.PNG            64x64 包图标（上架文档要求 64x64）
    package/ICON_256.PNG        256x256 应用中心图标
    package/app/ui/images/icon_64.png    64x64 桌面图标
    package/app/ui/images/icon_128.png  128x128
    package/app/ui/images/icon_256.png  256x256 桌面图标
"""

from __future__ import annotations

import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PKG = os.path.join(ROOT, "package")

# -- 配色 -------------------------------------------------------------------

TILE_TOP = (30, 134, 245)     # #1E86F5
TILE_BOTTOM = (10, 94, 212)    # #0A5ED4
GLASS_TOP = (255, 255, 255)
GLASS_BOTTOM = (223, 238, 255)
SHADOW = (4, 44, 104, 92)

# -- 图形定义（与 index.html 的 <svg viewBox="0 0 24 24"> 一致） --------------

VIEWBOX = 24.0
CENTER = (12.0, 12.0)
ROTATIONS = (0.0, 120.0, 240.0)

# 一片叶片 = 三段三次贝塞尔（24x24 坐标系）
# 外缘长而饱满、内缘短且回勾 —— 旋向看得出来，才像风扇而不是三叶草。
BLADE = (
    ((12, 12), (12.2, 6.8), (13.4, 3.4), (18.0, 2.6)),
    ((18.0, 2.6), (22.2, 1.8), (22.4, 6.8), (18.6, 9.4)),
    ((18.6, 9.4), (15.8, 10.6), (13.2, 11.2), (12, 12)),
)

TILE_RADIUS_RATIO = 0.225   # 飞牛自带图标是接近 iOS 的圆角
GLYPH_BOX_RATIO = 0.70      # 扇叶外径 ≈ 图块 62%，四周留足安全区
HUB_RADIUS_RATIO = 0.075    # 中心轴盖（24 坐标系里的半径，1.8）
SUPERSAMPLE = 4


def cubic(p0, p1, p2, p3, steps=48):
    """采样一段三次贝塞尔，返回点列（不含终点）。"""
    points = []
    for i in range(steps):
        t = i / steps
        mt = 1 - t
        a, b, c, d = mt ** 3, 3 * mt * mt * t, 3 * mt * t * t, t ** 3
        points.append((
            a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1],
        ))
    return points


def blade_outline(blade):
    """叶片外轮廓 = 各段三次贝塞尔首尾相接。"""
    points = []
    for segment in blade:
        points += cubic(*segment)
    return points


def rotate(point, degrees):
    """绕图形中心旋转（与 SVG 的 rotate(deg 12 12) 等价）。"""
    import math
    rad = math.radians(degrees)
    dx, dy = point[0] - CENTER[0], point[1] - CENTER[1]
    return (
        CENTER[0] + dx * math.cos(rad) - dy * math.sin(rad),
        CENTER[1] + dx * math.sin(rad) + dy * math.cos(rad),
    )


def vertical_gradient(size, top, bottom):
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    for y in range(size):
        t = y / max(1, size - 1)
        draw.line([(0, y), (size, y)],
                  fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    return image


def radial_gradient(size, center, radius, inner, outer, steps=200):
    """中心 inner → 半径处 outer 的径向渐变。"""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for i in range(steps, 0, -1):
        t = i / steps
        r = radius * t
        color = tuple(int(inner[k] + (outer[k] - inner[k]) * t) for k in range(4))
        draw.ellipse((center[0] - r, center[1] - r, center[0] + r, center[1] + r), fill=color)
    return image


def draw_icon(size):
    """蓝底 + 实心白三叶风扇。超采样后缩小，边缘抗锯齿。"""
    big = size * SUPERSAMPLE
    cx = cy = big / 2.0

    # 1) 底板
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    plate = Image.new("L", (big, big), 0)
    ImageDraw.Draw(plate).rounded_rectangle(
        (0, 0, big - 1, big - 1),
        radius=int(big * TILE_RADIUS_RATIO),
        fill=255,
    )
    tile.paste(vertical_gradient(big, TILE_TOP, TILE_BOTTOM), (0, 0), plate)

    # 底板左上一团柔光：液态玻璃的高光，很轻，只是让底板不呆
    sheen = Image.new("L", (big, big), 0)
    ImageDraw.Draw(sheen).ellipse(
        (-big * 0.30, -big * 0.64, big * 0.90, big * 0.42), fill=64)
    sheen = sheen.filter(ImageFilter.GaussianBlur(big * 0.12))
    sheen = ImageChops.multiply(sheen, plate)
    light = Image.new("RGBA", (big, big), (255, 255, 255, 255))
    light.putalpha(sheen)
    tile = Image.alpha_composite(tile, light)

    # 2) 扇叶剪影（实心，没有发丝描边）
    scale = big * GLYPH_BOX_RATIO / VIEWBOX
    offset = (big - VIEWBOX * scale) / 2

    def place(point):
        return (offset + point[0] * scale, offset + point[1] * scale)

    mask = Image.new("L", (big, big), 0)
    md = ImageDraw.Draw(mask)
    for degrees in ROTATIONS:
        outline = [rotate(p, degrees) for p in blade_outline(BLADE)]
        md.polygon([place(p) for p in outline], fill=255)
    # 中心轴盖：三片叶子在圆心交汇，没有它会留个针尖大的洞
    hub = (offset + CENTER[0] * scale, offset + CENTER[1] * scale)
    hub_r = HUB_RADIUS_RATIO * scale
    md.ellipse((hub[0] - hub_r, hub[1] - hub_r,
                hub[0] + hub_r, hub[1] + hub_r), fill=255)

    # 3) 阴影：把扇叶从底板上托起来，像飞牛自带图标那样有厚度
    shadow = Image.new("RGBA", (big, big), SHADOW[:3] + (0,))
    shadow.putalpha(mask.point(lambda value: value * SHADOW[3] // 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(big * 0.010))
    shadow = ImageChops.offset(shadow, 0, int(big * 0.012))
    tile = Image.alpha_composite(tile, shadow)

    # 4) 扇叶本体：实心白，只留一点上下明暗
    blades = vertical_gradient(big, GLASS_TOP, GLASS_BOTTOM)
    blades.putalpha(mask)
    tile = Image.alpha_composite(tile, blades)

    return image_resize(tile, size)


def image_resize(image, size):
    return image.resize((size, size), Image.LANCZOS)


def main():
    target_dir = os.path.join(PKG, "app", "ui", "images")
    os.makedirs(target_dir, exist_ok=True)
    for size in (256, 128, 64):
        icon = draw_icon(size)
        if size == 256:
            icon.save(os.path.join(PKG, "ICON_256.PNG"), "PNG", optimize=True)
        if size == 64:
            icon.save(os.path.join(PKG, "ICON.PNG"), "PNG", optimize=True)
        icon.save(os.path.join(target_dir, "icon_%d.png" % size), "PNG", optimize=True)
    print("icons written (实心白三叶 + 蓝底，与页面品牌标同源)")


if __name__ == "__main__":
    main()
