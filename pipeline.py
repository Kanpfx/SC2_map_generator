from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Dict

from minimap_generator import generate_poisson_image
from objects.melee_setup import ensure_two_player_melee_setup
from objects.object_apply import add_resource_objects_in_place
from sc2map_pack import pack_sc2map, unpack_sc2map
from terrain.cliff_apply import apply_half_grid_in_place
from terrain.ramp_apply import add_basic_connectivity_ramps_in_place


PACKAGE_DIR = Path(__file__).resolve().parent
BASEMAP_JSON = PACKAGE_DIR / "basemap.json"
TEMPLATE_SC2MAP = PACKAGE_DIR / "terrain" / "template.SC2Map"
TEMPLATE68_SC2MAP = PACKAGE_DIR / "terrain" / "template68.SC2Map"
OUTPUT_DIR = PACKAGE_DIR / "output"


def patch_cliff_map(map_path: str | Path, output_dir: str | Path = OUTPUT_DIR) -> Dict[str, object]:
    """Unpack an existing map, rewrite cliff data, and pack it back."""
    map_path = Path(map_path).resolve()
    output_dir = Path(output_dir).resolve()
    if not map_path.is_file():
        raise FileNotFoundError(f"map file not found: {map_path}")
    if not BASEMAP_JSON.is_file():
        raise FileNotFoundError(f"default settings not found: {BASEMAP_JSON}")

    output_dir.mkdir(parents=True, exist_ok=True)
    unpack_dir = _unique_path(output_dir / f"{map_path.stem}_unpacked")
    output_map = _unique_path(output_dir / f"{map_path.stem}_cliff.SC2Map")

    unpack_sc2map(map_path, unpack_dir)
    # Cliff data is the first pass because ramps and objects depend on the new terrain topology.
    summary = apply_half_grid_in_place(unpack_dir, BASEMAP_JSON, verbose=True)
    pack_sc2map(unpack_dir, output_map)

    summary.update(
        {
            "input_map": str(map_path),
            "work_dir": str(unpack_dir),
            "output_map": str(output_map),
        }
    )
    return summary


def generate_map(output_dir: str | Path = OUTPUT_DIR) -> Dict[str, object]:
    """Generate a fresh map from the template map and the procedural half-grid JSON."""
    output_dir = Path(output_dir).resolve()
    if not TEMPLATE68_SC2MAP.is_file():
        raise FileNotFoundError(f"template map not found: {TEMPLATE68_SC2MAP}")

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_dir = _unique_path(output_dir / f"work_{stamp}")
    session_dir.mkdir(parents=True, exist_ok=False)
    cliff_json_path = Path(
        generate_poisson_image(
            area_size=32,
            output_size=44,
            min_distance=10,
            output_dir=session_dir,
        )
    ).resolve()
    unpack_dir = session_dir / "unpacked"
    output_map = _unique_path(output_dir / f"map_{stamp}.SC2Map")

    unpack_sc2map(TEMPLATE68_SC2MAP, unpack_dir)
    melee_summary = ensure_two_player_melee_setup(unpack_dir)
    # Apply terrain first, then connect platforms, then place starts/resources on the final footprint.
    summary = apply_half_grid_in_place(unpack_dir, cliff_json_path, verbose=True)
    summary.update(melee_summary)
    ramp_summary = add_basic_connectivity_ramps_in_place(unpack_dir, verbose=True)
    summary.update(ramp_summary)
    object_summary = add_resource_objects_in_place(unpack_dir, verbose=True)
    summary.update(object_summary)
    pack_sc2map(unpack_dir, output_map)

    summary.update(
        {
            "template_map": str(TEMPLATE68_SC2MAP),
            "generated_json": cliff_json_path.name,
            "work_dir": str(unpack_dir),
            "output_map": str(output_map),
        }
    )
    return summary


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    for index in range(1, 1000):
        candidate = parent / f"{stem}_{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"cannot find available output path near: {path}")
