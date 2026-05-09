#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render compact SC2 map analysis images."""

from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont
    try:
        from PIL import ImageEnhance
    except Exception:
        ImageEnhance = None
except ImportError:  # pragma: no cover
    Image = None
    ImageDraw = None
    ImageFont = None

GRID_RENDER_SCALE = 3
VECTOR_MAX_SIDE = 768

Color = Tuple[int, int, int]
Grid = List[List[int]]


def _badge_font(size: int = 11):
    if ImageFont is None:
        return None
    for font_path in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _dim_image(img: Any, factor: float) -> None:
    if ImageEnhance is not None:
        try:
            enhancer = ImageEnhance.Brightness(img)
            enhanced = enhancer.enhance(factor)
            img.paste(enhanced)
            return
        except Exception:
            pass
    pix = img.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b, a = pix[x, y]
            pix[x, y] = (int(r * factor), int(g * factor), int(b * factor), a)


def _lerp(a: Color, b: Color, t: float) -> Color:
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _height_color(t: float) -> Color:
    stops = (
        (0.0, (20, 72, 180)),
        (0.25, (40, 170, 220)),
        (0.5, (230, 225, 88)),
        (0.75, (235, 128, 42)),
        (1.0, (190, 32, 42)),
    )
    for (left_t, left), (right_t, right) in zip(stops, stops[1:]):
        if t <= right_t:
            return _lerp(left, right, (t - left_t) / (right_t - left_t))
    return stops[-1][1]


def _cell_rect(x: int, y: int, h: int) -> Tuple[int, int, int, int]:
    s = GRID_RENDER_SCALE
    top = (h - 1 - y) * s
    return x * s, top, (x + 1) * s - 1, top + s - 1


def _badge(
    draw,
    text: str,
    x: int,
    y: int,
    fill: Color = (225, 228, 220),
    size: int = 11,
    pad: int = 4,
) -> None:
    font = _badge_font(size)
    box = draw.textbbox((x, y), text, font=font)
    draw.rectangle((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), fill=(20, 23, 26), outline=(68, 74, 80))
    draw.text((x, y), text, fill=fill, font=font)


def _attr_at(cell_attr: Optional[Grid], x: int, y: int) -> int:
    if cell_attr and y < len(cell_attr) and x < len(cell_attr[y]):
        return cell_attr[y][x]
    return 0


def _cell_state(flag: int, attr: int = 0) -> Tuple[bool, bool]:
    # Observed SC2 pathing data: flag 2 is buildable, flag 3 is walk-only.
    reachable = attr != 255 and (flag & 2) != 0
    buildable = attr == 0 and (flag & 1) == 0
    return reachable, buildable


def _grid_size(grid: Grid) -> Tuple[int, int]:
    h = len(grid)
    return (len(grid[0]) if h else 0), h


def _height_image(grid: Grid) -> Any:
    w, h = _grid_size(grid)
    values = [v for row in grid for v in row]
    lo, span = min(values), max(1, max(values) - min(values))
    img = Image.new("RGB", (w * GRID_RENDER_SCALE, h * GRID_RENDER_SCALE), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    for y, row in enumerate(grid):
        for x, value in enumerate(row):
            draw.rectangle(_cell_rect(x, y, h), fill=_height_color((value - lo) / span))
    return img


def draw_heightmap(grid: Grid, path: Path) -> None:
    if Image is None:
        return
    img = _height_image(grid)
    img.save(path)


def _walkable_mask(w: int, h: int, pathing_grid: Optional[Grid], cell_attr: Optional[Grid]) -> List[List[bool]]:
    mask = [[True] * w for _ in range(h)]
    if pathing_grid:
        pg_h = len(pathing_grid)
        for y in range(h):
            row = mask[y]
            if y < pg_h:
                pg_row = pathing_grid[y]
                for x in range(w):
                    flag = pg_row[x] if x < len(pg_row) else 0
                    row[x] = (flag & 2) != 0
            else:
                for x in range(w):
                    row[x] = False
    if cell_attr:
        ca_h = min(h, len(cell_attr))
        for y in range(ca_h):
            ca_row = cell_attr[y]
            row = mask[y]
            lim = min(w, len(ca_row))
            for x in range(lim):
                if ca_row[x] == 255:
                    row[x] = False
    return mask


def draw_cliff_map(grid: Grid, path: Path, pathing_grid: Optional[Grid] = None, cell_attr: Optional[Grid] = None) -> None:
    if Image is None:
        return
    w, h = _grid_size(grid)
    walkable = _walkable_mask(w, h, pathing_grid, cell_attr)
    palette = [(58, 78, 98), (86, 128, 94), (158, 132, 76), (215, 194, 142), (182, 154, 205)]
    img = Image.new("RGB", (w * GRID_RENDER_SCALE, h * GRID_RENDER_SCALE), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    for y, row in enumerate(grid):
        for x, value in enumerate(row):
            color = palette[(value // 64) % len(palette)] if walkable[y][x] else (0, 0, 0)
            draw.rectangle(_cell_rect(x, y, h), fill=color)

    # 绘制连接线：预计算以减少重复计算
    for y in range(h):
        walk_row = walkable[y]
        for x in range(w):
            if not walk_row[x]:
                continue
            level = grid[y][x] // 64
            x0, y0, x1, _ = _cell_rect(x, y, h)
            # 右邻居
            nx = x + 1
            if nx < w and walkable[y][nx] and grid[y][nx] // 64 != level:
                line = (x1, y0, x1, y0 + GRID_RENDER_SCALE - 1)
                draw.line(line, fill=(255, 235, 90), width=1)
            # 下邻居
            ny = y + 1
            if ny < h and walkable[ny][x] and grid[ny][x] // 64 != level:
                line = (x0, y0, x1, y0)
                draw.line(line, fill=(255, 235, 90), width=1)

    _badge(draw, "Cliffs: colored walkable plates, black blocked, yellow level connectors", 12, 12)
    img.save(path)


def _access_image(grid: Grid, cell_attr: Optional[Grid] = None, transparent_white: bool = False, gray_mask: bool = False) -> Any:
    w, h = _grid_size(grid)
    mode = "RGBA" if transparent_white else "RGB"
    bg = (255, 255, 255, 0) if transparent_white else (0, 0, 0)
    img = Image.new(mode, (w * GRID_RENDER_SCALE, h * GRID_RENDER_SCALE), bg)
    draw = ImageDraw.Draw(img)

    for y, row in enumerate(grid):
        for x, flag in enumerate(row):
            reachable, buildable = _cell_state(flag, _attr_at(cell_attr, x, y))
            rect = _cell_rect(x, y, h)
            midx = (rect[0] + rect[2]) // 2
            midy = (rect[1] + rect[3]) // 2
            if reachable:
                if not gray_mask and not transparent_white:
                    draw.rectangle(rect, fill=(255, 255, 255))
                if not buildable:
                    point = (48, 48, 48, 255) if gray_mask else ((20, 20, 20, 255) if transparent_white else (0, 0, 0))
                    draw.point((midx, midy), fill=point)
            elif buildable:
                draw.rectangle(rect, fill=(150, 78, 82, 255) if (transparent_white or gray_mask) else (210, 35, 45))
            else:
                draw.rectangle(rect, fill=(48, 48, 48, 255) if (transparent_white or gray_mask) else (0, 0, 0))
    return img


def draw_access_buildability_map(grid: Grid, path: Path, cell_attr: Optional[Grid] = None) -> None:
    if Image is None:
        return
    img = _access_image(grid, cell_attr)
    draw = ImageDraw.Draw(img)
    _badge(draw, "Access/build: black blocked, dotted walk-only, white buildable, red buildable-blocked", 12, 12)
    img.save(path)


def _resource_points(resources: Dict[str, Any]) -> List[Tuple[float, float]]:
    points: List[Tuple[float, float]] = []
    for key in ("minerals", "vespene_geysers", "start_locations"):
        points.extend((float(item["x"]), float(item["y"])) for item in resources.get(key, []) if "x" in item and "y" in item)
    points.extend((float(base["center"]["x"]), float(base["center"]["y"])) for base in resources.get("bases", []) if "center" in base)
    return points


def _make_canvas(size: Tuple[int, int], resources: Dict[str, Any], output_size: Optional[Tuple[int, int]] = None, transparent: bool = False):
    map_w, map_h = max(1, size[0]), max(1, size[1])
    if output_size:
        min_x, min_y, max_x, max_y = 0.0, 0.0, float(map_w), float(map_h)
        scale = min(output_size[0] / max_x, output_size[1] / max_y)
        img_size = output_size
    else:
        points = _resource_points(resources)
        if points:
            xs, ys = zip(*points)
            pad = max(8.0, max(max(xs) - min(xs), max(ys) - min(ys)) * 0.12)
            min_x, max_x = max(0.0, min(xs) - pad), min(float(map_w), max(xs) + pad)
            min_y, max_y = max(0.0, min(ys) - pad), min(float(map_h), max(ys) + pad)
        else:
            min_x, min_y, max_x, max_y = 0.0, 0.0, float(map_w), float(map_h)
        view_w, view_h = max(1.0, max_x - min_x), max(1.0, max_y - min_y)
        scale = max(2.0, min(VECTOR_MAX_SIDE / view_w, VECTOR_MAX_SIDE / view_h))
        img_size = (max(160, int(view_w * scale)), max(160, int(view_h * scale)))
    mode = "RGBA" if transparent else "RGB"
    bg = (0, 0, 0, 0) if transparent else (28, 32, 36)
    img = Image.new(mode, img_size, bg)
    draw = ImageDraw.Draw(img)
    if not transparent:
        draw.rectangle((0, 0, img.width - 1, img.height - 1), outline=(150, 150, 150))

    def xy(obj: Dict[str, Any]) -> Tuple[float, float]:
        return (float(obj["x"]) - min_x) * scale, (max_y - float(obj["y"])) * scale

    def center_xy(center: Dict[str, Any]) -> Tuple[float, float]:
        return (float(center["x"]) - min_x) * scale, (max_y - float(center["y"])) * scale

    return img, draw, xy, center_xy


def _draw_neutral(draw, item: Dict[str, Any], x: float, y: float, labels: bool = True, label: Optional[str] = None, label_size: int = 11, badge_pad: int = 4) -> None:
    category = item.get("category")
    if category == "vision":
        draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=(160, 120, 255), width=2)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(190, 155, 255))
        if labels:
            _badge(draw, label or "Vision", int(x + 9), int(y - 8), (205, 185, 255), size=label_size, pad=badge_pad)
    elif category == "collapsible":
        # New icon: a downward-pointing triangle representing a collapsible area
        draw.polygon((x, y - 8, x + 7, y + 6, x - 7, y + 6), outline=(230, 120, 40), fill=(255, 160, 60))
        # hinge/slot detail
        draw.line((x, y - 6, x, y + 4), fill=(200, 100, 30), width=2)
        draw.line((x - 4, y + 2, x + 4, y + 2), fill=(200, 100, 30), width=2)
        if labels:
            _badge(draw, label or "Collapsible", int(x + 9), int(y - 8), (255, 190, 130), size=label_size, pad=badge_pad)
    elif category == "destructible":
        draw.polygon((x, y - 8, x + 7, y - 2, x + 5, y + 7, x - 5, y + 7, x - 7, y - 2), outline=(210, 132, 84), fill=(120, 72, 54))
        draw.line((x - 2, y - 3, x + 2, y + 3), fill=(255, 198, 150), width=2)
        if labels:
            _badge(draw, label or "Destructible", int(x + 9), int(y - 8), (240, 210, 190), size=label_size, pad=badge_pad)
    else:
        draw.rectangle((x - 6, y - 6, x + 6, y + 6), fill=(150, 75, 58), outline=(255, 155, 110))
        if labels:
            _badge(draw, label or "Neutral", int(x + 9), int(y - 8), (255, 205, 170), size=label_size, pad=badge_pad)


def draw_info_map(
    path: Optional[Path],
    size: Tuple[int, int],
    resources: Dict[str, Any],
    output_size: Optional[Tuple[int, int]] = None,
    transparent: bool = False,
    labels: Optional[bool] = None,
    label_size: int = 11,
    badge_pad: int = 4,
) -> Any:
    if Image is None:
        return None
    img, draw, xy, center_xy = _make_canvas(size, resources, output_size, transparent)

    if not transparent:
        grid_step = max(48, min(img.size) // 6)
        for x in range(grid_step, img.width, grid_step):
            draw.line((x, 0, x, img.height), fill=(40, 45, 50))
        for y in range(grid_step, img.height, grid_step):
            draw.line((0, y, img.width, y), fill=(40, 45, 50))

    starts = resources.get("start_locations", [])
    labels = (not transparent) if labels is None else labels
    if len(starts) == 2:
        x1, y1 = xy(starts[0])
        x2, y2 = xy(starts[1])
        draw.line((x1, y1, x2, y2), fill=(92, 104, 112), width=2)
        if labels:
            dist = math.hypot(float(starts[0]["x"]) - float(starts[1]["x"]), float(starts[0]["y"]) - float(starts[1]["y"]))
            _badge(draw, f"Start distance {dist:.1f}", int((x1 + x2) / 2 + 8), int((y1 + y2) / 2), (210, 220, 230), size=label_size, pad=badge_pad)

    for item in resources.get("minerals", []):
        x, y = xy(item)
        r = 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(120, 205, 255) if transparent else (68, 144, 230))
    for item in resources.get("vespene_geysers", []):
        x, y = xy(item)
        r = 3
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(105, 255, 165) if transparent else (45, 205, 120))
    neutral_counts = {"vision": 0, "collapsible": 0, "destructible": 0, "other": 0}
    for item in resources.get("neutral_interactives", []):
        category = item.get("category") or "other"
        if category not in neutral_counts:
            category = "other"
        neutral_counts[category] += 1
        neutral_label = {
            "vision": f"V{neutral_counts['vision']}",
            "collapsible": f"C{neutral_counts['collapsible']}",
            "destructible": f"D{neutral_counts['destructible']}",
        }.get(category, f"N{neutral_counts['other']}")
        _draw_neutral(draw, item, *xy(item), labels=labels, label=neutral_label, label_size=label_size, badge_pad=badge_pad)

    start_colors = ((88, 154, 255), (255, 105, 96))
    for base in resources.get("bases", []):
        x, y = center_xy(base["center"])
        owner = None
        edge = (255, 133, 76)
        if len(starts) >= 2:
            bx, by = float(base["center"]["x"]), float(base["center"]["y"])
            dists = [math.hypot(bx - float(s["x"]), by - float(s["y"])) for s in starts[:2]]
            owner = 0 if dists[0] < dists[1] else 1
            edge = start_colors[owner]
        radius = 10 + min(5, base.get("minerals", 0) // 2)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=edge, width=3 if transparent else 3)
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(255, 235, 120) if transparent else (255, 190, 100))
        if labels:
            prefix = f"P{owner + 1} " if owner is not None else ""
            _badge(draw, f"{prefix}B{base['id']} {base.get('minerals', 0)}M/{base.get('geysers', 0)}G", int(x + radius + 4), int(y - 8), (255, 198, 148), size=label_size, pad=badge_pad)

    for item in starts:
        x, y = xy(item)
        r = 10
        draw.polygon((x, y - r, x + r, y, x, y + r, x - r, y), fill=(255, 245, 80), outline=(255, 255, 180))

    if labels:
        _badge(draw, "Info: starts, resources, bases, neutral interactives", 12, 12, size=label_size, pad=badge_pad)
    if path:
        img.save(path)
    return img


def draw_overview(height_grid: Grid, pathing_grid: Grid, cell_attr: Optional[Grid], size: Tuple[int, int], resources: Dict[str, Any], path: Path) -> None:
    if Image is None:
        return
    base = _height_image(height_grid).convert("RGBA")
    _dim_image(base, 0.68)
    access = _access_image(pathing_grid, cell_attr, transparent_white=True, gray_mask=True).resize(base.size, Image.Resampling.NEAREST)
    info = draw_info_map(None, size, resources, base.size, transparent=True, labels=True, label_size=8, badge_pad=2)
    info = info.convert("RGBA")
    base.alpha_composite(access)
    base.alpha_composite(info)
    base.convert("RGB").save(path)


def convert_minimap(data: bytes, path: Path) -> None:
    if Image is None:
        return
    # 直接交由 Pillow 处理二进制即可
    Image.open(BytesIO(data)).save(path)
