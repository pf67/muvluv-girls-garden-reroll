"""Offline benchmark for hole locators, built from the manual-drag ground truths.

Each case = the idle frame (piece parked, hole visible) + the piece position the SDK actually
accepted. A locator is scored by |estimate - accepted| in pixels; the SDK tolerance is ~±1-2 px,
so anything above 2 px is a guaranteed rejection. Use this instead of burning challenges.

    python captcha_lab/bench_locator.py                 # evaluate the built-in locators
    python captcha_lab/bench_locator.py --json          # machine-readable
"""
from __future__ import annotations

import importlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

import captcha_slider as cs  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
CASES = [
    {"name": "r1", "idle": ROOT / "probe" / "human_r1_idle.png", "truth": 140.0},
    {"name": "r2", "idle": ROOT / "probe" / "human_r2_idle.png", "truth": 118.0},
    {"name": "r3", "idle": ROOT / "probe" / "human_r3_idle.png", "truth": 153.0},
]

LOCATORS = [
    ("rim", cs.locate_hole_rim, lambda g: None if g is None else g.dx),
    ("coarse", cs.locate_hole, lambda g: None if g is None else g.dx),
    ("sharp", cs.locate_hole_sharp, lambda g: None if g is None else g.dx),
]


def main() -> int:
    as_json = "--json" in sys.argv
    extra = sys.argv[1:] if not as_json else []
    rows = []
    for case in CASES:
        img = Image.open(case["idle"]).convert("RGB")
        w = cs.find_slider_widget(img)
        if w is None:
            rows.append({"case": case["name"], "error": "no widget"})
            continue
        row = {"case": case["name"], "truth": case["truth"], "photo": list(w.photo)}
        for label, fn, pick in LOCATORS:
            guess = fn(img, w)
            row[label] = pick(guess)
            row[f"{label}_err"] = None if row[label] is None else round(row[label] - case["truth"], 2)
        rows.append(row)
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"{'case':5s} {'truth':>6s} {'rim':>8s} {'err':>6s} {'coarse':>6s} {'err':>6s} {'sharp':>6s} {'err':>6s}")
        for r in rows:
            if r.get("error"):
                print(f"{r['case']:5s} {r['error']}")
                continue
            cells = []
            for label in ("rim", "coarse", "sharp"):
                v = r.get(label)
                e = r.get(f"{label}_err")
                cells.append(f"{str(v):>8s} {str(e):>6s}" if label == "rim" else f"{str(v):>6s} {str(e):>6s}")
            print(f"{r['case']:5s} {r['truth']:6.1f} " + " ".join(cells))
        for label in ("rim", "coarse", "sharp"):
            ok = [r for r in rows if r.get(f"{label}_err") is not None and abs(r[f"{label}_err"]) <= 2]
            print(f"{label} within SDK tolerance (±2px): {len(ok)}/{len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
