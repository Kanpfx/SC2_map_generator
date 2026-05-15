import numpy as np
import json
from datetime import datetime
from pathlib import Path


PLATFORM_TEMPLATE_7 = np.array([
    [0, 1, 1, 1, 1, 1, 0],
    [1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1],
    [0, 1, 1, 1, 1, 1, 0],
], dtype=bool)
PLATFORM_TEMPLATE_11 = np.array([
    [0, 0, 1, 1, 1, 1, 1, 1, 1, 0, 0],
    [0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    [0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0],
    [0, 0, 1, 1, 1, 1, 1, 1, 1, 0, 0]
], dtype=bool)


def _poisson_disk_centrosymmetric(size, min_dist, rng, seeds=None, seed_min_dist=None):
    """Generate centrosymmetric Poisson disk samples in [0, size-1]^2 integer grid.

    If *seeds* is provided those points are placed first (as centrosymmetric
    pairs) and other points keep at least *seed_min_dist* from them (defaults
    to *min_dist*). The disk then fills the remaining space around them.
    """
    if seed_min_dist is None:
        seed_min_dist = min_dist
    cell_size = max(1, int(min(min_dist, seed_min_dist) / np.sqrt(2)))
    grid_w = (size + cell_size - 1) // cell_size
    grid_h = (size + cell_size - 1) // cell_size
    grid = np.full((grid_h, grid_w), -1, dtype=np.int32)

    points = []
    active = []
    num_seeds = 0

    def _is_valid(x, y):
        if not (0 <= x < size and 0 <= y < size):
            return False
        gx, gy = x // cell_size, y // cell_size
        for gy2 in range(max(0, gy - 2), min(grid_h, gy + 3)):
            for gx2 in range(max(0, gx - 2), min(grid_w, gx + 3)):
                idx = grid[gy2, gx2]
                if idx >= 0:
                    px, py = points[idx]
                    limit = seed_min_dist if idx < num_seeds else min_dist
                    if (x - px) ** 2 + (y - py) ** 2 < limit ** 2:
                        return False
        return True

    def _add_point(x, y):
        idx = len(points)
        points.append((x, y))
        active.append(idx)
        grid[y // cell_size, x // cell_size] = idx

    if seeds:
        for sx, sy in seeds:
            if _is_valid(sx, sy):
                _add_point(sx, sy)
        num_seeds = len(points)
    else:
        x0 = rng.integers(0, size)
        y0 = rng.integers(0, size)
        _add_point(x0, y0)
        mx0 = size - 1 - x0
        my0 = size - 1 - y0
        if (mx0 != x0 or my0 != y0) and _is_valid(mx0, my0):
            _add_point(mx0, my0)

    while active:
        i = rng.integers(0, len(active))
        px, py = points[active[i]]
        found = False

        for _ in range(30):
            angle = rng.uniform(0, 2 * np.pi)
            dist = rng.uniform(min_dist, 2 * min_dist)
            nx = int(round(px + np.cos(angle) * dist))
            ny = int(round(py + np.sin(angle) * dist))

            if not _is_valid(nx, ny):
                continue

            mx = size - 1 - nx
            my = size - 1 - ny

            if mx == nx and my == ny:
                _add_point(nx, ny)
                found = True
                break

            if (nx - mx) ** 2 + (ny - my) ** 2 < min_dist ** 2:
                continue

            if _is_valid(mx, my):
                _add_point(nx, ny)
                _add_point(mx, my)
                found = True
                break

        if not found:
            active.pop(i)

    return points


def generate_poisson_image(area_size=32, output_size=44, min_distance=10, output_dir=None, seed=None):
    """Generate half-grid cliff JSON using centrosymmetric Poisson disk sampling.

    Main level-3 platforms at fixed positions seed the Poisson disk and use
    PLATFORM_TEMPLATE_7. A dedicated level-2 under-platform (PLATFORM_TEMPLATE_11)
    sits below each main base. Other samples use PLATFORM_TEMPLATE_7.
    """
    if seed is None:
        seed = int(np.random.default_rng().integers(0, 2**31 - 1))
    rng = np.random.default_rng(seed)

    main_positions = [(1, 1), (30, 30)]
    samples = _poisson_disk_centrosymmetric(area_size, min_distance, rng, seeds=main_positions, seed_min_dist=14)

    minimap = np.ones((output_size, output_size), dtype=np.uint8)
    offset = (output_size - area_size) // 2

    main_indices = {0, 1}
    radius_7 = PLATFORM_TEMPLATE_7.shape[0] // 2

    for i, (sx, sy) in enumerate(samples):
        is_main = i in main_indices
        level = 3 if is_main else 2

        ox = offset + sx
        oy = offset + sy

        for dy in range(-radius_7, radius_7 + 1):
            for dx in range(-radius_7, radius_7 + 1):
                x, y = ox + dx, oy + dy
                if 0 <= x < output_size and 0 <= y < output_size:
                    if PLATFORM_TEMPLATE_7[dy + radius_7, dx + radius_7]:
                        minimap[y, x] = level

    area_center = (area_size - 1) / 2.0
    radius_11 = PLATFORM_TEMPLATE_11.shape[0] // 2
    for i, (sx, sy) in enumerate(samples):
        if i not in main_indices:
            continue
        toward_x = 1 if sx < area_center else -1 if sx > area_center else 0
        toward_y = 1 if sy < area_center else -1 if sy > area_center else 0
        ux = offset + sx + toward_x
        uy = offset + sy + toward_y
        for dy in range(-radius_11, radius_11 + 1):
            for dx in range(-radius_11, radius_11 + 1):
                x, y = ux + dx, uy + dy
                if 0 <= x < output_size and 0 <= y < output_size:
                    if PLATFORM_TEMPLATE_11[dy + radius_11, dx + radius_11]:
                        if minimap[y, x] < 2:
                            minimap[y, x] = 2

    out = {
        "size": int(output_size),
        "base_size": int(area_size),
        "seed": int(seed),
        "cliff_levels": [list(map(int, row)) for row in minimap.tolist()],
    }

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    output_root = Path(output_dir) if output_dir is not None else Path(__file__).resolve().parent
    output_path = output_root / f"poisson_minimap_{ts}.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open('w', encoding='utf-8') as f:
        f.write('{' + '\n')
        f.write(f'  "size": {out["size"]},\n')
        f.write(f'  "base_size": {out["base_size"]},\n')
        f.write(f'  "seed": {out["seed"]},\n')
        f.write('  "cliff_levels": [\n')
        rows = out['cliff_levels']
        for i, row in enumerate(rows):
            comma = ',' if i < len(rows) - 1 else ''
            f.write('    ' + json.dumps(row, ensure_ascii=False) + comma + '\n')
        f.write('  ]\n')
        f.write('}\n')

    return str(output_path)
