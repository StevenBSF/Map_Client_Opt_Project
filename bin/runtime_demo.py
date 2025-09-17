#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
连续帧 Demo：动态触发 / LRU 卸载 / 渐入过渡
- 输入：index.json 或资源目录（含 index.json 和切片 PNG）
- 输出：逐帧 PNG、metrics.csv（loads/evicts/compose_ms/cache_mb 等），可选 GIF
用法示例：
  ./run.sh demo -i ./data/map1_splits -s 512,384 -n 60 --cache_max_mb 64 --fade_frames 6 --gif --out_dir ./demo_out
"""
import argparse, os, json, time, math
from collections import OrderedDict
from PIL import Image
import numpy as np

def load_index(resource_dir):
    index_path = resource_dir
    if os.path.isdir(resource_dir):
        index_path = os.path.join(resource_dir, "index.json")
    meta = json.load(open(index_path, "r", encoding="utf-8"))
    base_dir = os.path.dirname(index_path)
    return meta, base_dir

# ---------- LRU Cache for tiles (by PNG file) ----------
class TileCache:
    def __init__(self, max_bytes):
        self.max_bytes = int(max_bytes)
        self.cache = OrderedDict()  # key: file -> dict(img, bytes, loaded_frame)
        self.total_bytes = 0

    @staticmethod
    def _estimate_bytes(img):
        # RGBA, 4 bytes per pixel estimate (decompressed in memory)
        w, h = img.size
        return w * h * 4

    def get(self, key):
        if key in self.cache:
            self.cache.move_to_end(key)  # mark as recently used
            return self.cache[key]["img"]
        return None

    def put(self, key, img, loaded_frame):
        size_bytes = self._estimate_bytes(img)
        if key in self.cache:
            old = self.cache.pop(key)
            self.total_bytes -= old["bytes"]

        self.cache[key] = {"img": img, "bytes": size_bytes, "loaded_frame": loaded_frame}
        self.total_bytes += size_bytes
        self.cache.move_to_end(key)

    def loaded_frame(self, key, default=-10**9):
        if key not in self.cache:
            return default
        return self.cache[key]["loaded_frame"]

    def evict_until_fit(self, keep_keys=set()):
        evicted = 0
        while self.total_bytes > self.max_bytes and self.cache:
            k, v = next(iter(self.cache.items()))  # oldest
            if k in keep_keys:
                # Move this to end and skip; try next
                self.cache.move_to_end(k)
                # If all entries are keepers, break to avoid infinite loop
                if all(k in keep_keys for k in self.cache.keys()):
                    break
                continue
            self.total_bytes -= v["bytes"]
            self.cache.popitem(last=False)
            evicted += 1
        return evicted

    def stats(self):
        return {"items": len(self.cache), "mb": self.total_bytes / (1024*1024)}

# ---------- Utility ----------
def aabb_intersect(ax, ay, aw, ah, bx, by, bw, bh):
    return not (ax+aw <= bx or bx+bw <= ax or ay+ah <= by or by+bh <= ay)

def clamp(v, lo, hi):
    return max(lo, min(hi, v))

def compose_frame(meta, base_dir, viewport, cache, frame_idx, fade_frames, needed_tiles_out):
    vx, vy, vw, vh = viewport
    W = meta["size"]["w"]; H = meta["size"]["h"]
    ty = H - vy - vh  # bottom-left -> top-left

    vx = clamp(vx, 0, max(0, W-1)); ty = clamp(ty, 0, max(0, H-1))
    vw = clamp(vw, 1, max(1, W - vx)); vh = clamp(vh, 1, max(1, H - ty))

    canvas = Image.new("RGBA", (vw, vh), (0,0,0,0))

    loads = 0
    for t in meta["tiles"]:
        x,y,w,h = t["x"], t["y"], t["w"], t["h"]
        if not aabb_intersect(x,y,w,h, vx,ty,vw,vh):
            continue

        key = t["file"]
        needed_tiles_out.add(key)

        tile_img = cache.get(key)
        if tile_img is None:
            # load from disk
            tile_img = Image.open(os.path.join(base_dir, key)).convert("RGBA")
            cache.put(key, tile_img, frame_idx)
            loads += 1

        # Overlap region
        ox0 = max(x, vx); oy0 = max(y, ty)
        ox1 = min(x+w, vx+vw); oy1 = min(y+h, ty+vh)
        if ox1<=ox0 or oy1<=oy0:
            continue

        # Crop regions（tile 子区与画布位置）
        tile_crop = tile_img.crop((ox0 - x, oy0 - y, ox1 - x, oy1 - y))

        # Fade-in transition for newly loaded tiles
        if fade_frames > 1:
            loaded_at = cache.loaded_frame(key, default=frame_idx)
            age = frame_idx - loaded_at + 1
            weight = min(1.0, max(0.0, age / float(fade_frames)))
            if weight < 0.999:
                r,g,b,a = tile_crop.split()
                a = a.point(lambda p: int(p * weight))
                tile_crop = Image.merge("RGBA", (r,g,b,a))

        canvas_pos = (ox0 - vx, oy0 - ty)
        canvas.alpha_composite(tile_crop, dest=canvas_pos)

    return canvas, loads

def default_path(meta, vw, vh, frames, mode="hscan"):
    """简单的扫描路径：水平扫描 + 轻微正弦竖向摆动"""
    W = meta["size"]["w"]; H = meta["size"]["h"]
    for i in range(frames):
        # x from 0 -> W - vw
        x = int((W - vw) * i / max(1, frames-1))
        # y sway between [0, H - vh]
        base = (H - vh) * 0.3
        amp  = (H - vh) * 0.2
        y = int(base + amp * (0.5 + 0.5 * math.sin(2*math.pi * i / max(8, frames/6))))
        yield (x, y, vw, vh)

def main():
    ap = argparse.ArgumentParser(description="动态触发/卸载/过渡 Demo：连续帧合成 + LRU 缓存 + 渐入过渡")
    ap.add_argument("-i","--resource", required=True, help="resource dir or index.json path")
    ap.add_argument("-s","--size", required=True, help="viewport size: w,h")
    ap.add_argument("-n","--frames", type=int, default=60, help="number of frames")
    ap.add_argument("--cache_max_mb", type=float, default=64.0, help="LRU 最大占用（MB，按解码后RGBA估算）")
    ap.add_argument("--fade_frames", type=int, default=6, help="新切片淡入帧数")
    ap.add_argument("--out_dir", default="./demo_out", help="输出目录（帧图 + 指标CSV + 可选GIF）")
    ap.add_argument("--gif", action="store_true", help="额外导出 demo.gif")
    args = ap.parse_args()

    meta, base_dir = load_index(args.resource)
    vw, vh = [int(x) for x in args.size.split(",")]
    frames = int(args.frames)
    out_dir = args.out_dir
    os.makedirs(out_dir, exist_ok=True)

    cache = TileCache(max_bytes=int(args.cache_max_mb * 1024 * 1024))

    # Metrics CSV header
    csv_path = os.path.join(out_dir, "metrics.csv")
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("frame,vx,vy,vw,vh,loads,evicts,cache_items,cache_mb,compose_ms\n")

    frames_list = []

    for fi, (vx, vy, _, _) in enumerate(default_path(meta, vw, vh, frames)):
        t0 = time.perf_counter()
        needed = set()
        img, loads = compose_frame(meta, base_dir, (vx,vy,vw,vh), cache, fi, args.fade_frames, needed)
        # Evict after composing; try not to evict tiles needed this frame first
        evicts = cache.evict_until_fit(keep_keys=needed)
        t1 = time.perf_counter()

        # Save frame
        out_png = os.path.join(out_dir, f"frame_{fi:04d}.png")
        img.save(out_png, "PNG")
        frames_list.append(out_png)

        # Write metrics
        st = cache.stats()
        with open(csv_path, "a", encoding="utf-8") as f:
            f.write(f"{fi},{vx},{vy},{vw},{vh},{loads},{evicts},{st['items']},{st['mb']:.2f},{(t1-t0)*1000:.2f}\n")

    # Optional GIF
    if args.gif and frames_list:
        imgs = [Image.open(p).convert("P") for p in frames_list]
        gif_path = os.path.join(out_dir, "demo.gif")
        imgs[0].save(gif_path, save_all=True, append_images=imgs[1:], duration=66, loop=0, optimize=False)

    # Summary
    print(json.dumps({
        "frames": frames,
        "out_dir": os.path.abspath(out_dir),
        "metrics": os.path.abspath(csv_path),
        "gif": os.path.abspath(os.path.join(out_dir, "demo.gif")) if args.gif else None
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()
