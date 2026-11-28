"""Record a manual drag without OCR spam: poll the 登入 button colour only, track the piece x."""
import pathlib
import sys
import time

import numpy as np

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
import muvluv_driver as m
import captcha_slider as cs

OUT = str(REPO_ROOT / "probe")
drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False)


def grab():
    img = cs.fresh_frame(drv)
    lines, texts = cs.ocr_texts(drv, img)
    return img, lines, texts, cs.find_slider_widget(img)


img, lines, texts, widget = grab()
for _ in range(5):
    if widget is not None:
        break
    ln_back = next((x for x in lines if "返回" in x["text"]), None)
    if ln_back:
        drv.click_fg(ln_back["nx"], ln_back["ny"], hold_ms=60, idle_guard_ms=0)
        time.sleep(1.5)
        img, lines, texts, widget = grab()
    ln_guest = next((x for x in lines if "访客登入" in x["text"]), None)
    if ln_guest:
        drv.click_fg(ln_guest["nx"], max(0.48, ln_guest["ny"] - 0.04), hold_ms=60, idle_guard_ms=0)
        time.sleep(2.0)
        for _ in range(6):
            img, lines, texts, widget = grab()
            if widget is not None:
                break
            time.sleep(1.0)
        if widget is not None:
            break
print("texts:", texts[:8], "widget:", widget)
if widget is None:
    print("NO CHALLENGE")
    sys.exit(0)

hole = cs.locate_hole(img, widget)
print("hole estimate:", hole)
img.save(f"{OUT}\\human2_idle.png")

pw = cs.piece_size(widget)
dy = hole.y
pa = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
template = pa[dy:dy + pw, 0:pw].copy()


def piece_x(frame):
    p = np.asarray(frame.convert("RGB").crop(widget.photo)).astype(np.float32)
    th, tw, _ = template.shape
    t = template - template.mean()
    tn = float(np.sqrt((t * t).sum())) + 1e-6
    best = None
    for y in range(max(0, dy - 2), min(p.shape[0] - th + 1, dy + 3)):
        for x in range(0, p.shape[1] - tw + 1):
            w = p[y:y + th, x:x + tw]
            wn = w - w.mean()
            ncc = float((t * wn).sum()) / (tn * (float(np.sqrt((wn * wn).sum())) + 1e-6))
            if best is None or ncc > best[0]:
                best = (ncc, x, y)
    return best


def pink(img):
    """Is the 登入 pill rose pink? Sampled left and right of the centred label."""
    h = img.height
    pts = [(int(0.20 * img.width), int(0.77 * h)), (int(0.80 * img.width), int(0.77 * h))]
    for x, y in pts:
        r, g, b = img.getpixel((x, y))[:3]
        if not (r > 150 and r - g > 65 and b - g > 30 and r - b > 25):
            return False
    return True


print(">>> 请现在手动拖动滑块（我会记录落点）<<<")
end = time.monotonic() + 120
trail = []
t0 = time.monotonic()
last = None
while time.monotonic() < end:
    img = cs.fresh_frame(drv)
    ncc, px, _ = piece_x(img)
    is_pink = pink(img)
    trail.append((round(px, 1), round(float(ncc), 3), is_pink))
    if is_pink:
        img.save(f"{OUT}\\human2_pass.png")
        print(f"PINK at piece x={px:.2f} ncc={ncc:.3f}; hole estimate={hole.dx}")
        last = px
        break
    if len(trail) > 30:
        trail.pop(0)
    time.sleep(0.12)

print("elapsed", round(time.monotonic() - t0, 1))
print("trail:", trail[-18:])
print("max piece x:", max((t[0] for t in trail), default=None))
if last is not None:
    print(f"DELTA = hole_estimate({hole.dx}) - human_landing({last:.2f}) = {hole.dx - last:+.2f}")
