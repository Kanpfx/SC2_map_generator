#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Command-line entry point for SC2 map analysis."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from analyzer.analyzer import analyze_map


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SC2Map static analysis tool")
    parser.add_argument("map", type=Path, help="Input .SC2Map file")
    parser.add_argument("-o", "--out", type=Path, help="Output directory")
    args = parser.parse_args(argv)

    out_dir = args.out or Path("result") / args.map.stem
    try:
        result = analyze_map(args.map, out_dir)
    except Exception as exc:
        print(f"Analysis failed: {exc}", file=sys.stderr)
        return 1

    print(f"Done: {out_dir / 'map.json'}")
    for item in result.get("visual_outputs", []):
        print(f"Image: {out_dir / item}")
    if result.get("warnings"):
        print("Warnings:")
        for warning in result["warnings"]:
            print(f"- {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
