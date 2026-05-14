#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Top-level SC2 map analysis pipeline."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from analyzer.mpq import MPQArchive
from analyzer.parsers import (
    bytes_to_grid,
    cell_attribute_to_grid,
    cluster_resources,
    connected_components,
    guess_objects,
    parse_document_dependencies,
    parse_mapinfo_dimensions,
    parse_key_values,
    read_first_text,
)
from analyzer.render import convert_minimap, draw_access_buildability_map, draw_cliff_map, draw_heightmap, draw_info_map, draw_overview

Grid = List[List[int]]


def _grid_stats(grid: Grid) -> Dict[str, int]:
    values = [v for row in grid for v in row]
    return {"min": min(values), "max": max(values), "width": len(grid[0]), "height": len(grid)}


def _pathing_metrics(grid: Grid, cell_attr: Optional[Grid]) -> Dict[str, Any]:
    h, w = len(grid), len(grid[0])

    def attr(x: int, y: int) -> int:
        return cell_attr[y][x] if cell_attr and y < len(cell_attr) and x < len(cell_attr[y]) else 0

    walkable_mask = [[(v & 2) != 0 and attr(x, y) != 255 for x, v in enumerate(row)] for y, row in enumerate(grid)]
    comps, largest = connected_components(walkable_mask)
    walkable = sum(1 for row in walkable_mask for v in row if v) / (w * h)
    buildable = sum(1 for y, row in enumerate(grid) for x, v in enumerate(row) if (v & 1) == 0 and attr(x, y) == 0) / (w * h)
    return {
        "ground": {
            "width": w,
            "height": h,
            "walkable_area_ratio": round(walkable, 4),
            "connected_components": comps,
            "main_component_area_ratio": round(largest, 4),
        },
        "buildable": {"buildable_area_ratio": round(buildable, 4)},
    }


def analyze_map(map_path: Path, out_dir: Path) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    warnings: List[str] = []
    visual_outputs: List[str] = []
    raw = map_path.read_bytes()
    mpq = MPQArchive(map_path, raw)

    game_strings = read_first_text(
        mpq,
        [
            "enUS.SC2Data/LocalizedData/GameStrings.txt",
            "zhCN.SC2Data/LocalizedData/GameStrings.txt",
            "LocalizedData/GameStrings.txt",
        ],
    )
    kv = parse_key_values(game_strings or "")
    title = kv.get("DocInfo/Name") or kv.get("DocInfo/Title") or map_path.stem

    width = height = None
    map_info_name = "MapInfo"
    if mpq.exists(map_info_name):
        try:
            dims = parse_mapinfo_dimensions(mpq.read_file(map_info_name))
            if dims:
                width, height = dims
            else:
                warnings.append("MapInfo parse failed: cannot determine dimensions from fixed offsets")
        except Exception as exc:
            warnings.append(f"MapInfo read failed: {exc}")

    document_info = read_first_text(mpq, ["DocumentInfo"])
    component_text = read_first_text(mpq, ["ComponentList.SC2Components"])
    dependencies = parse_document_dependencies(document_info or "")
    if not dependencies:
        dependencies = sorted(set(re.findall(r"[\w ./-]+\.SC2(?:Mod|Campaign)", component_text or "", re.I)))

    objects = guess_objects(mpq)
    resources = cluster_resources(objects)
    terrain: Dict[str, Any] = {}
    pathing: Dict[str, Any] = {}
    cliff_grid: Optional[Grid] = None
    height_grid: Optional[Grid] = None
    pathing_grid: Optional[Grid] = None
    cell_attr_grid: Optional[Grid] = None

    height_name = "t3HeightMap"
    if mpq.exists(height_name):
        try:
            parsed = bytes_to_grid(mpq.read_file(height_name), width, height)
            if parsed:
                grid, gw, gh = parsed
                height_grid = grid
                width, height = width or gw, height or gh
                draw_heightmap(grid, out_dir / "heightmap.png")
                terrain["height"] = {**_grid_stats(grid), "image": "heightmap.png"}
                visual_outputs.append("heightmap.png")
        except Exception as exc:
            warnings.append(f"Height map render failed: {height_name}: {exc}")

    cliff_name = "t3SyncCliffLevel"
    if mpq.exists(cliff_name):
        try:
            parsed = bytes_to_grid(mpq.read_file(cliff_name), width, height)
            if parsed:
                cliff_grid, _, _ = parsed
                width, height = len(cliff_grid[0]), len(cliff_grid)
                terrain["cliffs"] = {**_grid_stats(cliff_grid), "image": "cliffs.png"}
        except Exception as exc:
            warnings.append(f"Cliff map read failed: {cliff_name}: {exc}")

    pathing_name = "t3CellFlags"
    if mpq.exists(pathing_name):
        try:
            parsed = bytes_to_grid(mpq.read_file(pathing_name), width, height)
            if parsed:
                pathing_grid, gw, gh = parsed
                width, height = gw, gh
                attr_name = "CellAttribute_Pnp"
                if mpq.exists(attr_name):
                    attr = cell_attribute_to_grid(mpq.read_file(attr_name), gw, gh)
                    cell_attr_grid = attr[0] if attr else None
                draw_access_buildability_map(pathing_grid, out_dir / "access_buildability.png", cell_attr_grid)
                visual_outputs.append("access_buildability.png")
                pathing = _pathing_metrics(pathing_grid, cell_attr_grid)
        except Exception as exc:
            warnings.append(f"Pathing map render failed: {pathing_name}: {exc}")

    if cliff_grid:
        try:
            draw_cliff_map(cliff_grid, out_dir / "cliffs.png", pathing_grid, cell_attr_grid)
            visual_outputs.append("cliffs.png")
        except Exception as exc:
            warnings.append(f"Cliff overlay render failed: {exc}")

    if width and height:
        draw_info_map(out_dir / "info.png", (int(width), int(height)), resources)
        visual_outputs.append("info.png")
        if height_grid and pathing_grid:
            draw_overview(height_grid, pathing_grid, cell_attr_grid, (int(width), int(height)), resources, out_dir / "overview.png")
        else:
            draw_info_map(out_dir / "overview.png", (int(width), int(height)), resources)
        visual_outputs.append("overview.png")
        resources["image"] = "info.png"

    minimap_name = "Minimap.tga"
    if mpq.exists(minimap_name):
        try:
            convert_minimap(mpq.read_file(minimap_name), out_dir / "minimap.png")
            visual_outputs.append("minimap.png")
        except Exception as exc:
            warnings.append(f"Minimap convert failed: {minimap_name}: {exc}")

    internal_sample = mpq.names[:80]

    result: Dict[str, Any] = {
        "file": {
            "path": str(map_path),
            "size_bytes": len(raw),
            "hash_sha256": hashlib.sha256(raw).hexdigest(),
            "archive_type": "MPQ/SC2Map",
        },
        "metadata": {
            "title": title,
            "description": kv.get("DocInfo/Desc") or kv.get("DocInfo/Description"),
            "author": kv.get("DocInfo/Author"),
            "dependencies": dependencies,
        },
        "map": {
            "width": width,
            "height": height,
            "internal_file_count": len(mpq.names),
            "internal_files_sample": internal_sample,
        },
        "terrain": terrain,
        "pathing": pathing,
        "resources": resources,
        "objects": objects[:500],
        "triggers": {
            "has_trigger_file": any("trigger" in n.lower() for n in mpq.names),
            "trigger_files": [n for n in mpq.names if "trigger" in n.lower()][:20],
        },
        "visual_outputs": visual_outputs,
        "warnings": warnings,
    }
    (out_dir / "map.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
