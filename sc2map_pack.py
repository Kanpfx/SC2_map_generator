#!/usr/bin/env python3
"""Simple SC2Map unpack/pack script.

Requires mpyq for unpacking:
  conda run -n sc2_map python modify/sc2map_pack.py unpack input.SC2Map out_dir
  conda run -n sc2_map python modify/sc2map_pack.py pack out_dir output.SC2Map

Packing writes a small MPQ v0 archive and uses zlib compression when it helps.
"""

from __future__ import annotations

import argparse
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

try:
    import mpyq
except ImportError as exc:
    raise SystemExit("mpyq is required. Run with: conda run -n sc2_map python modify/sc2map_pack.py ...") from exc


EMPTY = 0xFFFFFFFF
MPQ_FILE_EXISTS = 0x80000000
MPQ_FILE_SINGLE_UNIT = 0x01000000
MPQ_FILE_COMPRESS = 0x00000200
HASH_TABLE_KEY = 0xC3AF3770
BLOCK_TABLE_KEY = 0xEC83B3A3


def build_crypt_table() -> list[int]:
    seed = 0x00100001
    table = [0] * 0x500
    for i in range(0x100):
        for j in range(5):
            seed = (seed * 125 + 3) % 0x2AAAAB
            high = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            table[j * 0x100 + i] = high | (seed & 0xFFFF)
    return table


CRYPT = build_crypt_table()


def clean_name(name: str | bytes) -> str:
    if isinstance(name, bytes):
        name = name.decode("utf-8", "replace")
    return name.replace("\\", "/").strip("/")


def mpq_hash(name: str, hash_type: int) -> int:
    seed1, seed2 = 0x7FED7FED, 0xEEEEEEEE
    for ch in clean_name(name).upper().replace("/", "\\"):
        seed1 = (CRYPT[(hash_type << 8) + ord(ch)] ^ (seed1 + seed2)) & 0xFFFFFFFF
        seed2 = (ord(ch) + seed1 + seed2 + ((seed2 << 5) + 3)) & 0xFFFFFFFF
    return seed1


def mpq_encrypt(data: bytes, key: int) -> bytes:
    seed1, seed2 = key & 0xFFFFFFFF, 0xEEEEEEEE
    out = bytearray()
    for i in range(0, len(data), 4):
        seed2 = (seed2 + CRYPT[0x400 + (seed1 & 0xFF)]) & 0xFFFFFFFF
        plain = int.from_bytes(data[i : i + 4].ljust(4, b"\0"), "little")
        cipher = plain ^ ((seed1 + seed2) & 0xFFFFFFFF)
        seed1 = (((~seed1 << 21) + 0x11111111) | (seed1 >> 11)) & 0xFFFFFFFF
        seed2 = (plain + seed2 + (seed2 << 5) + 3) & 0xFFFFFFFF
        out += cipher.to_bytes(4, "little")
    return bytes(out[: len(data)])


def next_pow2(n: int) -> int:
    value = 1
    while value < n:
        value <<= 1
    return value


@dataclass(frozen=True)
class PackedFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class StoredFile:
    name: str
    raw_size: int
    stored_data: bytes
    flags: int


def unpack_sc2map(map_path: str | Path, out_dir: str | Path) -> None:
    """Unpack a .SC2Map file to out_dir."""
    archive = mpyq.MPQArchive(str(map_path))
    entries = sorted((clean_name(name), name) for name in archive.files)
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)

    for name, raw_name in entries:
        if name == "(listfile)":
            continue
        target = root / Path(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read_file(raw_name) or b"")


def collect_files(root: Path) -> list[PackedFile]:
    files = [
        PackedFile(clean_name(path.relative_to(root).as_posix()), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file() and clean_name(path.relative_to(root).as_posix()) != "(listfile)"
    ]
    listfile = "\n".join([item.name for item in files] + ["(listfile)"]) + "\n"
    return files + [PackedFile("(listfile)", listfile.encode("utf-8"))]


def pack_sc2map(src_dir: str | Path, out_path: str | Path) -> None:
    """Pack a directory into a simple .SC2Map MPQ archive."""
    files = [_prepare_file(item) for item in collect_files(Path(src_dir))]
    hash_count = next_pow2(max(4, len(files) * 2))
    data_offset = 32

    payload = bytearray()
    block_rows: list[tuple[int, int, int, int]] = []
    for item in files:
        block_rows.append((data_offset + len(payload), len(item.stored_data), item.raw_size, item.flags))
        payload += item.stored_data

    hash_rows = [(EMPTY, EMPTY, 0xFFFF, 0xFFFF, EMPTY) for _ in range(hash_count)]
    for block_index, item in enumerate(files):
        slot = mpq_hash(item.name, 0) % hash_count
        while hash_rows[slot][4] != EMPTY:
            slot = (slot + 1) % hash_count
        hash_rows[slot] = (mpq_hash(item.name, 1), mpq_hash(item.name, 2), 0, 0, block_index)

    hash_offset = data_offset + len(payload)
    block_offset = hash_offset + hash_count * 16
    archive_size = block_offset + len(block_rows) * 16
    header = struct.pack("<4sI I H H I I I I", b"MPQ\x1a", 32, archive_size, 0, 3, hash_offset, block_offset, hash_count, len(block_rows))
    hash_table = b"".join(struct.pack("<IIHHI", *row) for row in hash_rows)
    block_table = b"".join(struct.pack("<IIII", *row) for row in block_rows)

    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(header + payload + mpq_encrypt(hash_table, HASH_TABLE_KEY) + mpq_encrypt(block_table, BLOCK_TABLE_KEY))


def _prepare_file(item: PackedFile) -> StoredFile:
    flags = MPQ_FILE_EXISTS | MPQ_FILE_SINGLE_UNIT
    if item.data:
        compressed = b"\x02" + zlib.compress(item.data, level=9)
        if len(compressed) < len(item.data):
            return StoredFile(item.name, len(item.data), compressed, flags | MPQ_FILE_COMPRESS)
    return StoredFile(item.name, len(item.data), item.data, flags)


# Backward-compatible aliases for direct imports.
unpack_map = unpack_sc2map
pack_map = pack_sc2map


def main() -> None:
    parser = argparse.ArgumentParser(description="Unpack or pack SC2Map MPQ files")
    sub = parser.add_subparsers(dest="command", required=True)

    unpack = sub.add_parser("unpack")
    unpack.add_argument("map_path")
    unpack.add_argument("out_dir")

    pack = sub.add_parser("pack")
    pack.add_argument("src_dir")
    pack.add_argument("out_path")

    args = parser.parse_args()
    if args.command == "unpack":
        unpack_sc2map(args.map_path, args.out_dir)
    else:
        pack_sc2map(args.src_dir, args.out_path)


if __name__ == "__main__":
    main()
