#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Simple utility to print tile dimensions of an SC2Map (MapInfo or t3 grids).

Usage:
    python -m SC2_map_generator.analyzer.get_tile_dims maps/Ladder/Melee/Empty128.SC2Map
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from analyzer.mpq import MPQArchive
from analyzer.parsers import parse_mapinfo_dimensions, bytes_to_grid


def probe_map(path: Path) -> Optional[tuple[int, int]]:
    raw = path.read_bytes()
    mpq = MPQArchive(path, raw)

    # Try MapInfo first
    if mpq.exists("MapInfo"):
        try:
            dims = parse_mapinfo_dimensions(mpq.read_file("MapInfo"))
            if dims:
                return dims
        except Exception:
            pass

    # Fallback: known t3 binary grids
    for name in ("t3HeightMap", "t3SyncCliffLevel", "t3CellFlags"):
        if mpq.exists(name):
            try:
                parsed = bytes_to_grid(mpq.read_file(name), None, None)
                if parsed:
                    _, w, h = parsed
                    return (w, h)
            except Exception:
                continue

    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Get tile dimensions of an SC2Map")
    parser.add_argument("map", type=Path, help="Path to .SC2Map file")
    args = parser.parse_args(argv)

    dims = probe_map(args.map)
    if dims:
        print(f"{dims[0]} x {dims[1]}")
        return 0
    print("Could not determine tile dimensions", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
