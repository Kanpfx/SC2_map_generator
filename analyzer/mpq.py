#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Minimal MPQ reader for the SC2Map analysis pipeline."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


U32 = 0xFFFFFFFF
HASH_TABLE_KEY = 0xC3AF3770
BLOCK_TABLE_KEY = 0xEC83B3A3


def build_crypt_table() -> List[int]:
    """Build the MPQ crypt table used by hashing and decryption."""
    seed = 0x00100001
    table = [0] * 0x500
    for index1 in range(0x100):
        for index2 in range(5):
            seed = (seed * 125 + 3) % 0x2AAAAB
            temp1 = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            temp2 = seed & 0xFFFF
            table[index1 + index2 * 0x100] = (temp1 | temp2) & U32
    return table


CRYPT_TABLE = build_crypt_table()


def mpq_hash(name: str, hash_type: int) -> int:
    """Return the MPQ hash for an internal file name."""
    seed1 = 0x7FED7FED
    seed2 = 0xEEEEEEEE
    for ch in name.upper().replace("/", "\\"):
        c = ord(ch)
        value = CRYPT_TABLE[(hash_type << 8) + c]
        seed1 = (value ^ (seed1 + seed2)) & U32
        seed2 = (c + seed1 + seed2 + ((seed2 << 5) & U32) + 3) & U32
    return seed1


def decrypt_words(data: bytes, key: int) -> bytes:
    """Decrypt MPQ table or sector data."""
    out = bytearray()
    seed = 0xEEEEEEEE
    usable = len(data) - (len(data) % 4)
    for (encoded,) in struct.iter_unpack("<I", data[:usable]):
        seed = (seed + CRYPT_TABLE[0x400 + (key & 0xFF)]) & U32
        value = (encoded ^ (key + seed)) & U32
        key = (((~key & U32) << 21) + 0x11111111 | (key >> 11)) & U32
        seed = (value + seed + ((seed << 5) & U32) + 3) & U32
        out += struct.pack("<I", value)
    out += data[usable:]
    return bytes(out)


def decompress_mpq(data: bytes, expected_size: int) -> bytes:
    """Decompress the zlib-compressed MPQ chunks used by common SC2 maps."""
    if not data or len(data) == expected_size:
        return data
    method = data[0]
    if method == 0x02:
        return zlib.decompress(data[1:])
    raise ValueError(f"Unsupported MPQ compression method: 0x{method:02x}")


@dataclass
class BlockEntry:
    offset: int
    compressed_size: int
    file_size: int
    flags: int


class MPQArchive:
    """Small MPQ reader with hash table, block table, listfile, and zlib support."""

    def __init__(self, path: Path, data: Optional[bytes] = None):
        self.path = path
        self.data = data if data is not None else path.read_bytes()
        self.header_offset = self.data.find(b"MPQ\x1a")
        if self.header_offset < 0:
            raise ValueError("MPQ header not found")

        self._read_header()
        self.hash_table = self._read_hash_table()
        self.block_table = self._read_block_table()
        self.names = self._read_listfile()
        self._find_cache: dict[str, Optional[BlockEntry]] = {}

    def _read_header(self) -> None:
        fields = struct.unpack_from("<4sIIHHIIII", self.data, self.header_offset)
        _, self.header_size, self.archive_size, self.format_version, sector_shift, hash_off, block_off, h_count, b_count = fields
        self.sector_size = 512 << sector_shift
        self.hash_table_offset = hash_off
        self.block_table_offset = block_off
        self.hash_table_entries = h_count
        self.block_table_entries = b_count

    def _read_hash_table(self) -> List[Tuple[int, int, int, int, int]]:
        start = self.header_offset + self.hash_table_offset
        raw = self.data[start : start + self.hash_table_entries * 16]
        return list(struct.iter_unpack("<IIHHI", decrypt_words(raw, HASH_TABLE_KEY)))

    def _read_block_table(self) -> List[BlockEntry]:
        start = self.header_offset + self.block_table_offset
        raw = self.data[start : start + self.block_table_entries * 16]
        return [BlockEntry(*row) for row in struct.iter_unpack("<IIII", decrypt_words(raw, BLOCK_TABLE_KEY))]

    def _find_block(self, name: str) -> Optional[BlockEntry]:
        if name in self._find_cache:
            return self._find_cache[name]

        hash_a = mpq_hash(name, 1)
        hash_b = mpq_hash(name, 2)
        start = mpq_hash(name, 0) % self.hash_table_entries
        found: Optional[BlockEntry] = None

        for i in range(self.hash_table_entries):
            entry = self.hash_table[(start + i) % self.hash_table_entries]
            if entry[4] == U32:
                break
            if entry[0] == hash_a and entry[1] == hash_b and entry[4] < len(self.block_table):
                block = self.block_table[entry[4]]
                if block.flags & 0x80000000:
                    found = block
                    break

        self._find_cache[name] = found
        return found

    def exists(self, name: str) -> bool:
        return self._find_block(name) is not None

    def read_file(self, name: str) -> bytes:
        block = self._find_block(name)
        if block is None:
            raise FileNotFoundError(name)

        raw = self.data[self.header_offset + block.offset : self.header_offset + block.offset + block.compressed_size]
        if block.flags & 0x00010000:
            key = mpq_hash(Path(name).name, 3)
            if block.flags & 0x00020000:
                key = (key + block.offset) ^ block.file_size
            raw = decrypt_words(raw, key)

        if not (block.flags & 0x00000200) or block.compressed_size == block.file_size:
            return raw[: block.file_size]
        if block.flags & 0x01000000:
            return decompress_mpq(raw, block.file_size)[: block.file_size]

        sectors = (block.file_size + self.sector_size - 1) // self.sector_size
        offsets = list(struct.unpack_from(f"<{sectors + 1}I", raw, 0))
        out = bytearray()
        for i in range(sectors):
            chunk = raw[offsets[i] : offsets[i + 1]]
            expected = min(self.sector_size, block.file_size - len(out))
            out += decompress_mpq(chunk, expected)
        return bytes(out[: block.file_size])

    def _read_listfile(self) -> List[str]:
        for name in ("(listfile)", "listfile"):
            try:
                text = self.read_file(name).decode("utf-8", "ignore")
            except Exception:
                continue
            return sorted({line.strip().replace("\\", "/") for line in text.splitlines() if line.strip()})
        return []
