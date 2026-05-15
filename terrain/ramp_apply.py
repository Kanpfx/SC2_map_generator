from __future__ import annotations

import re
import struct
from pathlib import Path
from random import Random
from typing import Dict, List, Optional, Set, Tuple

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


def add_one_3_to_2_ramp_in_place(map_dir: str | Path, verbose: bool = False) -> Dict[str, object]:
    """Add one small ramp between adjacent cliff level 3 and level 2 areas.

    This is intentionally conservative. It finds a simple straight 3-2 edge,
    writes the editor-style t3Terrain ramp object, opens the local cell flags,
    and reshapes only a small height footprint.
    """
    map_dir = Path(map_dir)
    clif = _read_clif_levels(map_dir / "t3SyncCliffLevel")
    candidate = _find_ramp_candidate(clif, high=3, low=2)
    if candidate is None:
        return {"ramp_added": False, "reason": "no suitable 3-2 edge found"}

    if verbose:
        print(f"[ramp] candidate: {candidate}", flush=True)

    _write_ramp_xml(map_dir / "t3Terrain.xml", candidate)
    cc_summary = _ensure_ramp_cliff_cells(map_dir / "t3Terrain.xml", candidate)
    hmap_summary = _write_ramp_heights(map_dir, candidate)
    flags_summary = _write_ramp_flags(map_dir / "t3CellFlags", candidate)
    cache_summary = remove_stale_render_cache(map_dir)

    return {
        "ramp_added": True,
        "ramp": candidate,
        **hmap_summary,
        **flags_summary,
        **cc_summary,
        **cache_summary,
    }


def add_basic_connectivity_ramps_in_place(map_dir: str | Path, verbose: bool = False) -> Dict[str, object]:
    """Add small symmetric ramps, with extra exits for main-base platforms."""
    map_dir = Path(map_dir)
    cliff_levels = _read_clif_levels(map_dir / "t3SyncCliffLevel")
    map_h = len(cliff_levels)
    map_w = len(cliff_levels[0]) if map_h else 0
    rng = Random(map_w * 1009 + map_h * 9173 + sum(sum(row) for row in cliff_levels))
    ramps: List[Dict[str, int]] = []

    high_ramp_centers: Set[Cell] = set()
    for component in _level_components(cliff_levels, 3):
        if _component_has_ramp_count(component, high_ramp_centers) >= 2:
            continue
        candidates = _find_component_ramp_candidates(cliff_levels, component, high=3, low=2)
        candidates = _rank_ramp_candidates_toward_center(candidates, component, map_w, map_h, rng)
        _append_center_biased_ramps(
            ramps,
            candidates,
            cliff_levels,
            map_w,
            map_h,
            high_ramp_centers,
            target_count=2,
            near_distance=3,
        )

    low_ramp_centers: Set[Cell] = set()
    for component in _level_components(cliff_levels, 2):
        if _component_has_ramp_count(component, low_ramp_centers) >= 2:
            continue
        candidates = _find_component_ramp_candidates(cliff_levels, component, high=2, low=1)
        if not candidates:
            continue
        candidates = _rank_ramp_candidates_toward_center(candidates, component, map_w, map_h, rng)
        _append_center_angle_pair_ramps(
            ramps,
            candidates,
            cliff_levels,
            map_w,
            map_h,
            low_ramp_centers,
        )

    if not ramps:
        return {"ramp_added": False, "reason": "no suitable ramp candidates found"}

    total_hmap = 0
    total_smap = 0
    total_flags = 0
    total_cc = 0
    for ramp in ramps:
        if verbose:
            print(f"[ramp] candidate: {ramp}", flush=True)
        _write_ramp_xml(map_dir / "t3Terrain.xml", ramp)
        cc_summary = _ensure_ramp_cliff_cells(map_dir / "t3Terrain.xml", ramp)
        hmap_summary = _write_ramp_heights(map_dir, ramp)
        flags_summary = _write_ramp_flags(map_dir / "t3CellFlags", ramp)
        total_hmap += hmap_summary["ramp_t3HeightMap_changed_vertices"]
        total_smap += hmap_summary["ramp_t3SyncHeightMap_changed_vertices"]
        total_flags += flags_summary["ramp_t3CellFlags_changed_cells"]
        total_cc += cc_summary["ramp_cliff_cells_added"]

    cache_summary = remove_stale_render_cache(map_dir)
    return {
        "ramp_added": True,
        "ramp_count": len(ramps),
        "ramps": ramps,
        "ramp_t3HeightMap_changed_vertices": total_hmap,
        "ramp_t3SyncHeightMap_changed_vertices": total_smap,
        "ramp_t3CellFlags_changed_cells": total_flags,
        "ramp_cliff_cells_added": total_cc,
        **cache_summary,
    }


def _append_symmetric_ramp_pair(ramps: List[Dict[str, int]], ramp: Dict[str, int], width: int, height: int) -> None:
    seen = {(r["cx"], r["cy"], r["dir"], r["hi"], r["lo"]) for r in ramps}
    for item in (ramp, _mirror_ramp(ramp, width, height)):
        key = (item["cx"], item["cy"], item["dir"], item["hi"], item["lo"])
        if key not in seen:
            ramps.append(item)
            seen.add(key)


def _append_center_biased_ramps(
    ramps: List[Dict[str, int]],
    candidates: List[Dict[str, int]],
    levels: List[List[int]],
    width: int,
    height: int,
    used_centers: Set[Cell],
    target_count: int,
    near_distance: int,
) -> None:
    picked_dirs: Set[int] = set()
    for candidate in candidates:
        if len(picked_dirs) >= target_count:
            return
        center = (candidate["cx"], candidate["cy"])
        mirror = _mirror_ramp(candidate, width, height)
        mirror_center = (mirror["cx"], mirror["cy"])
        if candidate["dir"] in picked_dirs:
            continue
        if _near_existing_ramp(center, used_centers, distance=near_distance):
            continue
        if _near_existing_ramp(mirror_center, used_centers, distance=near_distance):
            continue
        if not _ramp_still_matches_levels(levels, candidate):
            continue
        _append_symmetric_ramp_pair(ramps, candidate, width, height)
        used_centers.add(center)
        used_centers.add(mirror_center)
        picked_dirs.add(candidate["dir"])


def _append_center_angle_pair_ramps(
    ramps: List[Dict[str, int]],
    candidates: List[Dict[str, int]],
    levels: List[List[int]],
    width: int,
    height: int,
    used_centers: Set[Cell],
) -> None:
    picked_dirs: Set[int] = set()
    first = _append_first_available_ramp(ramps, candidates, levels, width, height, used_centers, picked_dirs, near_distance=3)
    if first is not None:
        perpendicular = [ramp for ramp in candidates if _directions_are_perpendicular(first["dir"], ramp["dir"])]
        _append_first_available_ramp(
            ramps,
            perpendicular,
            levels,
            width,
            height,
            used_centers,
            picked_dirs,
            near_distance=3,
        )


def _append_first_available_ramp(
    ramps: List[Dict[str, int]],
    candidates: List[Dict[str, int]],
    levels: List[List[int]],
    width: int,
    height: int,
    used_centers: Set[Cell],
    picked_dirs: Set[int],
    near_distance: int,
) -> Optional[Dict[str, int]]:
    for candidate in candidates:
        center = (candidate["cx"], candidate["cy"])
        mirror = _mirror_ramp(candidate, width, height)
        mirror_center = (mirror["cx"], mirror["cy"])
        if candidate["dir"] in picked_dirs:
            continue
        if _near_existing_ramp(center, used_centers, distance=near_distance):
            continue
        if _near_existing_ramp(mirror_center, used_centers, distance=near_distance):
            continue
        if not _ramp_still_matches_levels(levels, candidate):
            continue
        _append_symmetric_ramp_pair(ramps, candidate, width, height)
        used_centers.add(center)
        used_centers.add(mirror_center)
        picked_dirs.add(candidate["dir"])
        return candidate
    return None


def _directions_are_perpendicular(a: int, b: int) -> bool:
    ax, ay = _ramp_low_side_vector(a)
    bx, by = _ramp_low_side_vector(b)
    return ax * bx + ay * by == 0


def _mirror_ramp(ramp: Dict[str, int], width: int, height: int) -> Dict[str, int]:
    opposite_dir = {0: 1, 1: 0, 2: 3, 3: 2}
    # CLIF tiles are written from half-grid cells at (2*x-1, 2*y-1), so the
    # effective editor symmetry is shifted one extra tile outward on both axes.
    return {
        "dir": opposite_dir[ramp["dir"]],
        "cx": width - 2 - ramp["cx"],
        "cy": height - 2 - ramp["cy"],
        "hi": ramp["hi"],
        "lo": ramp["lo"],
    }


def _near_existing_ramp(center: Cell, used_centers: Set[Cell], distance: int = 10) -> bool:
    return any(abs(center[0] - x) <= distance and abs(center[1] - y) <= distance for x, y in used_centers)


def _component_has_existing_ramp(component: Set[Cell], used_centers: Set[Cell], distance: int = 8) -> bool:
    for center in used_centers:
        if any(abs(center[0] - x) <= distance and abs(center[1] - y) <= distance for x, y in component):
            return True
    return False


def _component_has_ramp_count(component: Set[Cell], used_centers: Set[Cell], distance: int = 8) -> int:
    return sum(
        1
        for center in used_centers
        if any(abs(center[0] - x) <= distance and abs(center[1] - y) <= distance for x, y in component)
    )


def _rank_ramp_candidates_toward_center(
    candidates: List[Dict[str, int]],
    component: Set[Cell],
    width: int,
    height: int,
    rng: Random,
) -> List[Dict[str, int]]:
    xs = [x for x, _ in component]
    ys = [y for _, y in component]
    comp_x = (min(xs) + max(xs)) / 2.0
    comp_y = (min(ys) + max(ys)) / 2.0
    to_center_x = (width - 1) / 2.0 - comp_x
    to_center_y = (height - 1) / 2.0 - comp_y

    def score(ramp: Dict[str, int]) -> Tuple[float, float, float]:
        low_x, low_y = _ramp_low_side_vector(ramp["dir"])
        inward = -(low_x * to_center_x + low_y * to_center_y)
        edge_distance = abs(ramp["cx"] - comp_x) + abs(ramp["cy"] - comp_y)
        return (inward, edge_distance, rng.random())

    return sorted(candidates, key=score)


def _ramp_low_side_vector(direction: int) -> Tuple[int, int]:
    if direction == 0:
        return (0, 1)
    if direction == 1:
        return (0, -1)
    if direction == 2:
        return (1, 0)
    return (-1, 0)


def _ramp_still_matches_levels(levels: List[List[int]], ramp: Dict[str, int]) -> bool:
    cx = ramp["cx"]
    cy = ramp["cy"]
    high = ramp["hi"]
    low = ramp["lo"]
    if ramp["dir"] == 2:
        return _rect_is(levels, cx - 5, cy - 2, 4, 5, high) and _rect_is(levels, cx - 1, cy - 2, 5, 5, low)
    if ramp["dir"] == 3:
        return _rect_is(levels, cx + 2, cy - 2, 4, 5, high) and _rect_is(levels, cx - 3, cy - 2, 5, 5, low)
    if ramp["dir"] == 1:
        return _rect_is(levels, cx - 2, cy - 2, 5, 4, low) and _rect_is(levels, cx - 2, cy + 2, 5, 5, high)
    return _rect_is(levels, cx - 2, cy - 1, 5, 4, low) and _rect_is(levels, cx - 2, cy - 6, 5, 5, high)


def _read_clif_levels(path: Path) -> List[List[int]]:
    data, width, height, offset = read_grid_header(path, b"CLIF")
    levels: List[List[int]] = []
    for y in range(height):
        row: List[int] = []
        for x in range(width):
            value = struct.unpack_from("<H", data, offset + (y * width + x) * 2)[0]
            row.append(value // CLIF_UNIT)
        levels.append(row)
    return levels


def _find_ramp_candidate(levels: List[List[int]], high: int, low: int) -> Optional[Dict[str, int]]:
    height = len(levels)
    width = len(levels[0]) if height else 0

    # Horizontal ramp: high plateau on the left, low plateau on the right.
    for y in range(3, height - 4):
        for x in range(3, width - 5):
            if not _rect_is(levels, x - 4, y - 2, 4, 5, high):
                continue
            if not _rect_is(levels, x, y - 2, 5, 5, low):
                continue
            return {"dir": 2, "cx": x + 1, "cy": y, "hi": high, "lo": low}

    # Vertical ramp: high plateau below, low plateau above.
    for y in range(3, height - 5):
        for x in range(3, width - 4):
            if not _rect_is(levels, x - 2, y - 4, 5, 4, low):
                continue
            if not _rect_is(levels, x - 2, y, 5, 5, high):
                continue
            return {"dir": 1, "cx": x, "cy": y - 2, "hi": high, "lo": low}

    return None


def _level_components(levels: List[List[int]], target: int) -> List[Set[Cell]]:
    height = len(levels)
    width = len(levels[0]) if height else 0
    seen: Set[Cell] = set()
    components: List[Set[Cell]] = []
    for y in range(height):
        for x in range(width):
            if levels[y][x] != target or (x, y) in seen:
                continue
            stack = [(x, y)]
            seen.add((x, y))
            component: Set[Cell] = set()
            while stack:
                cx, cy = stack.pop()
                component.add((cx, cy))
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < width and 0 <= ny < height and levels[ny][nx] == target and (nx, ny) not in seen:
                        seen.add((nx, ny))
                        stack.append((nx, ny))
            components.append(component)
    return components


def _find_component_low_ramp_candidates(
    levels: List[List[int]],
    component: Set[Cell],
    high: int,
    low: int,
) -> List[Dict[str, int]]:
    return _find_component_ramp_candidates(levels, component, high, low)


def _find_component_ramp_candidates(
    levels: List[List[int]],
    component: Set[Cell],
    high: int,
    low: int,
) -> List[Dict[str, int]]:
    if len(component) < 20:
        return []
    xs = [x for x, _ in component]
    ys = [y for _, y in component]
    mid_x = (min(xs) + max(xs)) / 2.0
    mid_y = (min(ys) + max(ys)) / 2.0
    out: List[Dict[str, int]] = []

    # Known-good editor shape: high plateau below, low plateau above.
    for y in range(3, len(levels) - 5):
        for x in range(3, len(levels[0]) - 4):
            high_rect = {(xx, yy) for yy in range(y, y + 5) for xx in range(x - 2, x + 3)}
            if not high_rect <= component:
                continue
            if not _rect_is(levels, x - 2, y - 4, 5, 4, low):
                continue
            out.append({"dir": 1, "cx": x, "cy": y - 2, "hi": high, "lo": low})

    # Known-good editor shape: high plateau on the left, low plateau on the right.
    for y in range(3, len(levels) - 4):
        for x in range(3, len(levels[0]) - 5):
            high_rect = {(xx, yy) for yy in range(y - 2, y + 3) for xx in range(x - 4, x)}
            if not high_rect <= component:
                continue
            if not _rect_is(levels, x, y - 2, 5, 5, low):
                continue
            out.append({"dir": 2, "cx": x + 1, "cy": y, "hi": high, "lo": low})

    # Known-good editor shape: high plateau above, low plateau below.
    for y in range(3, len(levels) - 5):
        for x in range(3, len(levels[0]) - 4):
            high_rect = {(xx, yy) for yy in range(y - 4, y + 1) for xx in range(x - 2, x + 3)}
            if not high_rect <= component:
                continue
            if not _rect_is(levels, x - 2, y + 1, 5, 4, low):
                continue
            out.append({"dir": 0, "cx": x, "cy": y + 2, "hi": high, "lo": low})

    # Known-good editor shape: high plateau on the right, low plateau on the left.
    for y in range(3, len(levels) - 4):
        for x in range(3, len(levels[0]) - 5):
            high_rect = {(xx, yy) for yy in range(y - 2, y + 3) for xx in range(x + 1, x + 5)}
            if not high_rect <= component:
                continue
            if not _rect_is(levels, x - 4, y - 2, 5, 5, low):
                continue
            out.append({"dir": 3, "cx": x - 1, "cy": y, "hi": high, "lo": low})

    unique: Dict[Tuple[int, int, int], Dict[str, int]] = {}
    for ramp in out:
        unique[(ramp["cx"], ramp["cy"], ramp["dir"])] = ramp
    return sorted(
        unique.values(),
        key=lambda r: (
            abs(r["cx"] - mid_x) + abs(r["cy"] - mid_y),
            r["cy"],
            r["cx"],
        ),
    )


def _rect_is(levels: List[List[int]], x: int, y: int, w: int, h: int, level: int) -> bool:
    height = len(levels)
    width = len(levels[0]) if height else 0
    if x < 0 or y < 0 or x + w > width or y + h > height:
        return False
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            if levels[yy][xx] != level:
                return False
    return True


def _write_ramp_xml(path: Path, ramp: Dict[str, int]) -> None:
    text = path.read_text(encoding="utf-8", errors="ignore")
    ramp_xml = _ramp_xml(ramp)

    if re.search(r"<rampList\b", text):
        match = re.search(r'<rampList\b[^>]*\bnum="(\d+)"[^>]*>', text)
        if not match:
            raise ValueError("unsupported rampList format")
        num = int(match.group(1)) + 1
        text = text[: match.start()] + re.sub(r'num="\d+"', f'num="{num}"', match.group(0), count=1) + text[match.end() :]
        text = re.sub(r"(</rampList>)", "            " + ramp_xml + "\n        " + r"\1", text, count=1)
    else:
        insert = f'\n        <rampList num="1">\n            {ramp_xml}\n        </rampList>'
        text = re.sub(r"(</cliffSetList>)", r"\1" + insert, text, count=1)

    path.write_text(text, encoding="utf-8")


def _ensure_ramp_cliff_cells(path: Path, ramp: Dict[str, int]) -> Dict[str, int]:
    """Fill a small cc/cvar patch around the ramp's visual footprint.

    The editor stores cliff render metadata in half-resolution cliffCellList
    cells. Adding a ramp opens a new local edge, so the old cliffCellList can be
    missing cells on one side of the ramp even when CLIF/HMAP/LFCT are valid.
    """
    text = path.read_text(encoding="utf-8", errors="ignore")
    match = re.search(r'<cliffCellList\b[^>]*\bnum="(\d+)"[^>]*>(.*?)</cliffCellList>', text, flags=re.S)
    if not match:
        return {"ramp_cliff_cells_added": 0}

    total = int(match.group(1))
    if total <= 0:
        return {"ramp_cliff_cells_added": 0}
    coarse_w = int(total ** 0.5)
    while coarse_w > 1 and total % coarse_w != 0:
        coarse_w -= 1
    coarse_h = total // coarse_w

    existing: Dict[int, str] = {}
    for cc in re.finditer(r'<cc\s+i="(\d+)"\s+f="[^"]*"\s+cid="[^"]*"\s+cvar="([^"]*)"\s*/>', match.group(2)):
        existing[int(cc.group(1))] = cc.group(2)

    cx = ramp["cx"] // 2
    cy = ramp["cy"] // 2
    # Keep this deliberately coarse: ramp render failures are usually caused by
    # missing cc/cvar around the opened edge, and over-covering a small local
    # patch is safer than trying to infer the exact editor cvar choice.
    wanted = set()
    for yy in range(cy - 5, cy + 6):
        for xx in range(cx - 5, cx + 6):
            if 0 <= xx < coarse_w and 0 <= yy < coarse_h:
                wanted.add(yy * coarse_w + xx)

    added = 0
    for index in sorted(wanted):
        if index not in existing:
            existing[index] = "0"
            added += 1

    if added == 0:
        return {"ramp_cliff_cells_added": 0}

    body = "\n".join(
        f'            <cc i="{index}" f="1" cid="0" cvar="{cvar}"/>' for index, cvar in sorted(existing.items())
    )
    replacement = f'<cliffCellList num="{total}" numOccupied="{len(existing)}">\n{body}\n        </cliffCellList>'
    text = text[: match.start()] + replacement + text[match.end() :]
    path.write_text(text, encoding="utf-8")
    return {"ramp_cliff_cells_added": added}


def _ramp_xml(ramp: Dict[str, int]) -> str:
    cx = ramp["cx"]
    cy = ramp["cy"]
    hi = ramp["hi"]
    lo = ramp["lo"]
    if ramp["dir"] == 0:
        return (
            f'<ramp dir="0" hi="{hi}" lo="{lo}" '
            f'leftLo="u(0.000000e+00, -1.000000e+00) r(-1.000000e+00, 0.000000e+00) c=({cx + 1:.6e}, {cy:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'leftHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'rightLo="u(0.000000e+00, -1.000000e+00) r(-1.000000e+00, 0.000000e+00) c=({cx - 1:.6e}, {cy:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'rightHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'base="u(0.000000e+00, -1.000000e+00) r(-1.000000e+00, 0.000000e+00) c=({cx:.6e}, {cy - 1:.6e}) w=2.000000e+00 h=1.000000e+00" '
            f'mid="u(0.000000e+00, -1.000000e+00) r(-1.000000e+00, 0.000000e+00) c=({cx:.6e}, {cy:.6e}) w=0.000000e+00 h=2.000000e+00" '
            f'cid="0" leftLoVar="0" leftHiVar="4294967295" rightLoVar="0" rightHiVar="4294967295"/>'
        )
    if ramp["dir"] == 2:
        return (
            f'<ramp dir="2" hi="{hi}" lo="{lo}" '
            f'leftLo="u(-1.000000e+00, 0.000000e+00) r(0.000000e+00, 1.000000e+00) c=({cx:.6e}, {cy - 1:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'leftHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'rightLo="u(-1.000000e+00, 0.000000e+00) r(0.000000e+00, 1.000000e+00) c=({cx:.6e}, {cy + 1:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'rightHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'base="u(-1.000000e+00, 0.000000e+00) r(0.000000e+00, 1.000000e+00) c=({cx - 1:.6e}, {cy:.6e}) w=2.000000e+00 h=1.000000e+00" '
            f'mid="u(-1.000000e+00, 0.000000e+00) r(0.000000e+00, 1.000000e+00) c=({cx:.6e}, {cy:.6e}) w=0.000000e+00 h=2.000000e+00" '
            f'cid="0" leftLoVar="0" leftHiVar="4294967295" rightLoVar="0" rightHiVar="4294967295"/>'
        )
    if ramp["dir"] == 3:
        return (
            f'<ramp dir="3" hi="{hi}" lo="{lo}" '
            f'leftLo="u(1.000000e+00, 0.000000e+00) r(0.000000e+00, -1.000000e+00) c=({cx:.6e}, {cy + 1:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'leftHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'rightLo="u(1.000000e+00, 0.000000e+00) r(0.000000e+00, -1.000000e+00) c=({cx:.6e}, {cy - 1:.6e}) w=1.000000e+00 h=2.000000e+00" '
            f'rightHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
            f'base="u(1.000000e+00, 0.000000e+00) r(0.000000e+00, -1.000000e+00) c=({cx + 1:.6e}, {cy:.6e}) w=2.000000e+00 h=1.000000e+00" '
            f'mid="u(1.000000e+00, 0.000000e+00) r(0.000000e+00, -1.000000e+00) c=({cx:.6e}, {cy:.6e}) w=0.000000e+00 h=2.000000e+00" '
            f'cid="0" leftLoVar="0" leftHiVar="4294967295" rightLoVar="0" rightHiVar="4294967295"/>'
        )
    return (
        f'<ramp dir="1" hi="{hi}" lo="{lo}" '
        f'leftLo="u(0.000000e+00, 1.000000e+00) r(1.000000e+00, 0.000000e+00) c=({cx - 1:.6e}, {cy:.6e}) w=1.000000e+00 h=2.000000e+00" '
        f'leftHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
        f'rightLo="u(0.000000e+00, 1.000000e+00) r(1.000000e+00, 0.000000e+00) c=({cx + 1:.6e}, {cy:.6e}) w=1.000000e+00 h=2.000000e+00" '
        f'rightHi="u(0.000000e+00, 0.000000e+00) r(0.000000e+00, 0.000000e+00) c=(0.000000e+00, 0.000000e+00) w=0.000000e+00 h=0.000000e+00" '
        f'base="u(0.000000e+00, 1.000000e+00) r(1.000000e+00, 0.000000e+00) c=({cx:.6e}, {cy + 1:.6e}) w=2.000000e+00 h=1.000000e+00" '
        f'mid="u(0.000000e+00, 1.000000e+00) r(1.000000e+00, 0.000000e+00) c=({cx:.6e}, {cy:.6e}) w=0.000000e+00 h=2.000000e+00" '
        f'cid="0" leftLoVar="0" leftHiVar="4294967295" rightLoVar="0" rightHiVar="4294967295"/>'
    )


def _write_ramp_heights(map_dir: Path, ramp: Dict[str, int]) -> Dict[str, int]:
    terrain_xml = map_dir / "t3Terrain.xml"
    standard, bias, scale = read_terrain_quant(terrain_xml)
    hmap_changed = _write_hmap_ramp(map_dir / "t3HeightMap", ramp, standard, bias, scale)
    smap_changed = _write_smap_ramp(map_dir / "t3SyncHeightMap", ramp, standard)
    return {"ramp_t3HeightMap_changed_vertices": hmap_changed, "ramp_t3SyncHeightMap_changed_vertices": smap_changed}


def _ramp_world_height(ramp: Dict[str, int], x: int, y: int, standard: float) -> Optional[float]:
    lo_h = height_for_level(ramp["lo"], standard)
    hi_h = height_for_level(ramp["hi"], standard)
    cx = ramp["cx"]
    cy = ramp["cy"]
    if ramp["dir"] in (2, 3):
        if not (cy - 2 <= y <= cy + 2 and cx - 2 <= x <= cx + 2):
            return None
        if ramp["dir"] == 3:
            t = max(0.0, min(1.0, (x - (cx - 2)) / 4.0))
        else:
            t = max(0.0, min(1.0, (cx + 2 - x) / 4.0))
    else:
        if not (cy - 2 <= y <= cy + 2 and cx - 2 <= x <= cx + 2):
            return None
        if ramp["dir"] == 0:
            t = max(0.0, min(1.0, (cy + 2 - y) / 4.0))
        else:
            t = max(0.0, min(1.0, (y - (cy - 2)) / 4.0))
    return lo_h + (hi_h - lo_h) * t


def _write_hmap_ramp(path: Path, ramp: Dict[str, int], standard: float, bias: float, scale: float) -> int:
    if not path.exists():
        return 0
    data, width, height, offset = read_grid_header(path, b"HMAP")
    changed = 0
    for y in range(height):
        for x in range(width):
            world = _ramp_world_height(ramp, x, y, standard)
            if world is None:
                continue
            pos = offset + (y * width + x) * 6
            old_q = struct.unpack_from("<H", data, pos + 2)[0]
            q = max(0, min(65535, height_to_quant(world, standard, bias, scale)))
            if q != old_q:
                struct.pack_into("<H", data, pos + 2, q)
                changed += 1
    path.write_bytes(data)
    return changed


def _write_smap_ramp(path: Path, ramp: Dict[str, int], standard: float) -> int:
    if not path.exists():
        return 0
    data = bytearray(path.read_bytes())
    if len(data) < 64 or bytes(data[:4]) != b"SMAP":
        return 0
    width, height = struct.unpack_from("<II", data, 8)
    offset = len(data) - width * height * 4
    changed = 0
    for y in range(height):
        for x in range(width):
            world = _ramp_world_height(ramp, x, y, standard)
            if world is None:
                continue
            pos = offset + (y * width + x) * 4
            old_h, old_level = struct.unpack_from("<hh", data, pos)
            new_h = max(-32768, min(32767, int(round(world * SYNC_HEIGHT_UNIT))))
            if new_h != old_h:
                struct.pack_into("<hh", data, pos, new_h, old_level)
                changed += 1
    path.write_bytes(data)
    return changed


def _write_ramp_flags(path: Path, ramp: Dict[str, int]) -> Dict[str, int]:
    data, width, height, offset = read_grid_header(path, b"LFCT")
    changed = 0

    def set_flag(x: int, y: int, value: int) -> None:
        nonlocal changed
        if 0 <= x < width and 0 <= y < height:
            pos = offset + y * width + x
            if data[pos] != value:
                data[pos] = value
                changed += 1

    cx = ramp["cx"]
    cy = ramp["cy"]
    if ramp["dir"] == 2:
        for y in range(cy - 2, cy + 2):
            for x in range(cx, cx + 2):
                set_flag(x, y, 0x03)
        for y in range(cy - 1, cy + 1):
            for x in range(cx - 2, cx):
                set_flag(x, y, 0x02)
    elif ramp["dir"] == 3:
        for y in range(cy - 2, cy + 2):
            for x in range(cx - 2, cx):
                set_flag(x, y, 0x03)
        for y in range(cy - 1, cy + 1):
            for x in range(cx + 1, cx + 3):
                set_flag(x, y, 0x02)
    elif ramp["dir"] == 1:
        for y in range(cy - 2, cy):
            for x in range(cx - 2, cx + 2):
                set_flag(x, y, 0x03)
        for y in range(cy, cy + 2):
            for x in range(cx - 1, cx + 1):
                set_flag(x, y, 0x02)
    else:
        for y in range(cy, cy + 2):
            for x in range(cx - 2, cx + 2):
                set_flag(x, y, 0x03)
        for y in range(cy - 2, cy):
            for x in range(cx, cx + 2):
                set_flag(x, y, 0x02)

    path.write_bytes(data)
    return {"ramp_t3CellFlags_changed_cells": changed}
