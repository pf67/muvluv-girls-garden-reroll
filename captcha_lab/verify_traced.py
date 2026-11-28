"""Trace-instrumented verification of the slider captcha.

Records, for every action: the frame right before it, the exact delivered parameters
(client point, screen point, target HWND, posted lParam, cursor position per step) and the
frame right after it. A run produces `runs/trace-<stamp>/` containing:

    001-*.png ...        numbered evidence frames
    trace.jsonl          one JSON event per line (frames, clicks, servo steps, verdicts)
    summary.md           readable timeline built from the above

Usage:
    python captcha_lab/verify_traced.py                 # solve -> immediately click 登入 -> watch
    python captcha_lab/verify_traced.py --attempts 3    # up to 3 challenges
    python captcha_lab/verify_traced.py --no-submit     # stop after the slider verdict
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import input_trace as T              # noqa: E402
import muvluv_driver as m           # noqa: E402
import captcha_slider as cs         # noqa: E402

KEY_EVENTS = ("servo_down", "servo_sample", "servo_release", "verdict_poll", "click_fg",
              "click_bg", "refresh_click", "reenter", "challenge_state", "submit_watch")


def summarize(trace_dir: pathlib.Path) -> pathlib.Path:
    events = [json.loads(line) for line in (trace_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = []
    for ev in events:
        kind = ev.get("kind")
        if kind == "frame":
            continue
        bits = []
        for key in ("state", "fill", "mouse", "piece_x", "ncc", "final_piece_x", "final_ncc",
                    "hole", "target_piece_x", "label", "client", "screen", "cursor_parked",
                    "clamped", "hwnd", "lparam", "texts"):
            if key in ev and ev[key] not in (None, "", []):
                value = ev[key]
                if isinstance(value, (list, tuple)) and len(value) > 6:
                    value = list(value)[:6]
                bits.append(f"{key}={value}")
        rows.append(f"| {ev.get('t')} | {kind} | {' '.join(bits)} |")
    lines = ["| t(s) | event | payload |", "| --- | --- | --- |"] + rows
    text = "\n".join(lines) + "\n"
    out = trace_dir / "summary.md"
    out.write_text(text, encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempts", type=int, default=2)
    ap.add_argument("--no-submit", action="store_true", help="do not click 登入 after a pass")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    root = pathlib.Path(__file__).resolve().parents[1]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    trace_dir = pathlib.Path(args.out) if args.out else root / "runs" / f"trace-{stamp}"
    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False)
    T.enable(trace_dir, capture=drv.capture_client)
    T.event("geometry", **drv.get_geometry())

    print(f"[trace] {trace_dir}")
    result = cs.solve_slider_captcha(drv, max_attempts=args.attempts, trace=T.current(),
                                     frame_dir=trace_dir / "solver")
    print(f"[solve] solved={result.get('solved')} state={result.get('state')}")
    T.event("solve_result", solved=result.get("solved"), state=result.get("state"),
            attempts=[{k: a.get(k) for k in ('attempt', 'dx', 'post')} for a in result.get("attempts", [])])

    if result.get("solved") and not args.no_submit:
        img = cs.fresh_frame(drv)
        lines, texts = cs.ocr_texts(drv, img)
        btn = cs.submit_button(lines)
        T.event("submit_button",
                text=(btn or {}).get("text"), nx=(btn or {}).get("nx"), ny=(btn or {}).get("ny"),
                fill=cs.submit_fill(img, lines))
        if btn:
            try:
                receipt = drv.click_fg(btn["nx"], btn["ny"], label="登入")
                T.event("submit_click_receipt", **receipt)
            except OSError as exc:
                T.event("submit_click_error", error=str(exc))

    # Always finish with a short observation window so the trace shows what the page did next.
    for i in range(10):
        time.sleep(0.4)
        img = cs.fresh_frame(drv)
        lines, texts = cs.ocr_texts(drv, img)
        state = cs.classify_texts(texts)
        fill = cs.submit_fill(img, lines)
        T.snap(f"watch-{i:02d}-{state}", capture=lambda: img, note=f"fill={fill}")
        T.event("submit_watch", poll=i, state=state, fill=fill, texts=texts[:6])
    summary = summarize(trace_dir)
    T.close()
    print(f"[trace] summary: {summary}")
    print(f"[trace] frames: {len(list(trace_dir.glob('*.png')))}")
    return 0 if result.get("solved") else 2


if __name__ == "__main__":
    raise SystemExit(main())
