"""Does the SDK show the piece sliding into the TRUE hole after a rejected drop?"""
import pathlib
import sys
import time

import numpy as np

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
import muvluv_driver as m
import captcha_slider as cs

drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False)


def grab():
    img = cs.fresh_frame(drv)
    lines, texts = cs.ocr_texts(drv, img)
    return img, lines, texts, cs.find_slider_widget(img)


img, lines, texts, widget = grab()
if widget is None or "向右滑动" not in "".join(texts):
    cs.reenter_guest_login(drv)
    for _ in range(6):
        img, lines, texts, widget = grab()
        if widget is not None and "向右滑动" in "".join(texts):
            break
        time.sleep(1.1)
print("widget:", widget, texts[:6])
if widget is None:
    sys.exit(0)

hole = cs.locate_hole(img, widget)
print("hole estimate:", hole)
template, dy, pw = cs.piece_template(img, widget, hole)

geo = drv.get_geometry()
ox, oy = geo["client_screen_origin"]
hx, hy = widget.handle
tgt, lx, ly = drv._resolve_target_for_client_point(hx, hy)
off_x, off_y = lx - hx, ly - hy
u = m.user32
u.SetCursorPos(ox + hx, oy + hy)
time.sleep(0.05)
u.PostMessageW(tgt, m.WM_MOUSEMOVE, 0, m.make_lparam(lx, ly))
time.sleep(0.03)
u.PostMessageW(tgt, m.WM_LBUTTONDOWN, m.MK_LBUTTON, m.make_lparam(lx, ly))
time.sleep(0.06)
drop_mouse = max(20, int(round((hole.dx - 30) / 0.875)))
for k in range(1, 11):
    c = int(round(drop_mouse * k / 10))
    u.SetCursorPos(ox + hx + c, oy + hy)
    u.PostMessageW(tgt, m.WM_MOUSEMOVE, m.MK_LBUTTON, m.make_lparam(lx + c + off_x, ly + off_y))
    time.sleep(0.03)
time.sleep(0.12)
u.PostMessageW(tgt, m.WM_LBUTTONUP, 0, m.make_lparam(lx + drop_mouse + off_x, ly + off_y))
print(f"dropped with piece ~{drop_mouse*0.875:.0f}, hole est {hole.dx}")

for i in range(16):
    f = cs.fresh_frame(drv)
    try:
        px, ncc = cs.track_piece_x(f, widget, template, dy)
    except Exception as e:
        px, ncc = float("nan"), 0.0
    print(f"  t{i*0.15:.2f}s piece x={px:.1f} ncc={ncc:.2f}")
    time.sleep(0.15)
