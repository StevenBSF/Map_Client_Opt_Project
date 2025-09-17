# 客户端地图加载优化（Quadtree + 精裁 + 视口增量加载）

> 目标：在保证画面还原的前提下，**减少需要加载/解码的像素数量**，降低显存和 IO 压力，并提供随视口移动的**增量加载 + LRU 卸载 + 淡入过渡**的运行时机制。

---

## 1. 目录结构

```
map_client_opt_project/
├── run.sh
├── bin/
│   ├── splitter.py        # 预处理：四叉树 + 紧致裁剪 + 裁剪收益驱动（trim_gain）
│   ├── runtime_check.py   # 运行时：按视口组合并输出 0xRRGGBBAA（可选保存 PNG）
│   ├── runtime_demo.py    # 连续帧演示：视口滑动 + LRU 缓存 + 淡入过渡（可导出序列/GIF）
│   └── bench.py           # 离线性能评测：metrics.csv / summary.json / PNG 图表
├── data/
│   ├── map1.png           # 示例图
│   └── map2.png
├── lib/
│   └── wheels/            # manylinux 轮子（numpy / Pillow），优先离线安装
└── env/                   # （可选）随包提供的 venv，run.sh 会自动激活
```

---

## 2. 快速开始（命令总览）

> 所有命令都通过 `run.sh` 调用；**首次执行**会自动创建 `env/` 并优先从 `lib/wheels/*.whl` 安装依赖。  
> 评测机**完全离线**时，在命令前加环境变量：`OFFLINE_ONLY=1`。

```bash
# 1) 预处理拆分：生成 index.json + tile_*.png
./run.sh split -i ./data/map1.png -o ./data/map1_splits   --fill_threshold 0.85 --trim_gain_split 0.15 --min_size 128 --black_threshold 8

# 2) 运行时组合校验（左下角为原点），输出 0xRRGGBBAA；可保存 PNG 用于人工核对
./run.sh check -i ./data/map1_splits -p 350,250 -s 320,240 --save_png preview.png > out.hex
# 兼容别名（PDF 有处把 check 写成 run）
./run.sh run   -i ./data/map1_splits -p 350,250 -s 320,240 --save_png preview.png > out.hex

# 3) 连续帧 Demo（视口滑动 + LRU 缓存 + 淡入过渡）
./run.sh demo  -i ./data/map1_splits -s 512,384 -n 120 --cache_max_mb 64 --fade_frames 6 --gif --out_dir demo_out

# 4) 离线性能评测（生成 metrics.csv / summary.json / 图表）
./run.sh bench from_index -i ./data/map1_splits -o ./bench/map1_rt   --vp 512,384 --frames 120 --cache_max_mb 64 --fade_frames 6

# （可选）从原始 PNG 一键拆分并评测（会先 split 再评测）
./run.sh bench from_png -i ./data/map1.png -o ./bench/map1_full   --min_size 128 --fill_threshold 0.85 --trim_gain_split 0.15 --black_threshold 8   --vp 512,384 --frames 120 --cache_max_mb 64 --fade_frames 6
```

**输出格式（硬性指标）**  
- `check/run` 输出为 **32 位**无符号整数的十六进制 **`0xRRGGBBAA`** 序列（行优先：左→右，上→下）。  
- 视口坐标 `-p x,y` 按**左下角为原点**传入，程序内部会自动换算至图像**左上角**坐标系。

---

## 3. 拆分策略（与题目导向对齐）

- 先做**四叉树递归**；叶节点不足够“稠密”则继续细分。
- 对叶节点做**紧致外接矩形**（tight crop），移除透明或近黑（`<= black_threshold`）的空像素边框；**全空区域跳过**不生成切片。
- **裁剪收益驱动（trim_gain）**：只有当“精裁后的像素面积 / 原区域面积”低于阈值（例如 `0.85`）时，才认为这次精裁是划算的，从而**停止继续细分并产出切片**；否则继续细分（避免“裁剪收益不明显”的大 tile）。
- 通过 `--min_size / --fill_threshold / --trim_gain_split / --black_threshold` 在“切片数量 vs 单片像素量”和“加载频次 vs 合成开销”之间取得平衡。

---

## 4. 命令与参数

### 4.1 split
```
./run.sh split -i <input_png> -o <out_dir>
               [--min_size N] [--fill_threshold F] [--black_threshold T]
               [--always_split] [--trim_gain_split G]
```
- `--min_size`（默认 128）：四叉树叶子最小边长。
- `--fill_threshold`（默认 0.85）：区域**非空像素**占比阈值（≥阈值则不再细分）。
- `--black_threshold`（默认 8）：RGB≤T 视为空像素（配合 alpha==0 一起判空）。
- `--trim_gain_split`（默认 0.15）：**精裁收益阈值**，当 `裁剪后面积 / 原面积 < 1 - G` 时，选择产出切片；否则继续细分。
- `--always_split`：忽略阈值，强制细分到 `min_size`。

产出：`index.json`、`tile_*.png`，并在控制台打印基础统计：`{"w":..,"h":..,"tiles":..,"used_pixels":..,"pixel_total":..}`

### 4.2 check / run（别名）
```
./run.sh check -i <index_dir|index.json> -p x,y -s w,h [--save_png out.png]
./run.sh run   -i <index_dir|index.json> -p x,y -s w,h [--save_png out.png]  # 别名
```
- 根据视口 `(x,y,w,h)`（左下角为原点）组合可见切片；
- 控制台输出 **`0xRRGGBBAA`** 序列；若指定 `--save_png` 则同时导出可视化 PNG。

### 4.3 demo（连续帧演示）
```
./run.sh demo -i <index_dir|index.json> -s w,h [-n N] [--cache_max_mb MB] [--fade_frames K] [--gif] [--out_dir DIR]
```
- 视口沿既定路径平滑移动；相交即加载、远离即 LRU 卸载；新进切片按 `--fade_frames` 做淡入。
- 生成帧序列，若 `--gif` 则合成为 GIF。

### 4.4 bench（离线性能评测）
```
# 直接对已拆分资源评测
./run.sh bench from_index -i <index_dir|index.json> -o <out_dir> --vp w,h --frames N --cache_max_mb MB --fade_frames K

# 从原图开始：拆分 + 评测
./run.sh bench from_png -i <input_png> -o <out_dir> --min_size ... --fill_threshold ... --trim_gain_split ... --black_threshold ...
                        --vp w,h --frames N --cache_max_mb MB --fade_frames K
```
产出：
- `metrics.csv`：`frame,loads,evicts,cache_mb,compose_ms`
- `summary.json`：统计汇总（平均、P95、峰值、像素节省比例等）
- 图表：`pixels_bar.png`、`compose_ms.png`、`cache_and_loads.png`（或 `perf_*.png`）

---

## 5. index.json（数据格式）

```jsonc
{
  "source": "map1.png",
  "size": {"w": 2048, "h": 1403},
  "tile_dir": ".",
  "tiles": [
    {"file":"tile_000012.png","x":384,"y":256,"w":128,"h":128},
    ...
  ],
  "params": {
    "min_size": 128,
    "fill_threshold": 0.85,
    "black_threshold": 8,
    "trim_gain_split": 0.15,
    "always_split": false
  }
}
```

---

## 6. 离线运行与依赖（**提交物硬要求**）

- `run.sh` 首次执行会在 `env/` 创建虚拟环境，并**优先**从 `lib/wheels/*.whl` 安装 `numpy` / `Pillow`。  
- **完全离线**时，提前在一台有网机器上：  
  ```bash
  mkdir -p lib/wheels
  pip3 download -d lib/wheels "numpy==1.19.5" "Pillow==8.4.0"
  ```
  将整个项目（含 `lib/wheels/`）打包带到评测机。离线强制：
  ```bash
  OFFLINE_ONLY=1 ./run.sh check -i ./data/map1_splits -p 0,0 -s 256,256 --save_png out.png
  ```
- （可选）直接随包提供 `env/`，评测机不需要安装任何依赖。

> 说明：若评测机系统缺少某些运行库（如 `libjpeg.so.62`），优先使用 manylinux 的 Pillow whl（随包 `lib/wheels/`）；或由管理员补齐：  
> `yum -y install libjpeg-turbo libpng zlib freetype`

---

## 7. 运行时机制（组合 / 触发 / 卸载 / 过渡）

- **组合**：按 `index.json` 做轴对齐矩形求交，仅加载与视口相交的切片；在 CPU 上做 `alpha` 叠加（demo/bench）。
- **触发**：切片与视口首次相交时触发加载与解码。
- **LRU 卸载**：当缓存（`--cache_max_mb`）即将触顶时，逐出远离视口、最近最少使用的切片。
- **过渡**：新进切片在 `--fade_frames` 帧内按帧权重线性淡入，避免“跳变”。

---

## 8. 性能评估（报告所需材料）

- 使用 `bench` 产出：`metrics.csv`、`summary.json`、图表 3 张。  
- 关键指标：
  - **像素规模**：原图总像素 vs. 切片像素总和（静态节省比例）。
  - **合成耗时**：平均 / P95 / 峰值（稳定性）。
  - **加载行为**：每帧加载数 / 缓存占用峰值（内存压力）。
- 示例（把你本次跑出来的数字/图表粘到报告里即可）：  
  - [performance-report.md](./performance-report.md)  
  - [offline-packaging-and-validation.md](./offline-packaging-and-validation.md)

---

## 9. Windows + Docker Desktop（可选）

Windows 的 CMD 里挂载当前目录：
```bat
docker run -it --rm -v %cd%:/work --name test-env centos:7
```
进入容器后：
```bash
cd /work
./run.sh split -i ./data/map1.png -o ./data/map1_splits --fill_threshold 0.85 --trim_gain_split 0.15 --min_size 128 --black_threshold 8
./run.sh check -i ./data/map1_splits -p 350,250 -s 320,240 --save_png preview.png > out.hex
```

> 如遇网络不可达或 DNS 问题，确保本项目**已带 `lib/wheels`**，并使用 `OFFLINE_ONLY=1`。

---

## 10. 故障排查（FAQ）

- **`libjpeg.so.62: cannot open shared object file`**  
  方案 A：确保使用 manylinux 的 Pillow whl（随包 `lib/wheels/`）。  
  方案 B（管理员）：`yum -y install libjpeg-turbo libpng zlib freetype`。

- **`pip install` 尝试联网**  
  加：`OFFLINE_ONLY=1` 强制仅从 `lib/wheels/` 安装；或随包提供 `env/`。

- **输出看起来“黑屏/全透明”**  
  检查 `--black_threshold` 是否过大导致误判空；或检查输入图是否 alpha 为 0。

---

