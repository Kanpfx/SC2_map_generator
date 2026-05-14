import numpy as np
from PIL import Image
import json
from datetime import datetime
import argparse
from pathlib import Path


def rand01(seed_value):
    return np.random.default_rng(seed_value & 0xFFFFFFFF).random()


def perlin_noise_2d(width, height, scale=50, octaves=4, persistence=0.5, lacunarity=2.0, seed=0):
    noise_map = np.zeros((height, width))
    amplitude = 1.0
    frequency = 1.0
    max_value = 0.0

    for _ in range(octaves):
        for y in range(height):
            for x in range(width):
                sample_x = (x / scale) * frequency
                sample_y = (y / scale) * frequency
                xi = int(sample_x)
                yi = int(sample_y)
                xf = sample_x - xi
                yf = sample_y - yi
                u = xf * xf * (3.0 - 2.0 * xf)
                v = yf * yf * (3.0 - 2.0 * yf)

                n00 = rand01((xi * 73856093) ^ (yi * 19349663) ^ seed)
                n10 = rand01(((xi + 1) * 73856093) ^ (yi * 19349663) ^ seed)
                n01 = rand01((xi * 73856093) ^ ((yi + 1) * 19349663) ^ seed)
                n11 = rand01(((xi + 1) * 73856093) ^ ((yi + 1) * 19349663) ^ seed)

                nx0 = n00 * (1 - u) + n10 * u
                nx1 = n01 * (1 - u) + n11 * u
                noise_value = nx0 * (1 - v) + nx1 * v
                noise_map[y, x] += amplitude * noise_value

        max_value += amplitude
        amplitude *= persistence
        frequency *= lacunarity

    noise_map = noise_map / max_value
    noise_map = np.clip(noise_map, 0, 1)

    return noise_map


def extract_components(mask):
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    components = []
    label = 0

    for y in range(height):
        for x in range(width):
            if not mask[y, x] or labels[y, x] != 0:
                continue
            label += 1
            stack = [(y, x)]
            labels[y, x] = label
            pixels = []

            while stack:
                cy, cx = stack.pop()
                pixels.append((cy, cx))
                for ny in range(max(0, cy - 1), min(height, cy + 2)):
                    for nx in range(max(0, cx - 1), min(width, cx + 2)):
                        if mask[ny, nx] and labels[ny, nx] == 0:
                            labels[ny, nx] = label
                            stack.append((ny, nx))

            components.append(np.array(pixels, dtype=np.int32))

    return components


def noise_to_minimap(noise_array):
    height, width = noise_array.shape
    # Peaks define the main high-ground anchors; the rest of the map is filled back to level 1.
    threshold = np.quantile(noise_array, 0.9)
    padded = np.pad(noise_array, 1, mode='constant', constant_values=-np.inf)
    neighborhood_max = noise_array
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            neighborhood_max = np.maximum(neighborhood_max, padded[1 + dy:1 + dy + height, 1 + dx:1 + dx + width])

    peak_mask = (noise_array >= threshold) & (noise_array >= neighborhood_max)
    if not peak_mask.any():
        peak_mask.flat[int(noise_array.argmax())] = True

    components = extract_components(peak_mask)
    minimap = np.ones((height, width), dtype=np.uint8)
    if not components:
        return minimap

    centroids = np.array([p.mean(axis=0) for p in components], dtype=np.float32)
    corners = np.array([[0, 0], [0, width - 1], [height - 1, 0], [height - 1, width - 1]], dtype=np.float32)
    corner_index = int(np.argmin([np.min(np.linalg.norm(corners - c, axis=1)) for c in centroids]))
    
    # Keep the main spawn peak and its mirrored partner stable so the layout stays symmetric.
    mirrored = np.array([[height - 1 - c[0], width - 1 - c[1]] for c in centroids], dtype=np.float32)
    mirrored_index = int(np.argmin(np.linalg.norm(centroids - mirrored[corner_index], axis=1)))
    if mirrored_index == corner_index and len(components) > 1:
        dists = np.linalg.norm(centroids - mirrored[corner_index], axis=1)
        dists[corner_index] = np.inf
        mirrored_index = int(np.argmin(dists))

    template = np.array([
        [0, 1, 1, 1, 1, 1, 0],
        [1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1],
        [0, 1, 1, 1, 1, 1, 0],
    ], dtype=bool)
    special_template = np.array([
        [0, 0, 1, 1, 1, 1, 1, 0, 0],
        [0, 1, 1, 1, 1, 1, 1, 1, 0],
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [0, 1, 1, 1, 1, 1, 1, 1, 0],
        [0, 0, 1, 1, 1, 1, 1, 0, 0],
    ], dtype=bool)
    
    def stamp(cy, cx, val, is_special=False):
        # The special template reserves a wider spawn buffer so level-3 areas never clip into the border.
        active_template = special_template if is_special else template
        template_radius = active_template.shape[0] // 2
        if active_template.shape[0] != active_template.shape[1] or active_template.shape[0] % 2 == 0:
            raise ValueError("template must be an odd square matrix")
        if is_special:
            # Keep spawn platforms away from the template map's playable/camera edge.
            margin = template_radius + 6
            cy = np.clip(cy, margin, height - margin - 1)
            cx = np.clip(cx, margin, width - margin - 1)
        r = template_radius
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                y, x = cy + dy, cx + dx
                if 0 <= y < height and 0 <= x < width:
                    if active_template[dy + r, dx + r]:
                        minimap[y, x] = val
                    elif is_special:
                        minimap[y, x] = 1

    for idx, pixels in enumerate(components):
        if idx not in (corner_index, mirrored_index):
            cy, cx = np.rint(pixels.mean(axis=0)).astype(int)
            stamp(cy, cx, 2)

    for idx, pixels in enumerate(components):
        if idx in (corner_index, mirrored_index):
            cy, cx = np.rint(pixels.mean(axis=0)).astype(int)
            stamp(cy, cx, 3, is_special=True)

    # Guarantee at least a small level-2 moat around each level-3 spawn platform.
    ensure_level2_buffer_around_level3(minimap, radius=3)
    return minimap


def ensure_level2_buffer_around_level3(minimap, radius=3):
    height, width = minimap.shape
    level3_cells = np.argwhere(minimap == 3)
    for cy, cx in level3_cells:
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                y, x = int(cy + dy), int(cx + dx)
                if 0 <= y < height and 0 <= x < width and minimap[y, x] < 2:
                    minimap[y, x] = 2


def pad_minimap_with_level1(minimap, output_size):
    output_size = int(output_size)
    height, width = minimap.shape
    if output_size == height and output_size == width:
        return minimap
    if output_size < height or output_size < width:
        raise ValueError("output_size must be greater than or equal to the generated minimap size")
    out = np.ones((output_size, output_size), dtype=minimap.dtype)
    top = (output_size - height) // 2
    left = (output_size - width) // 2
    out[top:top + height, left:left + width] = minimap
    return out


def generate_perlin_image(size=512, scale=50, octaves=4, persistence=0.5, lacunarity=2.0, output_dir=None, seed=None, base_size=None):
    """Generate the half-grid cliff JSON used by the rest of the pipeline."""
    if seed is None:
        seed = int(np.random.default_rng().integers(0, 2**31 - 1))
    inner_size = int(base_size) if base_size is not None else int(size)
    noise_array = perlin_noise_2d(inner_size, inner_size, scale, octaves, persistence, lacunarity, int(seed))
    noise_array = (noise_array + np.flipud(np.fliplr(noise_array))) / 2.0
    minimap = noise_to_minimap(noise_array)
    minimap = pad_minimap_with_level1(minimap, int(size))

    out = {
        "size": int(size),
        "base_size": int(inner_size),
        "seed": int(seed),
        "cliff_levels": [list(map(int, row)) for row in minimap.tolist()]
    }

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    output_root = Path(output_dir) if output_dir is not None else Path(__file__).resolve().parent
    output_path = output_root / f"perlin_minimap_{ts}.json"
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


def main():
    parser = argparse.ArgumentParser(description="生成柏林噪声图像")
    parser.add_argument('--size', type=int, default=64, help='图像大小')
    parser.add_argument('--scale', type=float, default=4, help='噪声缩放因子')
    parser.add_argument('--octaves', type=int, default=2, help='八度数')
    parser.add_argument('--persistence', type=float, default=0.3, help='持久度')
    parser.add_argument('--lacunarity', type=float, default=2.0, help='频率倍增系数')
    parser.add_argument('--seed', type=int, default=None, help='随机种子；不传则每次随机')

    args = parser.parse_args()

    generate_perlin_image(
        size=args.size,
        scale=args.scale,
        octaves=args.octaves,
        persistence=args.persistence,
        lacunarity=args.lacunarity,
        seed=args.seed
    )


if __name__ == '__main__':
    main()
