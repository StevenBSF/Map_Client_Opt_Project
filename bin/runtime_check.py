
#!/usr/bin/env python3
import argparse, os, json, sys
from PIL import Image
import numpy as np

def load_index(resource_dir):
    index_path = resource_dir
    # resource_dir could be a path to index.json or a directory containing it
    if os.path.isdir(resource_dir):
        index_path = os.path.join(resource_dir, "index.json")
    meta = json.load(open(index_path, "r", encoding="utf-8"))
    base_dir = os.path.dirname(index_path)
    return meta, base_dir

def compose(meta, base_dir, vx, vy, vw, vh):
    W = meta["size"]["w"]; H = meta["size"]["h"]
    # Input coordinates: origin at left-bottom per spec -> convert to top-left origin for image
    ty = H - vy - vh
    vx = max(0, min(W, vx))
    ty = max(0, min(H, ty))
    vw = max(1, min(W - vx, vw))
    vh = max(1, min(H - ty, vh))
    # Background as transparent RGBA
    canvas = Image.new("RGBA", (vw, vh), (0,0,0,0))
    # For each tile that intersects the viewport, paste
    for t in meta["tiles"]:
        x,y,w,h = t["x"], t["y"], t["w"], t["h"]
        if (x+w) <= vx or x >= vx+vw or (y+h) <= ty or y >= ty+vh:
            continue
        tile = Image.open(os.path.join(base_dir, t["file"])).convert("RGBA")
        # compute overlap region
        ox0 = max(x, vx); oy0 = max(y, ty)
        ox1 = min(x+w, vx+vw); oy1 = min(y+h, ty+vh)
        if ox1<=ox0 or oy1<=oy0: 
            continue
        # Positions in tile and canvas
        tile_crop = (ox0 - x, oy0 - y, ox1 - x, oy1 - y)
        canvas_pos = (ox0 - vx, oy0 - ty)
        canvas.alpha_composite(tile.crop(tile_crop), dest=canvas_pos)
    return canvas

def print_hex_rgba(img):
    arr = np.array(img, dtype=np.uint8)
    h,w,_ = arr.shape
    # Output row-major, 0xRRGGBBAA per pixel, comma separated
    out = []
    for y in range(h):
        row = arr[y]
        for px in row:
            r,g,b,a = px[0],px[1],px[2],px[3]
            out.append(f"0x{r:02X}{g:02X}{b:02X}{a:02X}")
    sys.stdout.write(",".join(out))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-i","--resource", required=True, help="resource dir or index.json path")
    ap.add_argument("-p","--position", required=True, help="posi_x,posi_y (from left-bottom)")
    ap.add_argument("-s","--size", required=True, help="size_w,size_h")
    ap.add_argument("--save_png", help="optional path to save the composed viewport png")
    args = ap.parse_args()
    vx,vy = [int(x) for x in args.position.split(",")]
    vw,vh = [int(x) for x in args.size.split(",")]
    meta,base_dir = load_index(args.resource)
    img = compose(meta, base_dir, vx, vy, vw, vh)
    if args.save_png:
        img.save(args.save_png, "PNG")
    print_hex_rgba(img)

if __name__ == "__main__":
    main()
