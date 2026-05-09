from __future__ import annotations

import ctypes
import os
import re
import stat
import struct
from pathlib import Path
from typing import Dict, List, Tuple


CLIF_UNIT = 64
SYNC_HEIGHT_UNIT = 256
DEFAULT_CLIFF_STEP = 2.0


def read_grid_header(path: Path, magic: bytes) -> Tuple[bytearray, int, int, int]:
    data = bytearray(path.read_bytes())
    if len(data) < 32 or bytes(data[:4]) != magic:
        raise ValueError(f"{path} is not a supported {magic.decode()} grid")
    if magic == b"LFCT":
        width, height = struct.unpack_from("<II", data, 24)
    else:
        width, height = struct.unpack_from("<II", data, 8)
    return data, int(width), int(height), 32


def read_terrain_quant(path: Path) -> Tuple[float, float, float]:
    if not path.exists():
        return 8.0, 1.0, 1.525902e-4
    text = path.read_text(encoding="utf-8", errors="ignore")
    return (
        float_attr(text, "standardHeight", 8.0),
        float_attr(text, "quantizeBias", 1.0),
        float_attr(text, "quantizeScale", 1.525902e-4),
    )


def float_attr(text: str, name: str, default: float) -> float:
    match = re.search(rf'{name}="([^"]+)"', text)
    if not match:
        return default
    try:
        return float(match.group(1))
    except ValueError:
        return default


def height_for_level(level: int, standard_height: float) -> float:
    if level <= 0:
        return 0.0
    return standard_height + (level - 1) * DEFAULT_CLIFF_STEP


def height_to_quant(height: float, standard_height: float, bias: float, scale: float) -> int:
    return int((height - standard_height + bias) / scale)


def remove_stale_render_cache(out_dir: Path) -> Dict[str, object]:
    removed: List[str] = []
    stale_names = ("t3VertCol",)
    for name in stale_names:
        path = out_dir / name
        if path.exists():
            make_writable(path)
            try:
                path.unlink()
                removed.append(name)
            except PermissionError:
                pass

    listfile = out_dir / "(listfile)"
    if listfile.exists():
        remove_set = {name.lower() for name in stale_names}
        lines = [
            line
            for line in listfile.read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.strip().replace("\\", "/").lower() not in remove_set
        ]
        listfile.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return {"removed_stale_render_cache": removed}


def make_writable(path: Path) -> None:
    try:
        if os.name == "nt":
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x80)
        os.chmod(path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
    except Exception:
        pass
