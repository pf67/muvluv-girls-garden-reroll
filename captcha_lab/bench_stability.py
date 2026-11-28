"""Captcha-only stability bench.

Nothing past the slider is touched: the loop stays on the SDK login page, opens the puzzle by
clicking 访客登入, submits exactly ONE drag per challenge, records the verdict, then backs out and
opens the next challenge. Output: runs/_captcha-bench/<stamp>/samples.json + frames.

    python captcha_lab/bench_stability.py --challenges 6
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
import input_trace as T  # noqa: E402
import muvluv_driver as m  # noqa: E402
import captcha_slider as cs  # noqa: E402


def texts_of(drv, img) -> list[str]:
    return [ln["text"] for ln in drv.ocr(img)]


def find(lines, *keys, min_ny=None):
    for ln in lines:
        if any(k in ln["text"] for k in keys) and (min_ny is None or ln["ny"] >= min_ny):
            return ln
    return None


def open_captcha(drv, log) -> bool:
    """Drive from wherever we are (login page / notice / fail dialog) to a live slider panel
    whose handle and photo are actually drawn (the panel paints a beat after it opens)."""
    for _ in range(24):
        img = cs.fresh_frame(drv)
        lines = drv.ocr(img)
        txt = [ln["text"] for ln in lines]
        if make_panel_present(txt):
            # the widget ink appears a beat later; solve_slider_captcha bails out if it is not there
            for _ in range(10):
                img = cs.fresh_frame(drv)
                if cs.find_slider_widget(img) is not None:
                    return True
                time.sleep(0.4)
            log.append("面板已出但滑块未绘制，刷新")
            cs.refresh_captcha(drv, lines)
            time.sleep(1.0)
            continue
        guest = find(lines, "访客登入", "游客登入", min_ny=0.30)
        if guest is not None:
            drv.click_fg(guest["nx"], max(0.48, guest["ny"] - 0.04), label="guest_login")
            log.append(f"click 访客登入 @({guest['nx']:.3f},{guest['ny']:.3f})")
            time.sleep(2.4)
            continue
        close = find(lines, "^关闭$", "关闭")
        if close is not None:
            drv.click_fg(close["nx"], close["ny"], label="dialog_close")
            log.append("click 关闭 (登录失败/提示框)")
            time.sleep(1.6)
            continue
        if find(lines, "注意事项", "年满18周岁", "基本免费") is not None:
            drv.click_fg(0.50, 0.55, label="splash")
            log.append("click 注意事项")
            time.sleep(1.6)
            continue
        drv.click_fg(0.50, 0.62, label="nudge")
        log.append(f"nudge (页面未识别: {txt[:4]})")
        time.sleep(1.2)
    return False


def make_panel_present(txt: list[str]) -> bool:
    return any("图像验证" in t for t in txt) or any("滑动" in t for t in txt)


def leave_panel(drv, log) -> None:
    img = cs.fresh_frame(drv)
    lines = drv.ocr(img)
    back = find(lines, "^返回$", "返回")
    if back is not None:
        drv.click_fg(back["nx"], back["ny"], label="panel_back")
        log.append("click 返回（退出验证码面板）")
        time.sleep(1.8)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--challenges", type=int, default=6)
    ap.add_argument("--attempts", type=int, default=1,
                    help="drag submissions allowed per challenge; 1 = one-shot measurement, "
                         "4 = production policy (weak fit swaps the puzzle instead of submitting)")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = a.out or str(REPO_ROOT / "runs" / "_captcha-bench" / stamp)
    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False)
    T.enable(out, capture=drv.capture_client)
    log: list[str] = []
    samples: list[dict] = []
    print("hwnd", drv.hwnd, drv.get_geometry(), flush=True)

    for i in range(1, a.challenges + 1):
        if not open_captcha(drv, log):
            print("无法打开验证码面板，停止", flush=True)
            break
        T.snap(f"challenge-{i:02d}-panel", note=f"challenge {i} ready")
        t0 = time.monotonic()
        res = cs.solve_slider_captcha(drv, max_attempts=a.attempts, foreground=True, trace=T.current())
        sample = {
            "challenge": i,
            "seconds": round(time.monotonic() - t0, 1),
            "solved": bool(res.get("solved")),
            "state": res.get("state"),
            "attempts": res.get("attempts", []),
            "drag_submissions": len(res.get("attempts", [])),
        }
        samples.append(sample)
        print(json.dumps(sample, ensure_ascii=False)[:400], flush=True)
        if sample["solved"]:
            leave_panel(drv, log)
        else:
            # rejected: the solver already asked for a fresh challenge; drop back to login so the
            # next sample starts from a clean challenge opened by 访客登入.
            leave_panel(drv, log)
        time.sleep(1.2)

    T.close()
    passed = sum(1 for s in samples if s["solved"])
    summary = {
        "stamp": stamp,
        "challenges": len(samples),
        "passed": passed,
        "pass_rate": round(passed / max(1, len(samples)), 3),
        "samples": samples,
        "actions": log,
    }
    with open(f"{out}/samples.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    print(f"\n通过 {passed}/{len(samples)}  输出 {out}/samples.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
