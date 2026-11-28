"""Every rejection wording ever recorded, read from both spots the SDK uses.

Track says 失败 instantly; the red banner says 图形验证未成功。 one poll later. Anything else -
especially a distinct line for "flagged as non-human" - would show up here as a caption we have
never seen before.
"""
import glob
import sys

sys.path.insert(0, ".")
import numpy as np
from PIL import Image

import muvluv_driver as m

d = m.MuvLuvWindowDriver(pid=0, hwnd=0)


def red_px(arr):
    return int(((arr[:, :, 0] > 140) & (arr[:, :, 1] < 95) & (arr[:, :, 2] < 95)).sum())


seen: dict[str, list[str]] = {}
for path in sorted(glob.glob("runs/trace-*/**/*.png", recursive=True)):
    im = Image.open(path).convert("RGB")
    arr = np.asarray(im).astype(np.int16)
    banner_red = red_px(arr[100:185, 450:830])
    if banner_red < 3000:
        continue  # no red banner on this frame -> not a rejection frame
    cap = "".join(ln["text"] for ln in d.ocr(im.crop((450, 100, 830, 185)).resize((1140, 255), Image.LANCZOS)))
    track = "".join(ln["text"] for ln in d.ocr(im.crop((515, 440, 765, 500)).resize((750, 180), Image.LANCZOS)))
    seen.setdefault(f"{cap!r} / track={track!r}", []).append(path.split("runs\\")[-1])

print(f"rejection frames with a red banner: {sum(len(v) for v in seen.values())}")
for k, v in seen.items():
    print(f"\n{k}")
    print(f"   {len(v)} frame(s): {v[0]}" + (f" ... {v[-1]}" if len(v) > 1 else ""))
