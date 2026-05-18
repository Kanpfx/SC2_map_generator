from __future__ import annotations

from pathlib import Path
from typing import Dict


PLAYER_SLOT_COUNT_OFFSET = 0x8F
PLAYER2_SLOT_INSERT_OFFSET = 0xAB
POST_PLAYER_DATA_INSERT_OFFSET = 0xF4

PLAYER2_SLOT_INSERT = bytes.fromhex(
    "01 00 00 00 ff ff ff ff 00 00 00 00 00 00 00 00 00 00 00 00 00 00 02"
)
POST_PLAYER_DATA_INSERT = bytes.fromhex("03 00 00 00 00 00 00 00 02")


def ensure_two_player_melee_setup(map_dir: str | Path) -> Dict[str, object]:
    """Patch the template melee player slots to match a two-player ladder map."""
    map_dir = Path(map_dir)
    mapinfo_path = map_dir / "MapInfo"
    strings_path = map_dir / "enUS.SC2Data" / "LocalizedData" / "GameStrings.txt"

    mapinfo_changed = _ensure_mapinfo_player2(mapinfo_path)
    strings_changed = _ensure_gamestring_player_names(strings_path)
    return {
        "melee_player_slots_checked": True,
        "melee_mapinfo_player2_added": mapinfo_changed,
        "melee_gamestrings_player2_added": strings_changed,
    }


def _ensure_mapinfo_player2(path: Path) -> bool:
    data = path.read_bytes()
    if len(data) <= POST_PLAYER_DATA_INSERT_OFFSET or data[:4] != b"IpaM":
        raise ValueError(f"unsupported MapInfo format: {path}")

    slot_count = data[PLAYER_SLOT_COUNT_OFFSET]
    if slot_count == 4:
        return False
    if slot_count != 3:
        raise ValueError(f"unexpected MapInfo player slot count {slot_count}: {path}")

    patched = (
        data[:PLAYER_SLOT_COUNT_OFFSET]
        + b"\x04"
        + data[PLAYER_SLOT_COUNT_OFFSET + 1 : PLAYER2_SLOT_INSERT_OFFSET]
        + PLAYER2_SLOT_INSERT
        + data[PLAYER2_SLOT_INSERT_OFFSET:POST_PLAYER_DATA_INSERT_OFFSET]
        + POST_PLAYER_DATA_INSERT
        + data[POST_PLAYER_DATA_INSERT_OFFSET:-1]
    )
    path.write_bytes(patched)
    return True


def _ensure_gamestring_player_names(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="ignore")
    original = text
    if "MapInfo/Player02/Name=Hostile" in text:
        text = text.replace("MapInfo/Player02/Name=Hostile", "MapInfo/Player02/Name=Player 2", 1)
    if "MapInfo/Player03/Name=" not in text:
        lines = text.splitlines()
        insert_at = len(lines)
        for index, line in enumerate(lines):
            if line.startswith("MapInfo/Player02/Name="):
                insert_at = index + 1
                break
        lines.insert(insert_at, "MapInfo/Player03/Name=Hostile")
        text = "\n".join(lines) + "\n"
    if text != original:
        path.write_text(text, encoding="utf-8")
        return True
    return False
