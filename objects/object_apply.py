from __future__ import annotations

import math
import re
from pathlib import Path
from random import Random
from typing import Dict, List, Sequence, Set, Tuple

from terrain.ramp_apply import _level_components, _read_clif_levels


Cell = Tuple[int, int]
Object = Dict[str, object]


def add_resource_objects_in_place(map_dir: str | Path, verbose: bool = False) -> Dict[str, object]:
    """Place start locations and resources on top of the final cliff layout."""
    map_dir = Path(map_dir)
    cliff_levels = _read_clif_levels(map_dir / "t3SyncCliffLevel")
    width = len(cliff_levels[0]) if cliff_levels else 0
    height = len(cliff_levels)
    rng = Random(width * 8191 + height * 131 + sum(sum(row) for row in cliff_levels))

    objects: List[Object] = []
    used_cells: Set[Cell] = set()
    next_object_id = 100000000

    high_plateaus = sorted(_level_components(cliff_levels, 3), key=len, reverse=True)
    for index, component in enumerate(high_plateaus[:2]):
        # Put spawn points on the two largest high-ground components so the map stays symmetric and playable.
        start = _component_center_cell(component, cliff_levels, used_cells, min_edge_distance=2)
        if start is None:
            continue
        objects.append(
            {
                "kind": "point",
                "id": next_object_id,
                "position": _position(start),
                "type": "StartLoc",
                "name": f"Start Location {index + 1:03d}",
            }
        )
        next_object_id += 1
        used_cells.add(start)
        next_object_id = _append_resource_cluster(objects, next_object_id, cliff_levels, component, start, used_cells, rng)

    medium_plateaus = sorted(_level_components(cliff_levels, 2), key=len, reverse=True)
    for component in medium_plateaus:
        if len(component) < 80:
            continue
        if _component_touches_level(cliff_levels, component, 3):
            continue
        # Resource clusters are only placed on wide, flat level-2 plateaus.
        center = _component_center_cell(component, cliff_levels, used_cells, min_edge_distance=2)
        if center is None:
            continue
        next_object_id = _append_resource_cluster(objects, next_object_id, cliff_levels, component, center, used_cells, rng)

    _write_objects(map_dir / "Objects", objects)
    _write_objects_version(map_dir / "Objects.version")
    _ensure_component_list(map_dir / "ComponentList.SC2Components")
    _ensure_preload_units(map_dir / "Preload.xml")

    if verbose:
        print(f"[objects] placed {len(objects)} objects", flush=True)
    return {
        "objects_added": len(objects),
        "start_locations_added": sum(1 for obj in objects if obj["kind"] == "point"),
        "resource_units_added": sum(1 for obj in objects if obj["kind"] == "unit"),
    }


def _append_resource_cluster(
    objects: List[Object],
    next_id: int,
    levels: Sequence[Sequence[int]],
    component: Set[Cell],
    center: Cell,
    occupied: Set[Cell],
    rng: Random,
) -> int:
    targets: List[Tuple[str, int, float]] = []
    for index in range(8):
        angle = -70.0 + index * 20.0
        targets.append(("MineralField", 5 + (index % 2), angle))
    targets.extend([("VespeneGeyser", 8, -45.0), ("VespeneGeyser", 8, 45.0)])

    outward = _outward_angle(center, len(levels[0]), len(levels))
    for unit_type, radius, offset_angle in targets:
        preferred = outward + math.radians(offset_angle + rng.uniform(-4.0, 4.0))
        cell = _find_safe_cell_near_arc(levels, component, center, radius, preferred, occupied)
        if cell is None:
            continue
        objects.append(
            {
                "kind": "unit",
                "id": next_id,
                "position": _position(cell),
                "unit_type": unit_type,
            }
        )
        next_id += 1
        occupied.add(cell)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                occupied.add((cell[0] + dx, cell[1] + dy))
    return next_id


def _component_touches_level(levels: Sequence[Sequence[int]], component: Set[Cell], target: int) -> bool:
    height = len(levels)
    width = len(levels[0]) if height else 0
    for x, y in component:
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < width and 0 <= ny < height and levels[ny][nx] == target:
                return True
    return False


def _component_center_cell(
    component: Set[Cell],
    levels: Sequence[Sequence[int]],
    occupied: Set[Cell],
    min_edge_distance: int,
) -> Cell | None:
    cx = sum(x for x, _ in component) / len(component)
    cy = sum(y for _, y in component) / len(component)
    candidates = [
        cell
        for cell in component
        if cell not in occupied and _is_safe_plateau_cell(levels, component, cell, min_edge_distance)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda c: (abs(c[0] - cx) + abs(c[1] - cy), c[1], c[0]))


def _find_safe_cell_near_arc(
    levels: Sequence[Sequence[int]],
    component: Set[Cell],
    center: Cell,
    radius: int,
    preferred_angle: float,
    occupied: Set[Cell],
) -> Cell | None:
    cx, cy = center
    candidates: List[Tuple[float, Cell]] = []
    for delta_radius in range(0, 5):
        for sign in (1, -1):
            r = radius + delta_radius * sign
            if r < 3:
                continue
            for step in range(-8, 9):
                angle = preferred_angle + math.radians(step * 6)
                x = int(round(cx + math.cos(angle) * r))
                y = int(round(cy + math.sin(angle) * r))
                cell = (x, y)
                if cell in occupied:
                    continue
                if cell not in component:
                    continue
                if not _is_safe_plateau_cell(levels, component, cell, min_edge_distance=1):
                    continue
                score = abs(step) + abs(delta_radius) * 3
                candidates.append((score, cell))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item[0], item[1][1], item[1][0]))[1]


def _is_safe_plateau_cell(
    levels: Sequence[Sequence[int]],
    component: Set[Cell],
    cell: Cell,
    min_edge_distance: int,
) -> bool:
    x, y = cell
    height = len(levels)
    width = len(levels[0]) if height else 0
    if not (0 <= x < width and 0 <= y < height):
        return False
    level = levels[y][x]
    for dy in range(-min_edge_distance, min_edge_distance + 1):
        for dx in range(-min_edge_distance, min_edge_distance + 1):
            nx = x + dx
            ny = y + dy
            if not (0 <= nx < width and 0 <= ny < height):
                return False
            if levels[ny][nx] != level or (nx, ny) not in component:
                return False
    return True


def _outward_angle(center: Cell, width: int, height: int) -> float:
    dx = center[0] - (width - 1) / 2.0
    dy = center[1] - (height - 1) / 2.0
    if dx == 0 and dy == 0:
        return 0.0
    return math.atan2(dy, dx)


def _position(cell: Cell) -> Tuple[float, float, float]:
    return (cell[0] + 0.5, cell[1] + 0.5, 0.0)


def _write_objects(path: Path, objects: Sequence[Object]) -> None:
    lines = ['<?xml version="1.0" encoding="utf-8"?>', '<PlacedObjects Version="27">']
    for obj in objects:
        x, y, z = obj["position"]
        if obj["kind"] == "point":
            lines.append(
                f'    <ObjectPoint Id="{obj["id"]}" Position="{_fmt_pos(x, y, z)}" '
                f'Scale="1,1,1" Type="{obj["type"]}" Name="{obj["name"]}" Color="0,0,0,0"/>'
            )
        else:
            lines.append(
                f'    <ObjectUnit Id="{obj["id"]}" Position="{_fmt_pos(x, y, z)}" '
                f'Scale="1,1,1" UnitType="{obj["unit_type"]}"/>'
            )
    lines.append("</PlacedObjects>")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fmt_pos(x: float, y: float, z: float) -> str:
    return f"{x:g},{y:g},{z:g}"


def _write_objects_version(path: Path) -> None:
    path.write_bytes(
        bytes.fromhex(
            "63 64 65 73 62 6f 6c 70 02 00 00 00 99 7a 01 00 "
            "05 00 00 00 00 00 00 00 0f 00 00 00 99 7a 01 00 "
            "02 00 00 00 d9 c9 fe 69 01 00 00 00"
        )
    )


def _ensure_component_list(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="ignore")
    if 'Type="plob"' in text:
        return
    insert = '    <DataComponent Type="plob">Objects</DataComponent>\n'
    text = text.replace("</Components>", insert + "</Components>")
    path.write_text(text, encoding="utf-8")


def _ensure_preload_units(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="ignore")
    required = [
        '<Unit id="MineralField"/>',
        '<Unit id="VespeneGeyser"/>',
    ]
    for line in required:
        unit_id = re.search(r'id="([^"]+)"', line).group(1)
        if f'id="{unit_id}"' not in text:
            text = text.replace("</Preload>", line + "\n</Preload>")
    path.write_text(text, encoding="utf-8")
