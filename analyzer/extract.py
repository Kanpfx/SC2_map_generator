#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract all files from SC2Map archive to a directory structure."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from analyzer.mpq import MPQArchive


def extract_map(map_path: Path, out_dir: Path) -> int:
    """将 SC2Map 中的所有内部文件解压到指定目录，返回退出码（0 成功）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        mpq = MPQArchive(map_path)
    except Exception as exc:
        print(f"Failed to open MPQ: {exc}")
        return 1

    total = len(mpq.names)
    print(f"Extracting {total} files from {map_path.name}...")
    extracted = 0
    errors = 0

    for name in mpq.names:
        try:
            data = mpq.read_file(name)
            file_path = out_dir / name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(data)
            extracted += 1
            if extracted % 50 == 0:
                print(f"  {extracted}/{total}...")
        except Exception as exc:
            print(f"Error extracting {name}: {exc}")
            errors += 1

    print(f"Done: {extracted} files extracted, {errors} errors")
    print(f"Output: {out_dir}")
    return 0
