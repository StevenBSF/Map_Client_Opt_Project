#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bench.py — End-to-end performance benchmark (offline, no matplotlib)
Outputs:
  - metrics.csv, summary.json
  - pixels_bar.png       (Full image vs tile pixels)
  - compose_ms.png       (frame compose time)
  - cache_and_loads.png  (cache MB vs loads)
"""
import argparse, os, json, time
from PIL import Image, ImageDraw, ImageFont

# allow relative imports of project scripts
HERE = os.path.dirname(__file__)
import sys
sys.path.append(HERE)
import splitter
from runtime_demo import load_index, TileCache, compose_frame, default_path

# ---------- utils ----------
def _ensure_dir(p): os.makedirs(p, exist_ok=True)

def _ascii(text):
    # Ensure ASCII-only to avoid font/encoding issues on old Pillow
    if isinstance(text, bytes):
        try:
            return text.decode("ascii", "ignore")
        except Exception:
            return ""
    return text.encode("ascii", "ignore").decode("ascii")

def _font(size=12):
    # Use default bitmap font (ASCII only, but safest on CentOS7/Pillow8)
    return ImageFont.load_default()

# ---------- simple plotting (Pillow-only) ----------
def _save_bar_chart(path, title, pairs, size=(720, 420), margin=60):
    W, H = size
    img = Image.new("RGBA", size, (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _font()
    draw.text((margin, 10), _ascii(title), fill=(0, 0, 0), font=font)

    vals = [v for _, v in pairs]
    vmax = max(1, max(vals)) if vals else 1
    x0, y0 = margin, margin
    x1, y1 = W - margin, H - margin
    draw.rectangle((x0, y0, x1, y1), outline=(0, 0, 0))

    n = max(1, len(vals))
    barw = (x1 - x0) / n * 0.6
    for i, (lab, v) in enumerate(pairs):
        cx = x0 + (i + 0.5) * (x1 - x0) / n
        h = (y1 - y0) * (float(v) / float(vmax))
        draw.rectangle((cx - barw / 2, y1 - h, cx + barw / 2, y1),
                       fill=(80, 140, 240, 255))
        draw.text((cx - 40, y1 + 5), _ascii(str(lab)), fill=(0, 0, 0), font=font)
        draw.text((cx - 40, y1 - h - 15), _ascii(str(v)), fill=(0, 0, 0), font=font)
    img.save(path, "PNG")

def _save_two_lines(path, title, series_a, series_b, label_a="A", label_b="B",
                    size=(900, 420), margin=60):
    W, H = size
    img = Image.new("RGBA", size, (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _font()
    draw.text((margin, 10), _ascii("{} ({} / {})".format(title, label_a, label_b)),
              fill=(0, 0, 0), font=font)
    x0, y0 = margin, margin
    x1, y1 = W - margin, H - margin
    draw.rectangle((x0, y0, x1, y1), outline=(0, 0, 0))

    n = max(len(series_a), len(series_b), 2)

    def norm(vals):
        if not vals:
            return [0.0] * n
        m = max(1.0, max(vals))
        res = []
        for i in range(n):
            v = vals[i] if i < len(vals) else vals[-1]
            res.append(float(v) / m)
        return res

    na = norm(series_a)
    nb = norm(series_b)

    def draw_line(ns, color):
        pts = []
        for i, v in enumerate(ns):
            t = float(i) / float(n - 1)
            x = x0 + t * (x1 - x0)
            y = y1 - v * (y1 - y0)
            pts.append((x, y))
        for i in range(1, len(pts)):
            draw.line((pts[i - 1] + pts[i]), fill=color, width=2)

    draw_line(na, (46, 134, 222, 255))
    draw_line(nb, (255, 99, 71, 255))
    draw.text((x1 - 220, y0 + 5),
              _ascii("{} max={}".format(label_a, max(series_a) if series_a else 0)),
              fill=(46, 134, 222), font=font)
    draw.text((x1 - 220, y0 + 22),
              _ascii("{} max={}".format(label_b, max(series_b) if series_b else 0)),
              fill=(255, 99, 71), font=font)
    img.save(path, "PNG")

def _save_line(path, title, series, ylabel, size=(900, 420), margin=60):
    _save_two_lines(path, title, series, [], label_a=ylabel, label_b="")

# ---------- benchmarking ----------
def run_bench_from_png(input_png, out_dir,
                       min_size=128, fill_threshold=0.85, trim_gain_split=0.15,
                       black_threshold=8, always_split=False,
                       vp_size=(512, 384), frames=120, cache_max_mb=64, fade_frames=6):
    _ensure_dir(out_dir)
    # 1) split + time
    t0 = time.perf_counter()
    split_stats = splitter.process(
        input_png, out_dir, min_size=min_size, fill_threshold=fill_threshold,
        black_threshold=black_threshold, trim_gain_split=trim_gain_split,
        always_split=always_split
    )
    t1 = time.perf_counter()
    split_ms = (t1 - t0) * 1000.0

    # 2) continuous frames
    meta, base_dir = load_index(out_dir)
    vw, vh = vp_size
    cache = TileCache(max_bytes=int(cache_max_mb * 1024 * 1024))

    csv_path = os.path.join(out_dir, "metrics.csv")
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("frame,loads,evicts,cache_mb,compose_ms\n")

    compose_ms_list, loads_list, cache_mb_list = [], [], []

    for fi, (vx, vy, _, _) in enumerate(default_path(meta, vw, vh, frames)):
        t0 = time.perf_counter()
        needed = set()
        _, loads = compose_frame(meta, base_dir, (vx, vy, vw, vh),
                                 cache, fi, fade_frames, needed)
        evicts = cache.evict_until_fit(keep_keys=needed)
        t1 = time.perf_counter()
        st = cache.stats()
        ms = (t1 - t0) * 1000.0
        compose_ms_list.append(ms)
        loads_list.append(loads)
        cache_mb_list.append(st['mb'])
        with open(csv_path, "a", encoding="utf-8") as f:
            f.write("{},{},{},{:.2f},{:.2f}\n".format(fi, loads, evicts, st['mb'], ms))

    # 3) charts & summary
    pixels_bar = os.path.join(out_dir, "pixels_bar.png")
    _save_bar_chart(pixels_bar, "Pixels Comparison (static)",
                    [("Full Image", split_stats["pixel_total"]),
                     ("Tiles Sum",  split_stats["used_pixels"])])

    compose_png = os.path.join(out_dir, "compose_ms.png")
    _save_line(compose_png, "Frame Compose Time (ms)", compose_ms_list, ylabel="compose_ms")

    cache_loads_png = os.path.join(out_dir, "cache_and_loads.png")
    _save_two_lines(cache_loads_png, "Cache MB vs Loads",
                    cache_mb_list, loads_list, label_a="cache_MB", label_b="loads")

    def avg(v): return (sum(v) / len(v)) if v else 0.0
    def p95(v):
        if not v: return 0.0
        arr = sorted(v); k = int(len(arr) * 0.95) - 1
        if k < 0: k = 0
        if k >= len(arr): k = len(arr) - 1
        return arr[k]

    summary = {
        "split": {
            "time_ms": round(split_ms, 2),
            "pixel_total": split_stats["pixel_total"],
            "used_pixels": split_stats["used_pixels"],
            "save_ratio": 1.0 - (split_stats["used_pixels"] / float(split_stats["pixel_total"]))
        },
        "runtime": {
            "frames": frames,
            "compose_ms_avg": round(avg(compose_ms_list), 3),
            "compose_ms_p95": round(p95(compose_ms_list), 3),
            "loads_avg": round(avg(loads_list), 3),
            "cache_mb_peak": round(max(cache_mb_list) if cache_mb_list else 0.0, 2),
            "cache_mb_avg": round(avg(cache_mb_list), 2)
        },
        "outputs": {
            "csv": csv_path,
            "pixels_bar": pixels_bar,
            "compose_ms": compose_png,
            "cache_loads": cache_loads_png
        }
    }
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))

def run_bench_from_index(index_dir, out_dir, vp_size=(512, 384),
                         frames=120, cache_max_mb=64, fade_frames=6):
    meta, base_dir = load_index(index_dir)
    vw, vh = vp_size
    cache = TileCache(max_bytes=int(cache_max_mb * 1024 * 1024))

    _ensure_dir(out_dir)
    csv_path = os.path.join(out_dir, "metrics.csv")
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("frame,loads,evicts,cache_mb,compose_ms\n")

    compose_ms_list, loads_list, cache_mb_list = [], [], []
    for fi, (vx, vy, _, _) in enumerate(default_path(meta, vw, vh, frames)):
        t0 = time.perf_counter()
        needed = set()
        _, loads = compose_frame(meta, base_dir, (vx, vy, vw, vh),
                                 cache, fi, fade_frames, needed)
        evicts = cache.evict_until_fit(keep_keys=needed)
        t1 = time.perf_counter()
        st = cache.stats()
        ms = (t1 - t0) * 1000.0
        compose_ms_list.append(ms)
        loads_list.append(loads)
        cache_mb_list.append(st['mb'])
        with open(csv_path, "a", encoding="utf-8") as f:
            f.write("{},{},{},{:.2f},{:.2f}\n".format(fi, loads, evicts, st['mb'], ms))

    compose_png = os.path.join(out_dir, "compose_ms.png")
    _save_line(compose_png, "Frame Compose Time (ms)", compose_ms_list, ylabel="compose_ms")
    cache_loads_png = os.path.join(out_dir, "cache_and_loads.png")
    _save_two_lines(cache_loads_png, "Cache MB vs Loads",
                    cache_mb_list, loads_list, label_a="cache_MB", label_b="loads")

    print(json.dumps({
        "runtime": {
            "frames": frames,
            "compose_ms_avg": round(sum(compose_ms_list)/len(compose_ms_list), 3) if compose_ms_list else 0.0,
            "compose_ms_p95": sorted(compose_ms_list)[max(0, int(len(compose_ms_list)*0.95)-1)] if compose_ms_list else 0.0,
            "loads_avg": round(sum(loads_list)/len(loads_list), 3) if loads_list else 0.0,
            "cache_mb_peak": round(max(cache_mb_list), 2) if cache_mb_list else 0.0,
            "cache_mb_avg": round(sum(cache_mb_list)/len(cache_mb_list), 2) if cache_mb_list else 0.0
        },
        "outputs": {
            "csv": csv_path,
            "compose_ms": compose_png,
            "cache_loads": cache_loads_png
        }
    }, ensure_ascii=False, indent=2))

def main():
    ap = argparse.ArgumentParser(description="End-to-end benchmark (CSV + PNG charts)")
    # Python 3.6 compatible: no required=True
    sub = ap.add_subparsers(dest="mode")

    sp1 = sub.add_parser("from_png", help="Split from raw PNG then benchmark")
    sp1.add_argument("-i", "--input", required=True, help="Input PNG")
    sp1.add_argument("-o", "--out", required=True, help="Output dir (index.json/metrics/charts)")
    sp1.add_argument("--min_size", type=int, default=128)
    sp1.add_argument("--fill_threshold", type=float, default=0.85)
    sp1.add_argument("--trim_gain_split", type=float, default=0.15)
    sp1.add_argument("--black_threshold", type=int, default=8)
    sp1.add_argument("--always_split", action="store_true")
    sp1.add_argument("--vp", default="512,384", help="Viewport w,h")
    sp1.add_argument("--frames", type=int, default=120)
    sp1.add_argument("--cache_max_mb", type=float, default=64)
    sp1.add_argument("--fade_frames", type=int, default=6)

    sp2 = sub.add_parser("from_index", help="Benchmark using existing index/tiles")
    sp2.add_argument("-i", "--index", required=True, help="Index dir or index.json")
    sp2.add_argument("-o", "--out", required=True, help="Output dir (metrics + charts)")
    sp2.add_argument("--vp", default="512,384", help="Viewport w,h")
    sp2.add_argument("--frames", type=int, default=120)
    sp2.add_argument("--cache_max_mb", type=float, default=64)
    sp2.add_argument("--fade_frames", type=int, default=6)

    args = ap.parse_args()
    if args.mode is None:
        ap.print_help()
        sys.exit(1)

    if args.mode == "from_png":
        w, h = [int(x) for x in args.vp.split(",")]
        run_bench_from_png(args.input, args.out,
                           min_size=args.min_size, fill_threshold=args.fill_threshold,
                           trim_gain_split=args.trim_gain_split, black_threshold=args.black_threshold,
                           always_split=args.always_split,
                           vp_size=(w, h), frames=args.frames,
                           cache_max_mb=args.cache_max_mb, fade_frames=args.fade_frames)
    else:
        w, h = [int(x) for x in args.vp.split(",")]
        run_bench_from_index(args.index, args.out,
                             vp_size=(w, h), frames=args.frames,
                             cache_max_mb=args.cache_max_mb, fade_frames=args.fade_frames)

if __name__ == "__main__":
    main()
