from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from SC2_map_generator.analyzer.analyzer import analyze_map
    from SC2_map_generator.pipeline import generate_map
else:
    from .analyzer.analyzer import analyze_map
    from .pipeline import generate_map


PACKAGE_DIR = Path(__file__).resolve().parent
OUTPUT_ROOT = PACKAGE_DIR / "output"
GENERATE_OUTPUT_DIR = OUTPUT_ROOT / "generate"
ANALYZE_OUTPUT_DIR = OUTPUT_ROOT / "analyze"


def _run_generate() -> int:
    summary = generate_map(output_dir=GENERATE_OUTPUT_DIR)
    print(f"mode: generate")
    print(f"output_root: {GENERATE_OUTPUT_DIR}")
    for key, value in summary.items():
        print(f"{key}: {value}")
    return 0


def _run_analyze(map_path: Path) -> int:
    map_path = map_path.resolve()
    if not map_path.is_file():
        print(f"Analyze failed: map file not found: {map_path}", file=sys.stderr)
        return 1

    ANALYZE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = ANALYZE_OUTPUT_DIR / f"{map_path.stem}_{stamp}"

    try:
        result = analyze_map(map_path, out_dir)
    except Exception as exc:
        print(f"Analyze failed: {exc}", file=sys.stderr)
        return 1

    print("mode: analyze")
    print(f"input_map: {map_path}")
    print(f"report: {out_dir / 'map.json'}")
    for item in result.get("visual_outputs", []):
        print(f"image: {out_dir / item}")
    if result.get("warnings"):
        print("warnings:")
        for warning in result["warnings"]:
            print(f"- {warning}")
    return 0


def main() -> int:
    """Unified project entrypoint for map generation and analysis."""
    parser = argparse.ArgumentParser(description="SC2_map_generator unified CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--generate", action="store_true", help="Generate a new map")
    group.add_argument("--analyze", type=Path, metavar="MAP_PATH", help="Analyze an existing .SC2Map file")
    args = parser.parse_args()

    if args.generate:
        return _run_generate()
    return _run_analyze(args.analyze)


if __name__ == "__main__":
    raise SystemExit(main())
