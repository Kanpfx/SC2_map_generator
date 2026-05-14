#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate SC2 cliff data from a half-size authoring grid.

Default inputs:
    map folder: maps/example/test32
    settings:   maps/example/test32_half.json

The settings grid is half the CLIF tile resolution. A 32x32 map uses a 16x16
authoring grid. Each authoring cell expands to a 2x2 block in t3SyncCliffLevel
anchored at (2*x-1, 2*y-1), matching the editor's observed cliff placement.
cliffCellList is generated from the effective coarse footprint after that
tile expansion, not directly from the JSON template.
"""

from __future__ import annotations

import json
import re
import struct
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Set, Tuple

from terrain.terrain_binary import (
    CLIF_UNIT,
    SYNC_HEIGHT_UNIT,
    height_for_level,
    height_to_quant,
    read_grid_header,
    read_terrain_quant,
    remove_stale_render_cache,
)


Cell = Tuple[int, int]


def apply_half_grid_in_place(map_dir: Path, cliff_json_path: Path, verbose: bool = False) -> Dict[str, object]:
    """Write all terrain files from the half-grid cliff template into the unpacked map directory."""
    map_dir = Path(map_dir)
    cliff_json_path = Path(cliff_json_path)
    if not map_dir.is_dir():
        raise FileNotFoundError(f"map_dir is not a directory: {map_dir}")
    if not cliff_json_path.is_file():
        raise FileNotFoundError(f"settings file not found: {cliff_json_path}")

    _progress(verbose, f"load half-grid json: {cliff_json_path}")
    half_grid = _load_half_levels(cliff_json_path)
    _progress(verbose, "expand half grid to CLIF tile grid")
    # The editor saves cliff cells with a shifted 2x2 anchor, so the tile grid is not a naive 2x2 expansion.
    cliff_levels = _expand_half_to_tile_levels(half_grid)
    _progress(verbose, "write t3SyncCliffLevel")
    raised_cells, lowered_cells = _write_sync_cliff_levels(map_dir / "t3SyncCliffLevel", cliff_levels)
    _progress(verbose, "write t3HeightMap")
    hmap_summary = _write_height_map_from_tile_levels(map_dir / "t3HeightMap", map_dir / "t3Terrain.xml", cliff_levels)
    _progress(verbose, "write t3SyncHeightMap")
    smap_summary = _write_sync_height_map(map_dir / "t3SyncHeightMap", hmap_summary)
    _progress(verbose, "write t3CellFlags")
    flags_summary = _write_cell_flags(map_dir / "t3CellFlags", cliff_levels)
    _progress(verbose, "write t3Terrain.xml")
    terrain_summary = _ensure_terrain_xml(map_dir / "t3Terrain.xml", half_grid, boundary_grow_radius=1)
    _progress(verbose, "remove stale render cache")
    cache_summary = remove_stale_render_cache(map_dir)

    stats: Dict[str, object] = {
        "map_dir": str(map_dir),
        "settings": str(cliff_json_path),
        "half_size": [len(half_grid[0]), len(half_grid)],
        "tile_size": [len(cliff_levels[0]), len(cliff_levels)],
        "half_level_counts": dict(sorted(Counter(v for row in half_grid for v in row).items())),
        "tile_level_counts": dict(sorted(Counter(v for row in cliff_levels for v in row).items())),
        "changed_cells": len(raised_cells | lowered_cells),
        "raised_cells": len(raised_cells),
        "lowered_cells": len(lowered_cells),
        "changed_bounds": _bounds(raised_cells | lowered_cells),
    }
    stats.update(hmap_summary["summary"])
    stats.update(smap_summary)
    stats.update(flags_summary)
    stats.update(terrain_summary)
    stats.update(cache_summary)
    return stats


def _progress(enabled: bool, message: str) -> None:
    if enabled:
        print(f"[cliffmodify] {message}", flush=True)


def _load_half_levels(settings_path: Path) -> List[List[int]]:
    obj = json.loads(settings_path.read_text(encoding="utf-8"))
    levels = obj["cliff_levels"]
    height = int(obj.get("height", obj.get("size", len(levels))))
    width = int(obj.get("width", obj.get("size", len(levels[0]) if levels else 0)))
    if not isinstance(levels, list) or len(levels) != height:
        raise ValueError(f"cliff_levels must contain {height} rows")
    out: List[List[int]] = []
    for y, row in enumerate(levels):
        if not isinstance(row, list) or len(row) != width:
            raise ValueError(f"row {y} must contain {width} columns")
        out.append([int(v) for v in row])
    return out


def _expand_half_to_tile_levels(half: Sequence[Sequence[int]]) -> List[List[int]]:
    tile_h = len(half) * 2
    tile_w = len(half[0]) * 2 if half else 0
    base = min(v for row in half for v in row)
    levels = [[int(base) for _ in range(tile_w)] for _ in range(tile_h)]
    for hy, row in enumerate(half):
        for hx, level in enumerate(row):
            tile_x = hx * 2 - 1
            tile_y = hy * 2 - 1
            for dy in (0, 1):
                for dx in (0, 1):
                    x = tile_x + dx
                    y = tile_y + dy
                    if 0 <= x < tile_w and 0 <= y < tile_h:
                        levels[y][x] = int(level)
    return levels


def _write_sync_cliff_levels(cliff_path: Path, levels: Sequence[Sequence[int]]) -> Tuple[Set[Cell], Set[Cell]]:
    data, width, height, offset = read_grid_header(cliff_path, b"CLIF")
    if len(levels) != height or any(len(row) != width for row in levels):
        raise ValueError(f"expanded grid must be {width}x{height}")

    changed_up: Set[Cell] = set()
    changed_down: Set[Cell] = set()
    for y, row in enumerate(levels):
        for x, level in enumerate(row):
            pos = offset + (y * width + x) * 2
            old = struct.unpack_from("<H", data, pos)[0]
            old_level = old // CLIF_UNIT
            new_level = max(0, min(255, int(level)))
            new = new_level * CLIF_UNIT + (old % CLIF_UNIT)
            if new == old:
                continue
            struct.pack_into("<H", data, pos, new)
            if new_level > old_level:
                changed_up.add((x, y))
            else:
                changed_down.add((x, y))
    cliff_path.write_bytes(data)
    return changed_up, changed_down


def _tile_levels_to_coarse_footprint(tile_levels: Sequence[Sequence[int]]) -> List[List[int]]:
    """Collapse shifted 32x32 CLIF tiles back to the 16x16 cliff-cell space.

    With the editor-like tile anchor (2*x-1, 2*y-1), one authoring cell can
    overlap adjacent coarse cells. cc entries must follow this effective
    footprint, not the original JSON template.
    """
    tile_h = len(tile_levels)
    tile_w = len(tile_levels[0]) if tile_h else 0
    coarse_h = tile_h // 2
    coarse_w = tile_w // 2
    out: List[List[int]] = []
    for cy in range(coarse_h):
        row: List[int] = []
        for cx in range(coarse_w):
            vals = [
                int(tile_levels[ty][tx])
                for ty in range(cy * 2, min(tile_h, cy * 2 + 2))
                for tx in range(cx * 2, min(tile_w, cx * 2 + 2))
            ]
            row.append(max(vals) if vals else 0)
        out.append(row)
    return out


def _merge_half_footprints(
    primary: Sequence[Sequence[int]],
    secondary: Sequence[Sequence[int]],
) -> List[List[int]]:
    """OR two half-resolution cliff footprints for cc/cvar generation.

    primary is the original JSON authoring grid. secondary is the effective
    half-grid produced by the shifted CLIF tile write. A cc cell should exist if
    either footprint says it belongs to a cliff area; when both write different
    levels, keep the higher level so boundary generation sees the stronger
    transition.
    """
    height = max(len(primary), len(secondary))
    width = max(
        len(primary[0]) if primary else 0,
        len(secondary[0]) if secondary else 0,
    )
    if height == 0 or width == 0:
        return []

    values = [
        int(v)
        for grid in (primary, secondary)
        for row in grid
        for v in row
    ]
    base = min(values) if values else 0

    def value_at(grid: Sequence[Sequence[int]], x: int, y: int) -> int:
        if 0 <= y < len(grid) and 0 <= x < len(grid[y]):
            return int(grid[y][x])
        return base

    return [
        [max(value_at(primary, x, y), value_at(secondary, x, y)) for x in range(width)]
        for y in range(height)
    ]


def _shift_half_footprint(
    half: Sequence[Sequence[int]],
    dx: int,
    dy: int,
) -> List[List[int]]:
    """Shift a half-resolution JSON footprint, clipping outside the map."""
    height = len(half)
    width = len(half[0]) if height else 0
    if height == 0 or width == 0:
        return []
    base = min(int(v) for row in half for v in row)
    out = [[base for _ in range(width)] for _ in range(height)]
    for y, row in enumerate(half):
        for x, value in enumerate(row):
            tx = x + dx
            ty = y + dy
            if 0 <= tx < width and 0 <= ty < height:
                out[ty][tx] = max(out[ty][tx], int(value))
    return out


def _grow_half_footprint(half: Sequence[Sequence[int]], radius: int = 1) -> List[List[int]]:
    """Grow non-base JSON cliff cells outward on the half-resolution grid."""
    height = len(half)
    width = len(half[0]) if height else 0
    if height == 0 or width == 0:
        return []
    base = min(int(v) for row in half for v in row)
    out = [[int(half[y][x]) for x in range(width)] for y in range(height)]
    for y, row in enumerate(half):
        for x, value in enumerate(row):
            level = int(value)
            if level <= base:
                continue
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    tx = x + dx
                    ty = y + dy
                    if 0 <= tx < width and 0 <= ty < height:
                        out[ty][tx] = max(out[ty][tx], level)
    return out


def _write_height_map_from_tile_levels(hmap_path: Path, terrain_xml: Path, tile_levels: Sequence[Sequence[int]]) -> Dict[str, object]:
    data, width, height, offset = read_grid_header(hmap_path, b"HMAP")
    expected_w = len(tile_levels[0]) + 1
    expected_h = len(tile_levels) + 1
    if width != expected_w or height != expected_h:
        raise ValueError(f"HMAP is {width}x{height}, expected {expected_w}x{expected_h}")

    standard, bias, scale = read_terrain_quant(terrain_xml)
    heights: List[float] = []
    levels: List[int] = []
    changed = 0
    base_level = min(v for row in tile_levels for v in row)

    for y in range(height):
        for x in range(width):
            level = _height_vertex_level_from_tile_levels(tile_levels, x, y, base_level)
            heights.append(height_for_level(level, standard))
            levels.append(level)

    for index, (world_height, level) in enumerate(zip(heights, levels)):
        pos = offset + index * 6
        old_q = struct.unpack_from("<H", data, pos + 2)[0]
        old_level = struct.unpack_from("<H", data, pos + 4)[0]
        q = max(0, min(65535, height_to_quant(world_height, standard, bias, scale)))
        if q != old_q or level != old_level:
            changed += 1
        struct.pack_into("<HH", data, pos + 2, q, level)

    hmap_path.write_bytes(data)
    return {
        "heights": heights,
        "levels": levels,
        "width": width,
        "height": height,
        "summary": {
            "t3HeightMap_changed_vertices": changed,
            "height_standard": standard,
            "height_quantize_bias": bias,
            "height_quantize_scale": scale,
            "height_requantized": False,
        },
    }


def _height_vertex_level_from_tile_levels(tile_levels: Sequence[Sequence[int]], x: int, y: int, base: int) -> int:
    tile_w = len(tile_levels[0])
    tile_h = len(tile_levels)
    candidates: List[int] = []
    for ty in (y - 1, y):
        for tx in (x - 1, x):
            if 0 <= tx < tile_w and 0 <= ty < tile_h:
                candidates.append(int(tile_levels[ty][tx]))
    if not candidates:
        return base
    high = max(candidates)
    # Editor-like heuristic: a vertex becomes high if at least two adjacent
    # authoring cells are high, or if it is the center of a 2x2 authoring block.
    if sum(1 for v in candidates if v == high and high > base) >= 2:
        return high
    return base


def _write_sync_height_map(smap_path: Path, hmap: Dict[str, object]) -> Dict[str, object]:
    if not smap_path.exists():
        return {"t3SyncHeightMap_changed_vertices": 0}
    data = bytearray(smap_path.read_bytes())
    if len(data) < 64 or bytes(data[:4]) != b"SMAP":
        return {"t3SyncHeightMap_changed_vertices": 0}
    width, height = struct.unpack_from("<II", data, 8)
    offset = len(data) - width * height * 4
    h_width = int(hmap["width"])
    h_height = int(hmap["height"])
    heights = hmap["heights"]
    levels = hmap["levels"]
    changed = 0
    for y in range(height):
        for x in range(width):
            hx = min(x, h_width - 1)
            hy = min(y, h_height - 1)
            h_index = hy * h_width + hx
            visual = _smoothed_height(heights, h_width, h_height, hx, hy)
            new = max(-32768, min(32767, int(round(float(visual) * SYNC_HEIGHT_UNIT))))
            new_level = max(-32768, min(32767, int(levels[h_index])))
            pos = offset + (y * width + x) * 4
            old, old_level = struct.unpack_from("<hh", data, pos)
            if new != old or new_level != old_level:
                struct.pack_into("<hh", data, pos, new, new_level)
                changed += 1
    smap_path.write_bytes(data)
    return {"t3SyncHeightMap_changed_vertices": changed}


def _smoothed_height(heights: Sequence[float], width: int, height: int, x: int, y: int) -> float:
    kernel = ((1.0, 2.0, 1.0), (2.0, 4.0, 2.0), (1.0, 2.0, 1.0))
    total = 0.0
    weight_total = 0.0
    for ky, row in enumerate(kernel):
        yy = y + ky - 1
        if yy < 0 or yy >= height:
            continue
        for kx, weight in enumerate(row):
            xx = x + kx - 1
            if xx < 0 or xx >= width:
                continue
            total += float(heights[yy * width + xx]) * weight
            weight_total += weight
    return total / weight_total if weight_total else float(heights[y * width + x])


def _write_cell_flags(flags_path: Path, tile_levels: Sequence[Sequence[int]]) -> Dict[str, object]:
    data, width, height, offset = read_grid_header(flags_path, b"LFCT")
    if len(tile_levels) != height or len(tile_levels[0]) != width:
        raise ValueError(f"LFCT is {width}x{height}, levels are {len(tile_levels[0])}x{len(tile_levels)}")
    changed = 0
    for y in range(height):
        for x in range(width):
            levels = {
                tile_levels[ny][nx]
                for ny in range(max(0, y - 1), min(height, y + 2))
                for nx in range(max(0, x - 1), min(width, x + 2))
            }
            pos = offset + y * width + x
            old = data[pos]
            if len(levels) > 1:
                data[pos] = old | 0x01
            if data[pos] != old:
                changed += 1
    flags_path.write_bytes(data)
    return {"t3CellFlags_changed_cells": changed}


def _ensure_terrain_xml(
    path: Path,
    half: Sequence[Sequence[int]],
    fill_all: bool = False,
    include_shifted_boundary: bool = False,
    boundary_grow_radius: int = 0,
) -> Dict[str, object]:
    if not path.exists():
        return {"t3Terrain_xml_updated": False, "cliff_cell_entries": 0}
    text = path.read_text(encoding="utf-8", errors="ignore")
    original = text
    if "cliffSetList" not in text:
        tile_match = re.search(r'<heightMap\b[^>]*\btileSet="([^"]+)"', text)
        tile_set = tile_match.group(1) if tile_match else "Agria"
        insert = (
            f'\n        <cliffSetList num="1">'
            f'\n            <cliffSet i="0" name="{tile_set}Cliff0"/>'
            f'\n        </cliffSetList>'
        )
        text = re.sub(r'(<heightMap\b[^>]*>)', r"\1" + insert, text, count=1)

    entries, pattern_counts, coarse_total = _build_cliff_cell_entries_from_half(
        half,
        fill_all=fill_all,
        include_shifted_boundary=include_shifted_boundary,
        boundary_grow_radius=boundary_grow_radius,
    )
    if entries:
        body = "\n".join(
            f'            <cc i="{index}" f="1" cid="0" cvar="{cvar}"/>' for index, cvar in entries
        )
        replacement = f'<cliffCellList num="{coarse_total}" numOccupied="{len(entries)}">\n{body}\n        </cliffCellList>'
    else:
        replacement = f'<cliffCellList num="{coarse_total}" numOccupied="0"/>'
    text = re.sub(
        r'<cliffCellList\b[^>]*/>|<cliffCellList\b[^>]*>.*?</cliffCellList>',
        replacement,
        text,
        count=1,
        flags=re.S,
    )
    if text != original:
        path.write_text(text, encoding="utf-8")
    return {
        "t3Terrain_xml_updated": text != original,
        "cliff_cell_entries": len(entries),
        "cliff_cell_pattern_counts": pattern_counts,
    }


def _build_cliff_cell_entries_from_half(
    half: Sequence[Sequence[int]],
    fill_all: bool = False,
    include_shifted_boundary: bool = False,
    boundary_grow_radius: int = 0,
) -> Tuple[List[Tuple[int, int]], Dict[str, int], int]:
    """Build cc entries for boundary authoring cells.

    In the sample maps, a cc entry is better modeled as metadata attached to
    a high cliff authoring cell that touches another cliff level. Interior
    high cells are plain plateau and should not receive a cc entry.
    """
    half_h = len(half)
    half_w = len(half[0]) if half_h else 0
    base = min(v for row in half for v in row)

    def level(hx: int, hy: int) -> int:
        if 0 <= hx < half_w and 0 <= hy < half_h:
            return int(half[hy][hx])
        return base

    occupied: Set[Cell] = set()
    patterns: Dict[Cell, str] = {}
    cvars: Dict[Cell, int] = {}
    boundary_cells: List[Cell] = []
    for hy in range(half_h):
        for hx in range(half_w):
            here = int(half[hy][hx])
            if fill_all:
                occupied.add((hx, hy))
                patterns[(hx, hy)] = "cell_all"
                continue
            if here <= base:
                continue
            low_neighbors = [
                (dx, dy)
                for dy in (-1, 0, 1)
                for dx in (-1, 0, 1)
                if (dx or dy) and level(hx + dx, hy + dy) != here
            ]
            if not low_neighbors:
                continue
            occupied.add((hx, hy))
            patterns[(hx, hy)] = _boundary_pattern_name(low_neighbors)
            cvar = _cell_boundary_cvar(hx, hy, half, base)
            cvars[(hx, hy)] = cvar
            boundary_cells.append((hx, hy))
            if include_shifted_boundary:
                sx = hx - 1
                sy = hy - 1
                if 0 <= sx < half_w and 0 <= sy < half_h:
                    occupied.add((sx, sy))
                    patterns.setdefault((sx, sy), "cell_shifted_boundary")
                    cvars.setdefault((sx, sy), cvar)

    if boundary_grow_radius > 0:
        for hx, hy in boundary_cells:
            source_cvar = cvars.get((hx, hy), _cell_boundary_cvar(hx, hy, half, base))
            for dy in range(-boundary_grow_radius, boundary_grow_radius + 1):
                for dx in range(-boundary_grow_radius, boundary_grow_radius + 1):
                    sx = hx + dx
                    sy = hy + dy
                    if 0 <= sx < half_w and 0 <= sy < half_h:
                        occupied.add((sx, sy))
                        patterns.setdefault((sx, sy), "cell_boundary_grown")
                        cvars.setdefault((sx, sy), source_cvar)

    entries: List[Tuple[int, int]] = []
    pattern_counts: Counter[str] = Counter()
    for hx, hy in sorted(occupied, key=lambda p: (p[1], p[0])):
        cvar = cvars.get((hx, hy), _cell_boundary_cvar(hx, hy, half, base))
        pattern_counts[patterns[(hx, hy)]] += 1
        entries.append((hy * half_w + hx, cvar))
    return entries, dict(sorted(pattern_counts.items())), half_w * half_h


def _boundary_pattern_name(low_neighbors: Sequence[Cell]) -> str:
    dirs = set(low_neighbors)
    north = (0, -1) in dirs
    south = (0, 1) in dirs
    west = (-1, 0) in dirs
    east = (1, 0) in dirs
    if north and west:
        return "cell_corner_nw"
    if north and east:
        return "cell_corner_ne"
    if south and west:
        return "cell_corner_sw"
    if south and east:
        return "cell_corner_se"
    if north:
        return "cell_edge_north"
    if south:
        return "cell_edge_south"
    if west:
        return "cell_edge_west"
    if east:
        return "cell_edge_east"
    return "cell_diagonal"


def _cell_boundary_cvar(hx: int, hy: int, half: Sequence[Sequence[int]], base: int) -> int:
    half_h = len(half)
    half_w = len(half[0]) if half_h else 0
    here = int(half[hy][hx])

    def different(x: int, y: int) -> bool:
        if not (0 <= x < half_w and 0 <= y < half_h):
            return True
        return int(half[y][x]) != here

    north = different(hx, hy - 1)
    south = different(hx, hy + 1)
    west = different(hx - 1, hy)
    east = different(hx + 1, hy)

    # Match the stable 1x1/min-platform corner ordering seen in examples.
    if north and west:
        return 2
    if north and east:
        return 1
    if south and west:
        return 2
    if south and east:
        return 0
    if west:
        return 1
    if east:
        return 1
    if north:
        return 0
    if south:
        return 2
    return (hx * 13 + hy * 7) & 3


def _bounds(cells: Iterable[Cell]) -> Dict[str, int] | None:
    items = list(cells)
    if not items:
        return None
    return {
        "min_x": min(x for x, _ in items),
        "min_y": min(y for _, y in items),
        "max_x": max(x for x, _ in items),
        "max_y": max(y for _, y in items),
    }
