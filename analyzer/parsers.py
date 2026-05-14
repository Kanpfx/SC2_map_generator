#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Text, object, and grid parsers for SC2Map archives."""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from collections import deque
from typing import Any, Dict, Iterable, List, Optional, Tuple

from analyzer.mpq import MPQArchive


Grid = List[List[int]]

_INTERESTING_RE = re.compile(
    r"MineralField|VespeneGeyser|StartLocation|StartLoc|XelNaga|WatchTower|Collapsible|Destructible|Rock",
    re.I,
)
_KIND_RE = re.compile(r"(MineralField\w*|VespeneGeyser\w*|StartLocation|StartLoc\w*)", re.I)
_XY_RE = re.compile(r'\b(x|y)\s*=\s*"(-?\d+(?:\.\d+)?)"', re.I)


def decode_text(data: bytes) -> str:
    """Decode text using encodings commonly seen in SC2 map files."""
    for encoding in ("utf-8-sig", "utf-16-le", "utf-16", "latin1"):
        try:
            text = data.decode(encoding)
        except UnicodeError:
            continue
        if text.count("\x00") < max(2, len(text) // 20):
            return text
    return data.decode("utf-8", "ignore")


def read_first_text(mpq: MPQArchive, candidates: Iterable[str]) -> Optional[str]:
    """Read the first available text file from a list of internal paths."""
    for name in candidates:
        try:
            return decode_text(mpq.read_file(name))
        except Exception:
            continue
    return None


def parse_key_values(text: str) -> Dict[str, str]:
    """Parse simple key=value text such as localized GameStrings."""
    result: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("//") and "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip().strip('"')
    return result


def parse_mapinfo_dimensions(data: bytes) -> Optional[Tuple[int, int]]:
    """Read map dimensions from the known MapInfo header offsets."""
    if len(data) < 24:
        return None
    width, height = struct.unpack_from("<II", data, 16)
    if 16 <= width <= 4096 and 16 <= height <= 4096:
        return int(width), int(height)
    return None


def parse_document_dependencies(text: str) -> List[str]:
    """Parse SC2Mod/SC2Campaign dependencies from XML or plain text."""
    try:
        root = ET.fromstring(text)
        values = [elem.text or "" for elem in root.findall(".//Dependencies/Value")]
    except ET.ParseError:
        values = [text]

    deps = {
        dep.removeprefix("file:").strip()
        for value in values
        for dep in re.findall(r"(?:file:)?[\w ./-]+\.SC2(?:Mod|Campaign)", value, re.I)
    }
    return sorted(dep for dep in deps if dep)


def _known_t3_grid(data: bytes) -> Optional[Tuple[Grid, int, int]]:
    if len(data) < 32:
        return None

    magic = data[:4]
    if magic == b"HMAP":
        width, height = struct.unpack_from("<II", data, 8)
        offset, cell_size, fmt = 32, 6, None
    elif magic == b"SMAP":
        width, height = struct.unpack_from("<II", data, 8)
        offset, cell_size, fmt = len(data) - width * height * 4, 4, "<h"
        if offset not in (32, 64):
            return None
    elif magic == b"CLIF":
        width, height = struct.unpack_from("<II", data, 8)
        offset, cell_size, fmt = 32, 2, "<H"
    elif magic == b"LFCT":
        width, height = struct.unpack_from("<II", data, 24)
        offset, cell_size, fmt = 32, 1, None
    else:
        return None

    if not (16 <= width <= 2048 and 16 <= height <= 2048):
        return None
    if offset + width * height * cell_size > len(data):
        return None

    values: List[int] = []
    for index in range(width * height):
        start = offset + index * cell_size
        if magic == b"HMAP":
            values.append(struct.unpack_from("<H", data, start + 2)[0])
        elif fmt:
            values.append(struct.unpack_from(fmt, data, start)[0])
        else:
            values.append(data[start])

    return [values[y * width : (y + 1) * width] for y in range(height)], width, height


def bytes_to_grid(data: bytes, width_hint: Optional[int], height_hint: Optional[int]) -> Optional[Tuple[Grid, int, int]]:
    """Convert known t3 binary grid formats to a 2D integer grid."""
    return _known_t3_grid(data)


def cell_attribute_to_grid(data: bytes, width_hint: Optional[int], height_hint: Optional[int]) -> Optional[Tuple[Grid, int, int]]:
    if not width_hint or not height_hint or len(data) < 4:
        return None
    need = width_hint * height_hint
    body = data[4:]
    if len(body) < need:
        return None
    values = list(body[:need])
    return [values[y * width_hint : (y + 1) * width_hint] for y in range(height_hint)], width_hint, height_hint


def connected_components(mask: List[List[bool]]) -> Tuple[int, float]:
    """Return component count and largest-component ratio for a bool grid."""
    height = len(mask)
    width = len(mask[0]) if height else 0
    total = sum(1 for row in mask for value in row if value)
    if not total:
        return 0, 0.0

    seen = [[False] * width for _ in range(height)]
    components = 0
    largest = 0

    for start_y, row in enumerate(mask):
        for start_x, value in enumerate(row):
            if not value or seen[start_y][start_x]:
                continue

            components += 1
            size = 0
            queue = deque([(start_x, start_y)])
            seen[start_y][start_x] = True

            while queue:
                x, y = queue.popleft()
                size += 1
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < width and 0 <= ny < height and mask[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        queue.append((nx, ny))

            largest = max(largest, size)

    return components, largest / total


def scan_objects_from_text(text: str) -> List[Dict[str, Any]]:
    """Extract resources, start locations, and key neutral objects."""
    try:
        objects = _scan_objects_xml(text)
        if objects:
            return objects
    except ET.ParseError:
        pass
    return _scan_objects_lines(text)


def _scan_objects_xml(text: str) -> List[Dict[str, Any]]:
    objects: List[Dict[str, Any]] = []
    root = ET.fromstring(text)

    for elem in root.iter():
        attrs = elem.attrib
        unit_type = attrs.get("UnitType") or attrs.get("Type") or attrs.get("Id")
        pos = attrs.get("Position")
        if not unit_type or not pos or not _INTERESTING_RE.search(unit_type):
            continue
        if elem.tag != "ObjectUnit" and not re.search(r"MineralField|VespeneGeyser|StartLocation|StartLoc", unit_type, re.I):
            continue

        parts = [part.strip() for part in pos.split(",")]
        if len(parts) < 2:
            continue

        item: Dict[str, Any] = {
            "id": unit_type,
            "source": "Objects",
            "object_type": elem.tag,
            "x": float(parts[0]),
            "y": float(parts[1]),
        }
        if len(parts) > 2:
            item["z"] = float(parts[2])
        if "Player" in attrs:
            item["owner"] = attrs["Player"]

        low = unit_type.lower()
        if "xelnaga" in low or "watchtower" in low:
            item["category"] = "vision"
        elif "collapsible" in low:
            item["category"] = "collapsible"
        elif "destructible" in low or "rock" in low:
            item["category"] = "destructible"
        objects.append(item)

    return objects


def _scan_objects_lines(text: str) -> List[Dict[str, Any]]:
    objects: List[Dict[str, Any]] = []
    for line in text.splitlines():
        kind = _KIND_RE.search(line)
        if not kind:
            continue
        coords = {match.group(1).lower(): float(match.group(2)) for match in _XY_RE.finditer(line)}
        item: Dict[str, Any] = {"id": kind.group(1), "source": "text"}
        if "x" in coords and "y" in coords:
            item.update({"x": coords["x"], "y": coords["y"]})
        objects.append(item)
    return objects


def guess_objects(mpq: MPQArchive) -> List[Dict[str, Any]]:
    """Read known object files and return parsed interesting objects."""
    for name in ("Objects", "Objects.xml"):
        if not mpq.exists(name):
            continue
        try:
            objects = scan_objects_from_text(decode_text(mpq.read_file(name)))
        except Exception:
            continue
        if objects:
            return objects
    return []


def cluster_resources(objects: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Group mineral patches into base clusters and attach nearby geysers."""
    minerals = _objects_matching(objects, "mineral")
    geysers = _objects_matching(objects, "geyser")
    starts = _objects_matching(objects, "start")
    neutral = [o for o in objects if o.get("category") in {"vision", "collapsible", "destructible"} and "x" in o]

    radius_sq = 12.0 * 12.0
    mineral_coords = [(index, float(o["x"]), float(o["y"])) for index, o in enumerate(minerals)]
    used: set[int] = set()
    bases: List[Dict[str, Any]] = []

    for index, _, _ in mineral_coords:
        if index in used:
            continue

        group_indexes = _collect_nearby_minerals(index, mineral_coords, used, radius_sq)
        group = [minerals[i] for i in group_indexes]
        center_x = sum(float(item["x"]) for item in group) / len(group)
        center_y = sum(float(item["y"]) for item in group) / len(group)
        gas = [g for g in geysers if _near_any(g, group, radius_sq)]

        bases.append(
            {
                "id": len(bases) + 1,
                "center": {"x": round(center_x, 2), "y": round(center_y, 2)},
                "minerals": len(group),
                "geysers": len(gas),
            }
        )

    return {
        "minerals": minerals,
        "vespene_geysers": geysers,
        "start_locations": starts,
        "neutral_interactives": neutral,
        "bases": bases,
    }


def _objects_matching(objects: List[Dict[str, Any]], needle: str) -> List[Dict[str, Any]]:
    return [o for o in objects if needle in o.get("id", "").lower() and "x" in o]


def _collect_nearby_minerals(
    start: int,
    mineral_coords: List[Tuple[int, float, float]],
    used: set[int],
    radius_sq: float,
) -> List[int]:
    group: List[int] = []
    stack = [start]
    used.add(start)

    while stack:
        index = stack.pop()
        group.append(index)
        _, x, y = mineral_coords[index]
        for other, ox, oy in mineral_coords:
            if other not in used and (x - ox) ** 2 + (y - oy) ** 2 <= radius_sq:
                used.add(other)
                stack.append(other)

    return group


def _near_any(item: Dict[str, Any], group: List[Dict[str, Any]], radius_sq: float) -> bool:
    x, y = float(item["x"]), float(item["y"])
    return any((float(other["x"]) - x) ** 2 + (float(other["y"]) - y) ** 2 <= radius_sq for other in group)
