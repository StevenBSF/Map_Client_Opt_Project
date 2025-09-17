#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse, os, json
from PIL import Image
import numpy as np

def is_empty_mask(arr, black_threshold=8):
    """
    判空：
      - alpha == 0 视为空
      - 近黑像素 (R,G,B <= black_threshold) 视为空（用于黑色镂空/遮罩）
    """
    a = arr[..., 3]
    rgb = arr[..., :3]
    near_black = (rgb <= black_threshold).all(axis=-1)
    return (a == 0) | near_black

def tight_bbox(empty_mask):
    """
    输入：empty_mask=True 表示“空”
    输出：非空区域的紧致外接矩形 (xmin, ymin, xmax, ymax)（右下角开区间）
    """
    nz = (~empty_mask).nonzero()
    if len(nz[0]) == 0:
        return None
    ymin, ymax = nz[0].min(), nz[0].max()
    xmin, xmax = nz[1].min(), nz[1].max()
    return (int(xmin), int(ymin), int(xmax) + 1, int(ymax) + 1)

def quadtree_split(img, x0, y0, w, h,
                   min_size, fill_threshold, trim_gain_split,
                   tiles, black_threshold,
                   always_split=False):
    """
    递归四叉树切分（自适应“裁剪收益”）：
      - 若 always_split=True：仅按尺寸 (<=min_size) 收敛；
      - 否则：当区域“非空占比”高但紧致裁剪后仍能去掉明显空洞（trim_gain>=阈值），继续细分；
              当裁剪收益不明显时停止为叶子，直接生成切片。
    返回：
      - None：全空
      - dict{"save": (tile_name, PIL.Image)}：一个待保存的切片
      - list[dict or list...]：子树聚合结果
    """
    region = img.crop((x0, y0, x0 + w, y0 + h))
    arr = np.array(region, dtype=np.uint8)

    mask_empty = is_empty_mask(arr, black_threshold=black_threshold)
    empty_ratio = float(mask_empty.mean())
    if empty_ratio >= 0.999:
        return None  # 全空

    # 计算紧致裁剪 bbox 及“裁剪收益”
    bb = tight_bbox(mask_empty)
    if bb is None:
        return None
    tx0, ty0, tx1, ty1 = bb
    trimmed_w = tx1 - tx0
    trimmed_h = ty1 - ty0
    region_area = w * h
    trimmed_area = max(1, trimmed_w * trimmed_h)
    trim_gain = 1.0 - (trimmed_area / float(region_area))  # 一次 tight crop 能裁掉的比例

    dense_ratio = 1.0 - empty_ratio

    # —— 叶子判定 —— #
    if always_split:
        should_leaf = (w <= min_size and h <= min_size)
    else:
        should_leaf = (w <= min_size and h <= min_size) or \
                      ((dense_ratio >= fill_threshold) and (trim_gain < trim_gain_split))

    if should_leaf:
        trimmed = region.crop((tx0, ty0, tx1, ty1))
        tile_name = f"tile_{len(tiles):06d}.png"
        tiles.append({
            "file": tile_name,
            "x": int(x0 + tx0),
            "y": int(y0 + ty0),
            "w": int(trimmed_w),
            "h": int(trimmed_h)
        })
        return {"save": (tile_name, trimmed)}

    # —— 否则继续四分 —— #
    half_w = w // 2
    half_h = h // 2
    ops = []
    for dy in [0, half_h]:
        for dx in [0, half_w]:
            ww = half_w if dx == 0 else w - half_w
            hh = half_h if dy == 0 else h - half_h
            if ww <= 0 or hh <= 0:
                continue
            r = quadtree_split(
                img, x0 + dx, y0 + dy, ww, hh,
                min_size, fill_threshold, trim_gain_split,
                tiles, black_threshold,
                always_split=always_split
            )
            if r is None:
                continue
            if isinstance(r, dict):
                ops.append(r)
            elif isinstance(r, list):
                ops.extend(r)
    return ops

def process(input_map_path, out_dir,
            min_size=128, fill_threshold=0.85, black_threshold=8,
            trim_gain_split=0.15, always_split=False):
    os.makedirs(out_dir, exist_ok=True)
    img = Image.open(input_map_path).convert("RGBA")
    W, H = img.size
    tiles = []
    pending_saves = []

    # 初始四叉树
    res = quadtree_split(
        img, 0, 0, W, H,
        min_size, fill_threshold, trim_gain_split,
        tiles, black_threshold,
        always_split=always_split
    )

    # 收集所有 "save" 操作
    def collect(r):
        if r is None:
            return
        if isinstance(r, dict) and "save" in r:
            pending_saves.append(r["save"])
        elif isinstance(r, list):
            for x in r:
                collect(x)
    collect(res)

    # 保存切片
    for tile_name, im in pending_saves:
        im.save(os.path.join(out_dir, tile_name), "PNG", optimize=True)

    # 写索引
    meta = {
        "source": os.path.basename(input_map_path),
        "size": {"w": W, "h": H},
        "tile_dir": ".",
        "tiles": tiles,
        "params": {
            "min_size": min_size,
            "fill_threshold": fill_threshold,
            "black_threshold": black_threshold,
            "trim_gain_split": trim_gain_split,
            "always_split": always_split
        }
    }
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # 统计信息
    pixel_total = W * H
    used_pixels = sum(t["w"] * t["h"] for t in tiles)
    return {
        "w": W, "h": H, "tiles": len(tiles),
        "used_pixels": used_pixels, "pixel_total": pixel_total
    }

def main():
    ap = argparse.ArgumentParser(description="Quadtree sparse tiler with adaptive trim-gain splitting")
    ap.add_argument("-i", "--input", required=True, help="input map path (.png)")
    ap.add_argument("-o", "--out", required=True, help="output dir for tiles & index.json")
    ap.add_argument("--min_size", type=int, default=128, help="minimum leaf size (pixels)")
    ap.add_argument("--fill_threshold", type=float, default=0.85,
                    help="non-empty ratio to stop splitting (0~1); higher -> more tiles")
    ap.add_argument("--black_threshold", type=int, default=8,
                    help="RGB <= threshold is treated as empty (near-black)")
    ap.add_argument("--trim_gain_split", type=float, default=0.15,
                    help="if tight-cropping removes >= this ratio of area, keep splitting")
    ap.add_argument("--always_split", action="store_true",
                    help="ignore density; keep splitting until min_size")
    args = ap.parse_args()

    stats = process(
        args.input, args.out,
        args.min_size, args.fill_threshold, args.black_threshold,
        args.trim_gain_split, always_split=args.always_split
    )
    print(json.dumps(stats))

if __name__ == "__main__":
    main()
