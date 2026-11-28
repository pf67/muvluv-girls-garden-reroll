"""Locate the hole by the haze it leaves, not by its rim.

The SDK paints the gap with a semi-transparent white patch, so the gap is the one piece-shaped
region that is both brighter and much less saturated than the photo around it. The docked piece at
the photo's left edge is bright too but keeps its colours, which separates the two.

Benchmarks on four real frames, one of which the SDK accepted (115807, dx=121.74).
"""
import sys

sys.path.insert(0, ".")
import cv2
import numpy as np
from PIL import Image

PHOTO = (515, 273, 765, 442)
CASES = [
    ("runs/trace-20261126-115807/001-drag-before-down.png", 121.74, "accepted"),
    ("runs/trace-20261126-113314/001-drag-before-down.png", 112.07, "rejected"),
    ("runs/trace-20261126-113314/008-drag-before-release.png", 106.76, "rejected"),
    ("runs/trace-20261126-113314/013-drag-before-down.png", 92.69, "rejected"),
]


def haze_candidates(im: Image.Image) -> list[dict]:
    rgb = np.asarray(im.convert("RGB").crop(PHOTO)).astype(np.float32)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    s, v = hsv[:, :, 1], hsv[:, :, 2]
    # local contrast: haze is a smooth plateau, so it survives a blur but not a high-pass
    blur = cv2.GaussianBlur(v, (0, 0), 6.0)
    dull = (s < 55) & (v > 165) & (v > blur - 40)
    mask = (dull.astype(np.uint8)) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    mask[:, :70] = 0  # never pick the docked piece
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < 1800 or w < 40 or h < 40 or w > 90 or h > 90:
            continue
        out.append({"x": int(x), "y": int(y), "w": int(w), "h": int(h), "area": int(area),
                    "cx": float(cents[i][0]), "cy": float(cents[i][1])})
    out.sort(key=lambda c: -c["area"])
    return out


for path, truth, verdict in CASES:
    im = Image.open(path)
    cands = haze_candidates(im)
    print(f"\n{path.split('/')[-2]}/{path.split('/')[-1]}   truth={truth} ({verdict})")
    for c in cands[:4]:
        print(f"   x={c['x']:3d} y={c['y']:3d} {c['w']:2d}x{c['h']:2d} area={c['area']:5d} "
              f"left-edge={c['x']}  Δtruth={c['x'] - truth:+.1f}")
