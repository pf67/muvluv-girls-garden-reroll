"""Standalone entry: drive ONE slider challenge and report the verdict.

This is the smallest possible harness around the solver so the captcha can be iterated on
without touching the reroll flow:

    python captcha_lab/solve_once.py            # observe the live page, solve one challenge
    python captcha_lab/solve_once.py --dry      # locate only, never drag
    python captcha_lab/solve_once.py --keep     # do not refresh/reenter on a bad state

It prints a JSON receipt: geometry, widget, hole guess, servo trace and the post-drag verdict.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import muvluv_driver as m          # noqa: E402  (window / capture / OCR / input plumbing)
import slider_solver as ss        # noqa: E402  (the captcha logic under review)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="locate the hole but never drag")
    ap.add_argument("--keep", action="store_true", help="never refresh/reenter, just report")
    ap.add_argument("--shots", default="captcha_lab/shots", help="directory for evidence frames")
    ap.add_argument("--settle", type=float, default=1.6)
    args = ap.parse_args()

    shots = pathlib.Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)

    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False)
    report: dict = {"pid": drv.pid, "geometry": drv.get_geometry()}

    img = ss.fresh_frame(drv)
    img.save(shots / "01-start.png")
    lines, texts = ss.ocr_texts(drv, img)
    state = ss.classify_texts(texts)
    report.update(state=state, texts=texts[:8], submit_fill=ss.submit_fill(img, lines))
    if state == "failed" and not args.keep:
        ss.refresh_captcha(drv, lines)
        img = ss.fresh_frame(drv)
        img.save(shots / "02-after-refresh.png")
        lines, texts = ss.ocr_texts(drv, img)
        state = ss.classify_texts(texts)
        report.update(state_after_refresh=state, texts_after_refresh=texts[:8])

    widget = ss.find_slider_widget(img)
    report["widget"] = dataclasses.asdict(widget) if widget else None
    if widget is None:
        if not args.keep:
            report["reenter"] = ss.reenter_guest_login(drv)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    hole = ss.locate_hole(img, widget)
    report["hole"] = dataclasses.asdict(hole) if hole else None
    if hole is None or args.dry:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    receipt = ss.servo_drag_to_hole(drv, widget, hole, template_img=img)
    report["servo"] = receipt
    if receipt.get("ok"):
        report["post"] = ss.wait_for_captcha_result(drv)
        ss.fresh_frame(drv).save(shots / "03-after-drag.png")
        report["submit_fill_after"] = ss.evaluate_post_drag(ss.ocr_texts(drv, ss.fresh_frame(drv))[1])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if (report.get("post", {}) or {}).get("state") == "verified" else 2


if __name__ == "__main__":
    raise SystemExit(main())
