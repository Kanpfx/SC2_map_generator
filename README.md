# SC2_map_generator

一个合并后的 SC2 地图工程：同一项目同时支持地图生成（modifier）和地图解析（analyzer），并且统一由 `main.py` 控制。

## 功能

- `--generate`：基于模板生成新地图。
- `--analyze <地图路径>`：解析已有 `.SC2Map` 并输出结构化报告与可视化。

输出目录固定为：

- 生成结果：`SC2_map_generator/output/generate/`
- 分析结果：`SC2_map_generator/output/analyze/`

## 项目结构

- `main.py`：统一 CLI 入口（模式切换、输出目录路由）。
- `pipeline.py`：地图生成主流程编排。
- `terrain/`：cliff/ramp/高度与通行写入逻辑，含 `template.SC2Map`。
- `minimap_generator.py`：生成 half-grid cliff JSON。
- `object_apply.py`：出生点与资源放置。
- `sc2map_pack.py`：SC2Map 解包与打包。
- `analyzer/`：地图解析子模块（读取 MPQ、解析网格、导出图像与 JSON）。
- `地图修改逻辑.md`：地形写入规则与经验说明。

## 创建流程（--generate）

1. 从 `terrain/template.SC2Map` 解包地图。
2. 生成 72x72 half-grid cliff JSON（核心 64x64 噪声，外圈填充 1 级地面）。
3. 写入 `t3SyncCliffLevel`、`t3HeightMap`、`t3SyncHeightMap`、`t3CellFlags`、`t3Terrain.xml`。
4. 自动添加基础连通坡道（3->2 与 2->1）。
5. 自动放置出生点、矿和气矿。
6. 打包输出到 `output/generate`。

## 分析流程（--analyze）

1. 读取指定 `.SC2Map`（MPQ）。
2. 解析元信息、地形/通行网格、对象与资源聚类。
3. 输出 `map.json` 与可视化图片（height/cliff/pathing/overview 等）。
4. 结果输出到 `output/analyze/<地图名_时间戳>/`。

## 调用方法

推荐在 `sc2_map` conda 环境下运行：

```powershell
conda run -n sc2_map python -m SC2_map_generator.main --generate
```

```powershell
conda run -n sc2_map python -m SC2_map_generator.main --analyze maps/Ladder/Melee/Empty128.SC2Map
```

也可直接运行脚本：

```powershell
conda run -n sc2_map python -B SC2_map_generator\main.py --generate
```

```powershell
conda run -n sc2_map python -B SC2_map_generator\main.py --analyze maps/Ladder/Melee/Empty128.SC2Map
```

## 关键约定

- half-grid 到 tile-grid 使用 `(2*x-1, 2*y-1)` 锚点映射。
- `t3SyncHeightMap` 需要同步写入高度与 cliff level。
- 分析模式是只读流程，不会修改输入地图。
