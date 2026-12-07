"""Post FX: bloom, impact flash (f32-36), radial speed lines after burst (outer ring only, never over the face)."""
import sys, os, math, random
import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

SRC, DST = sys.argv[1], sys.argv[2]
os.makedirs(DST, exist_ok=True)
files = sorted(f for f in os.listdir(SRC) if f.endswith('.png'))
for fn in files:
    f = int(fn[1:5])
    im = np.asarray(Image.open(os.path.join(SRC, fn)).convert('RGB')).astype(np.float32) / 255
    H, W, _ = im.shape
    # bloom
    mx = im.max(axis=2, keepdims=True); mn = im.min(axis=2, keepdims=True)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    bright = im * np.clip((mx - 0.85) / 0.15, 0, 1) * np.clip((sat - 0.35) / 0.3, 0, 1)
    small = bright[::4, ::4]
    b = np.stack([gaussian_filter(small[..., c], 10) for c in range(3)], -1)
    b = np.repeat(np.repeat(b, 4, 0), 4, 1)[:H, :W]
    out = im + 0.6 * b
    # speed lines (from burst on)
    if f >= 34:
        rnd = random.Random(f)
        lay = Image.new('L', (W, H), 0); d = ImageDraw.Draw(lay)
        cx, cy = W / 2, H * 0.36
        for _ in range(70):
            a = rnd.random() * 2 * math.pi
            r0 = min(W, H) * (0.48 + rnd.random() * 0.15)
            r1 = max(W, H) * 1.2
            wdt = rnd.uniform(0.004, 0.02)
            pts = [(cx + math.cos(a) * r0, cy + math.sin(a) * r0),
                   (cx + math.cos(a - wdt) * r1, cy + math.sin(a - wdt) * r1),
                   (cx + math.cos(a + wdt) * r1, cy + math.sin(a + wdt) * r1)]
            d.polygon(pts, fill=rnd.randint(120, 230))
        fade = max(0.0, 1 - (f - 34) / 50) * 0.75 + 0.15
        m = np.asarray(lay).astype(np.float32)[..., None] / 255 * fade
        out = out * (1 - m) + m * np.array([1.0, 0.97, 0.88])
    # impact flash
    if 32 <= f <= 36:
        k = {32: 0.55, 33: 1.0, 34: 0.85, 35: 0.5, 36: 0.2}[f]
        out = out * (1 - k) + k * np.array([1.0, 0.95, 0.8])
        if f == 33:  # inverted impact frame, classic anime beat
            out = 1 - np.clip(im, 0, 1) * 0.9
    # vignette
    yy, xx = np.mgrid[0:H, 0:W]
    v = 1 - 0.35 * (((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) ** 1.5
    out = out * np.clip(v, 0.5, 1)[..., None]
    Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8)).save(os.path.join(DST, fn))
print("post done", len(files))
