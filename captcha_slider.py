"""Automatic jigsaw-slider captcha solver for the EROLABS login WebView.

The guest-login flow of 《Muv-Luv 少女庭园》 opens an EROLABS WebView2 page that gates the
guest account behind a slider ("拼图") challenge: a photo with a whitened jigsaw hole and a
draggable piece parked at the left edge of the slider track. Human players drag the handle
until the piece covers the hole; a reroll bot has to do the same.

Pipeline (once per attempt):

1. Observe   - live frame via PrintWindow (the WGC stream can serve stale frames while the
               window is occluded, PrintWindow(PW_RENDERFULLCONTENT) always reflects the widget).
2. Geometry  - locate the slider track (light horizontal band) and the photo block above it.
3. Localise  - find the hole by matching the parked *piece* content against every candidate
               position inside the photo. The hole is the piece's source pixels composited with
               white, so the true offset is the only place where ``hole ≈ a*piece + b`` holds
               (small residual, positive brightness delta, ``a`` ≪ 1).
4. Act       - post a human-like drag to the WebView child window (background input: the game
               window never needs focus, and the real cursor is left alone).
5. Verify    - re-observe until the widget reports success ("验证成功") / vanishes, or reports
               失败. A failed attempt refreshes the challenge and retries with a fresh hole.

Usage:
    python captcha_slider.py solve [--attempts 4] [--fg] [--dry-run] [--frame-dir DIR]
    python captcha_slider.py diagnose --frame <png> [--out DIR]
    python captcha_slider.py refresh

``solve`` is also the entry point used by ``run_reroll.py``.
"""

from __future__ import annotations

import argparse
import ctypes
import dataclasses
import json
import os
import pathlib
import random
import re
import sys
import tempfile
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageStat

try:
    import cv2
except ImportError:      # the rim locator degrades to the content fit without OpenCV
    cv2 = None

import muvluv_driver as m

# ---------------------------------------------------------------------------
# Calibrated widget layout (1280x720 client, 100% zoom WebView)
# ---------------------------------------------------------------------------
PIECE_W = 44        # jigsaw piece / hole square width in client px at 100% zoom
PIECE_H = 44        # jigsaw piece / hole square height in client px at 100% zoom
BASE_TRACK_W = 200.0  # slider track width in client px at 100% zoom; scale = measured_w / BASE
TRACK_SEARCH_ROWS = (300, 645)
TRACK_MIN_W, TRACK_MAX_W = 120, 340
TRACK_MIN_H, TRACK_MAX_H = 20, 60
PHOTO_BG_DIFF = 16.0   # row differs from the card background by more than this -> photo row
HOLE_MIN_BRIGHT_DELTA = 14.0
HOLE_MAX_ALPHA = 0.62
HOLE_MAX_RESIDUAL = 48.0
DRAG_MIN_PX = 10
DEFAULT_REFRESH_NX, DEFAULT_REFRESH_NY = 0.5656, 0.3431

SLIDER_HINT_RE = r"向右滑动|拖动滑块|滑动验证|captcha\.loading"
VERIFIED_RE = r"验证成功|已验证|验证已通过|验证通过|verificationsuccess(?:ful)?|verified"
FAILED_RE = r"失败|验证错误|出错|重试"
REFRESH_LABEL_RE = r"^[CcＣ↻⟳⟲O0]$"

WM_MOUSEMOVE = m.WM_MOUSEMOVE
WM_LBUTTONDOWN = m.WM_LBUTTONDOWN
WM_LBUTTONUP = m.WM_LBUTTONUP
MK_LBUTTON = m.MK_LBUTTON


def log_info(msg: str) -> None:
    print(f"[captcha] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Data carriers
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class SliderWidget:
    """Client-pixel rectangles of the captcha widget's photo and slider track."""

    photo: tuple[int, int, int, int]   # x0, y0, x1, y1 (x1/y1 exclusive)
    track: tuple[int, int, int, int]   # x0, y0, x1, y1 (x1/y1 exclusive)
    handle: tuple[int, int]            # grab point of the slider handle, client px


@dataclass(slots=True)
class HoleGuess:
    """Horizontal offset the piece has to travel, plus the matching evidence."""

    dx: int
    x: int                 # hole left edge, photo-relative px
    y: int                 # hole top edge, photo-relative px
    residual: float
    bright_delta: float
    alpha: float
    confidence: str        # "strong" | "weak"


# ---------------------------------------------------------------------------
# Frame acquisition / OCR helpers
# ---------------------------------------------------------------------------
def fresh_frame(drv: m.MuvLuvWindowDriver, out_path: str | pathlib.Path | None = None) -> Image.Image:
    """Capture the *live* client frame.

    ``MuvLuvWindowDriver.capture_client`` prefers the WGC stream, which keeps serving the last
    composited frame while the window is occluded (observed: the captcha widget updated after a
    background click but the WGC stream kept the old bitmap). PrintWindow reflects the widget
    immediately, so the captcha path deliberately bypasses WGC.
    """
    img, _ = drv.capture_client(out_path, prefer_wgc=False)
    return img


def ocr_texts(drv: m.MuvLuvWindowDriver, img: Image.Image) -> tuple[list[dict], list[str]]:
    lines = drv.ocr(img)
    return lines, [ln["text"] for ln in lines]


def classify_texts(texts: list[str]) -> str:
    """Classify the login page state from OCR text.

    Returns one of:
      ``verified``  - the page reports a passed verification
      ``failed``    - the challenge reports a failed attempt
      ``challenge`` - the slider widget is waiting for a drag (hint text visible)
      ``waiting``   - the login page asks for verification but no hint is readable yet
      ``other``     - not a captcha gate (form / game / chooser)
    """
    flat = "".join(t.replace(" ", "") for t in texts).lower()
    if re.search(VERIFIED_RE, flat, re.IGNORECASE):
        return "verified"
    if re.search(SLIDER_HINT_RE, flat, re.IGNORECASE):
        return "challenge"
    if re.search(FAILED_RE, flat, re.IGNORECASE):
        return "failed"
    if re.search(r"请先通过验证|请完成验证|尚未验证|未验证|图像验证", flat, re.IGNORECASE):
        return "waiting"
    return "other"


def evaluate_post_drag(texts: list[str]) -> str:
    """State after a drag: ``verified`` / ``failed`` / ``pending``.

    Ordering matters: a passed challenge shows the success notice for a second before the panel
    collapses, while a rejected one shows 失败 and then reloads the slider hint.
    """
    flat = "".join(t.replace(" ", "") for t in texts).lower()
    if re.search(VERIFIED_RE, flat, re.IGNORECASE):
        return "verified"
    if re.search(r"(?:验证)?失败|未成功|验证错误|出错", flat, re.IGNORECASE):
        return "failed"
    # The captcha panel is gone: the page moved on, which only happens after a pass.
    if not re.search(r"图像验证", flat, re.IGNORECASE) and re.search(r"访客登入|登入|登录", flat, re.IGNORECASE):
        return "verified"
    return "pending"


def locate_refresh_icon(img: Image.Image, widget_photo: tuple[int, int, int, int]) -> tuple[float, float] | None:
    """Pixel-locate the circular-arrow refresh control in the card header.

    OCR never sees it (it is a glyph, not text), and the previous OCR/fallback guess landed 21 px
    left / 27 px low, i.e. entirely off the icon, so every refresh was a no-op. The icon is the
    only bright blob in the header band to the right of the title.
    """
    x0, y0, x1, _ = widget_photo
    band = (int(x0 + 0.55 * (x1 - x0)), int(y0 - 85), int(min(img.width, x1 + 45)), int(y0 - 18))
    gray = np.asarray(img.convert("L").crop(band)).astype(np.float32)
    if gray.size == 0:
        return None
    mask = (gray > 145).astype(np.float32)
    if mask.sum() < 30:
        return None
    h, w = mask.shape
    win = 26
    kh, kw = max(1, h - win + 1), max(1, w - win + 1)
    integral = mask.cumsum(axis=0).cumsum(axis=1)
    pad = np.zeros((h + 1, w + 1), dtype=np.float32)
    pad[1:, 1:] = integral
    sums = (pad[win:win + kh, win:win + kw] - pad[0:kh, win:win + kw]
            - pad[win:win + kh, 0:kw] + pad[0:kh, 0:kw])
    if sums.max() <= 0:
        return None
    by, bx = np.unravel_index(int(np.argmax(sums)), sums.shape)
    sub = mask[by:by + win, bx:bx + win]
    ys, xs = np.nonzero(sub)
    cx = band[0] + bx + float(xs.mean())
    cy = band[1] + by + float(ys.mean())
    return cx / img.width, cy / img.height



def find_refresh_button(lines: list[dict], widget_photo: tuple[int, int, int, int] | None = None,
                        img: Image.Image | None = None) -> tuple[float, float]:
    """Normalised (nx, ny) of the widget's refresh icon: pixels first, OCR glyph second."""
    if img is not None and widget_photo is not None:
        hit = locate_refresh_icon(img, widget_photo)
        if hit is not None:
            return hit
    x0, y0, x1, _ = widget_photo if widget_photo else (0, 0, 1280, 720)
    best = None
    for ln in lines:
        if not re.match(REFRESH_LABEL_RE, ln["text"].strip()):
            continue
        if not (x0 - 40 <= ln["cx"] <= x1 + 40 and y0 - 60 <= ln["cy"] <= y0 + 40):
            continue
        # Right-most "C"-like glyph on the widget header row is the refresh control.
        if best is None or ln["cx"] > best["cx"]:
            best = ln
    if best is not None:
        return best["nx"], best["ny"]
    return DEFAULT_REFRESH_NX, DEFAULT_REFRESH_NY


def refresh_captcha(drv: m.MuvLuvWindowDriver, lines: list[dict], *, settle_s: float = 1.6,
                    photo: tuple[int, int, int, int] | None = None,
                    img: Image.Image | None = None) -> dict:
    frame = img if img is not None else fresh_frame(drv)
    nx, ny = find_refresh_button(lines, photo, img=frame)
    receipt = drv.click_fg(nx, ny, hold_ms=55)  # this client drops posted clicks unless the pointer is parked
    time.sleep(settle_s)
    return {"click": receipt, "nx": nx, "ny": ny}


def reenter_guest_login(drv: m.MuvLuvWindowDriver, settle_s: float = 1.5) -> bool:
    """After a rejection the SDK sometimes collapses the challenge into an empty 图像验证 card and
    the refresh icon disappears with it. 返回 -> 访客登入 re-issues a fresh challenge."""
    for _ in range(2):
        lines = drv.ocr(fresh_frame(drv))
        ln_back = next((x for x in lines if "返回" in x["text"]), None)
        if ln_back is not None:
            drv.click_fg(ln_back["nx"], ln_back["ny"], hold_ms=60)
            time.sleep(settle_s)
        lines = drv.ocr(fresh_frame(drv))
        ln_guest = next((x for x in lines if "访客登入" in x["text"]), None)
        if ln_guest is None:
            continue
        drv.click_fg(ln_guest["nx"], max(0.48, ln_guest["ny"] - 0.04), hold_ms=65)
        time.sleep(1.8)
        if find_slider_widget(fresh_frame(drv)) is not None:
            return True
    return False


# ---------------------------------------------------------------------------
# Widget geometry
# ---------------------------------------------------------------------------
def widget_scale(widget: "SliderWidget") -> float:
    """Layout scale of the widget: 1.0 at the calibrated 200 px track, 1.25 when the page zooms."""
    return (widget.track[2] - widget.track[0]) / BASE_TRACK_W


def piece_size(widget: "SliderWidget") -> int:
    """Side length of the jigsaw piece at the widget's current layout scale."""
    return int(round(PIECE_W * widget_scale(widget)))


def piece_to_mouse_dx(dx_piece: float, widget: "SliderWidget") -> int:
    """Convert the piece's required travel into the mouse travel that produces it.

    The handle travels ``track_w - knob_w`` while the piece travels ``photo_w - piece_w``, so the
    piece lags the pointer by a constant factor. Measured on a real drag at 1.25 zoom: 148 px of
    pointer travel moved the piece exactly 129 px (0.872); the closed form below gives 0.867.
    """
    scale = widget_scale(widget)
    photo_w = widget.photo[2] - widget.photo[0]
    track_w = widget.track[2] - widget.track[0]
    piece_w = PIECE_W * scale
    gain = (photo_w - piece_w) / max(1.0, track_w - 0.4545 * piece_w)
    return int(round(dx_piece / max(0.5, gain)))


def find_slider_widget(img: Image.Image) -> SliderWidget | None:
    """Locate the slider track and the photo block that sits directly above it."""
    arr = np.asarray(img.convert("RGB")).astype(np.float32)
    height, width, _ = arr.shape
    lum = arr.mean(axis=2)
    sat = arr.max(axis=2) - arr.min(axis=2)

    # The track is a light band (white idle track or mint progress fill) 120-320 px wide.
    # It carries dark hint text ("向右滑动->"), so judge the band by light *coverage* of its
    # x-span rather than by one unbroken run.
    light = (lum > 145) & (sat < 130)
    candidates: list[tuple[int, int, int]] = []
    for y in range(max(0, TRACK_SEARCH_ROWS[0]), min(height, TRACK_SEARCH_ROWS[1])):
        xs = np.flatnonzero(light[y])
        if xs.size < TRACK_MIN_W // 2:
            continue
        # Split into clusters separated by > 60 px of non-light pixels (card gaps are wider).
        clusters: list[list[int]] = [[int(xs[0])]]
        for x in xs[1:]:
            if x - clusters[-1][-1] <= 60:
                clusters[-1].append(int(x))
            else:
                clusters.append([int(x)])
        best = None
        for cluster in clusters:
            x0, x1 = cluster[0], cluster[-1]
            span = x1 - x0 + 1
            coverage = len(cluster) / span
            if not (TRACK_MIN_W <= span <= TRACK_MAX_W and 300 <= x0 <= 950 and coverage >= 0.62):
                continue
            if best is None or span > best[1] - best[0]:
                best = (x0, x1)
        if best is not None:
            candidates.append((y, best[0], best[1]))
    if not candidates:
        return None

    # Group consecutive rows; the real track is the light band that ends on the dark card and
    # carries a tall photo above it. Pale photos contain light bands of their own, so both
    # structural checks are required rather than just "widest light band".
    bands: list[list[tuple[int, int, int]]] = []
    for row in candidates:
        if bands and row[0] - bands[-1][-1][0] <= 2:
            bands[-1].append(row)
        else:
            bands.append([row])
    bands = [b for b in bands if TRACK_MIN_H <= (b[-1][0] - b[0][0] + 1) <= TRACK_MAX_H]
    bands.sort(key=lambda b: (len(b), float(np.median([r[2] - r[1] for r in b]))), reverse=True)

    for band in bands:
        ty0, ty1 = band[0][0], band[-1][0]
        tx0 = int(np.median([r[1] for r in band]))
        tx1 = int(np.median([r[2] for r in band])) + 1
        below = arr[ty1 + 2:ty1 + 7, tx0:tx1]
        if below.size and float(below.mean()) > 95.0:
            continue  # photo content continues below -> this band is inside the photo

        # Photo block: walk up from the track, skip the dark gap, take the contiguous
        # non-background rows above it.
        bg = np.median(arr[max(0, ty0 - 40):max(1, ty0 - 8), max(0, tx0 - 80):max(1, tx0 - 16)].reshape(-1, 3), axis=0)
        diff = np.abs(arr[:, tx0:tx1] - bg).mean(axis=(1, 2))
        y = ty0 - 1
        while y > 0 and diff[y] < PHOTO_BG_DIFF:
            y -= 1
        photo_y1 = y
        while y > 0 and diff[y] >= PHOTO_BG_DIFF:
            y -= 1
        photo_y0 = y + 1
        if not (90 <= photo_y1 - photo_y0 <= 220):
            continue
        scale = (tx1 - tx0) / BASE_TRACK_W
        handle = (int(round(tx0 + 20 * scale)), (ty0 + ty1) // 2)
        return SliderWidget(photo=(tx0, photo_y0, tx1, photo_y1 + 1), track=(tx0, ty0, tx1, ty1 + 1), handle=handle)
    return None


def track_has_progress(img: Image.Image, widget: SliderWidget) -> bool:
    """True when the slider shows mint progress fill, i.e. a drag is in flight or was left open.

    The idle track is flat white (R≈G≈B); the progress fill and the handle are mint (G - R ≈ 30-60).
    A challenge where the handle rides the pointer cannot be solved by the "piece parked at the
    left edge" assumption, so the caller refreshes instead.
    """
    arr = np.asarray(img.crop(widget.track)).astype(np.float32)
    quarter = max(8, arr.shape[1] // 4)
    left = arr[:, :quarter]
    r, g = float(left[..., 0].mean()), float(left[..., 1].mean())
    return (g - r) > 12.0 and g > 150.0


def release_stuck_drag(drv: m.MuvLuvWindowDriver, widget: SliderWidget) -> dict | None:
    """Post a stray WM_LBUTTONUP so a half-finished drag cannot pin the handle to the pointer."""
    try:
        target_hwnd, lx, ly = drv._resolve_target_for_client_point(*widget.handle)
        m.user32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, m.make_lparam(lx, ly))
        return {"target_hwnd": target_hwnd, "local": [lx, ly]}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Hole localisation
# ---------------------------------------------------------------------------
def locate_hole(img: Image.Image, widget: SliderWidget, *, piece_w: int | None = None,
                piece_h: int | None = None) -> HoleGuess | None:
    """Find the jigsaw hole by matching the parked piece against every candidate offset.

    The hole is the piece's own pixels composited with white, so the piece matches the hole
    after a per-channel linear transform ``hole ≈ a * piece + b`` with a small ``a`` and a
    positive brightness delta. Everything else in the photo fails that fit.
    """
    piece_w = piece_w or piece_size(widget)
    piece_h = piece_h or piece_size(widget)
    x0, y0, x1, y1 = widget.photo
    photo = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
    ph_h, ph_w, _ = photo.shape
    if ph_h < piece_h + 4 or ph_w < piece_w * 3:
        return None

    n_px = piece_h * piece_w * 3
    start_x = piece_w + 6               # never match the piece itself
    xs = np.arange(start_x, ph_w - piece_w + 1)
    if xs.size < 8:
        return None

    best: tuple[float, int, int, float, float] | None = None
    scored: list[tuple[float, int, int, float, float]] = []
    for y in range(0, ph_h - piece_h + 1):
        piece = photo[y:y + piece_h, 0:piece_w]
        p_mean = float(piece.mean())
        p_sq = float((piece * piece).mean())
        p_var = p_sq - p_mean * p_mean
        if p_var < 1.0:
            continue
        strip = photo[y:y + piece_h]
        # sliding_window_view keeps the non-windowed axis (channels) before the window axes,
        # i.e. shape (1, W - PW + 1, 3, PH, PW) for a strip of exactly PH rows.
        views = np.lib.stride_tricks.sliding_window_view(strip, (piece_h, piece_w), axis=(0, 1))[0]
        windows = views[start_x:start_x + xs.size, :, :, :]
        q_mean = windows.mean(axis=(1, 2, 3))
        q_sq = (windows.astype(np.float32) ** 2).mean(axis=(1, 2, 3))
        piece_chw = np.transpose(piece, (2, 0, 1))
        qp = np.tensordot(windows, piece_chw, axes=([1, 2, 3], [0, 1, 2])) / n_px
        alpha = (qp - p_mean * q_mean) / p_var
        beta = q_mean - alpha * p_mean
        resid_sq = (q_sq - 2.0 * alpha * qp - 2.0 * beta * q_mean
                    + alpha * alpha * p_sq + 2.0 * alpha * beta * p_mean + beta * beta)
        resid = np.sqrt(np.clip(resid_sq, 0.0, None))
        for i in range(xs.size):
            a = float(alpha[i])
            d_mean = float(q_mean[i] - p_mean)
            r = float(resid[i])
            if d_mean < HOLE_MIN_BRIGHT_DELTA or not (0.0 < a < HOLE_MAX_ALPHA) or r > HOLE_MAX_RESIDUAL:
                continue
            scored.append((r, int(xs[i]), y, a, d_mean))
            if best is None or r < best[0]:
                best = (r, int(xs[i]), y, a, d_mean)
    if best is None:
        return None

    # A residual plateau is normal (the piece is 44 px wide); average the plateau for a stable edge.
    plateau = [s for s in scored if abs(s[1] - best[1]) <= 3 and abs(s[2] - best[2]) <= 3 and s[0] <= best[0] * 1.04]
    dx = int(round(float(np.median([s[1] for s in plateau])))) if plateau else best[1]
    confidence = "strong" if (best[0] <= 34.0 and best[4] >= 20.0) else "weak"
    return HoleGuess(dx=dx, x=best[1], y=best[2], residual=round(best[0], 2),
                     bright_delta=round(best[4], 1), alpha=round(best[3], 3), confidence=confidence)


# ---------------------------------------------------------------------------
# Human-like background drag
# ---------------------------------------------------------------------------
def _human_offsets(dx: int, steps: int) -> list[int]:
    """Ease-out offset sequence that ends exactly at ``dx`` (accelerating start, gentle stop)."""
    steps = max(6, steps)
    out: list[int] = []
    for i in range(1, steps + 1):
        t = i / steps
        eased = 1.0 - (1.0 - t) ** 2.4
        value = int(round(dx * eased))
        value = min(dx, max(0, value + random.choice((-1, 0, 0, 0, 1)) if i < steps else dx))
        if out and value < out[-1]:
            value = out[-1]
        out.append(value)
    out[-1] = dx
    return out


def drag_handle(drv: m.MuvLuvWindowDriver, widget: SliderWidget, dx: int, *, duration_ms: int | None = None,
                foreground: bool = False) -> dict:
    """Drag the slider handle ``dx`` client px to the right.

    Default mode posts mouse messages straight to the WebView child window: no focus change,
    no cursor movement, and the browser still receives a normal press/move/release sequence.
    ``foreground=True`` falls back to SendInput for cases where the window is already focused
    but background posting is ignored.
    """
    sx, sy = widget.handle
    duration = duration_ms or random.randint(620, 880)
    steps = max(10, duration // 28)
    offsets = _human_offsets(dx, steps)
    step_sleep = max(0.012, (duration / 1000.0) / max(1, len(offsets)))

    if foreground:
        geo = drv.get_geometry()
        ox, oy = geo["client_screen_origin"]
        cx1, cy1 = ox + sx, oy + sy
        cx2, cy2 = ox + sx + dx, oy + sy
        prev = m.POINT()
        m.user32.GetCursorPos(ctypes.byref(prev))
        m.user32.SetCursorPos(cx1, cy1)
        time.sleep(0.03)
        m.user32.mouse_event(m.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.07)
        for off in offsets:
            m.user32.SetCursorPos(cx1 + off, cy1 + (1 if random.random() < 0.2 else 0))
            time.sleep(step_sleep)
        time.sleep(random.uniform(0.07, 0.14))
        m.user32.mouse_event(m.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        m.user32.SetCursorPos(prev.x, prev.y)
        return {"mode": "fg_drag", "from": [cx1, cy1], "to": [cx2, cy2], "dx": dx}

    target_hwnd, lx, ly = drv._resolve_target_for_client_point(sx, sy)
    off_x, off_y = lx - sx, ly - sy
    user32 = m.user32
    user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, m.make_lparam(lx, ly))
    time.sleep(0.03)
    if not user32.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, m.make_lparam(lx, ly)):
        raise ctypes.WinError()
    time.sleep(0.05)
    for off in offsets:
        jitter_y = 1 if random.random() < 0.15 else 0
        user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON,
                            m.make_lparam(lx + off + off_x, ly + jitter_y + off_y))
        time.sleep(step_sleep)
    time.sleep(random.uniform(0.07, 0.14))
    end_lp = m.make_lparam(lx + dx + off_x, ly + off_y)
    user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON, end_lp)
    user32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, end_lp)
    return {"mode": "bg_drag", "target_hwnd": target_hwnd, "from": [sx, sy], "to": [sx + dx, sy], "dx": dx}


# ---------------------------------------------------------------------------
# Closed-loop servo: watch the piece while holding, release exactly on the hole
# ---------------------------------------------------------------------------
# Measured against a human drag that the SDK accepted (2026-11-26): the human released with the
# piece at photo x=92 while locate_hole() estimated the hole at x=95, so the estimator runs ~3 px
# to the right of the position the SDK accepts. The SDK's own tolerance is ~1-2 px, which is why
# blind drags to the estimate were rejected even at "0 px" by our own measure.
SERVO_BIAS_PX = 0.0        # the +3 "correction" came from one WEAK hole fit; strong fits align at 0
SERVO_MAX_RESIDUAL = 22.0   # only strong hole fits are worth a submission attempt
SERVO_SETTLE_PX = 0.6
SERVO_MIN_NCC = 0.62       # below this the piece track is unreliable -> refresh instead of dropping


def refine_hole(img: Image.Image, widget: SliderWidget, coarse: "HoleGuess",
                core: int = 31, pad_x: int = 9, pad_y: int = 7) -> "HoleGuess":
    """Sub-pixel refinement of the hole position around the coarse fit.

    The full 55x55 box is ~40% background (the silhouette is an irregular jigsaw shape with knobs),
    and that background pulls the fit by a couple of pixels on content-heavy photos. Re-fitting with
    a small core patch taken from the *centre* of the piece (guaranteed inside the silhouette) and
    then interpolating the residual parabola nails the horizontal edge.
    """
    piece = piece_size(widget)
    off = (piece - core) // 2
    x0, y0, x1, y1 = widget.photo
    photo = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
    ph_h, ph_w, _ = photo.shape
    if coarse.y < 0 or coarse.y + piece > ph_h:
        return coarse

    # Template = core of the parked piece (photo columns 0..piece at the piece's own row)
    tpl = photo[coarse.y + off:coarse.y + off + core, off:off + core]
    if tpl.shape[0] != core or tpl.shape[1] != core:
        return coarse
    tpl_mean = float(tpl.mean())
    tpl_sq = float((tpl * tpl).mean())
    tpl_var = max(1e-3, tpl_sq - tpl_mean * tpl_mean)
    n_px = core * core * 3

    xs = range(max(piece + 4, coarse.x - pad_x), min(ph_w - piece - 4, coarse.x + pad_x) + 1)
    ys = range(max(0, coarse.y - pad_y), min(ph_h - piece - 1, coarse.y + pad_y) + 1)
    scored: list[tuple[float, int, int]] = []
    for py in ys:
        for px in xs:
            win = photo[py + off:py + off + core, px + off:px + off + core]
            q_mean = float(win.mean())
            q_sq = float((win * win).mean())
            qp = float((win * tpl).sum()) / n_px
            a = (qp - tpl_mean * q_mean) / tpl_var
            b = q_mean - a * tpl_mean
            resid_sq = (q_sq - 2.0 * a * qp - 2.0 * b * q_mean
                        + a * a * tpl_sq + 2.0 * a * b * tpl_mean + b * b)
            scored.append((float(np.sqrt(max(0.0, resid_sq))), px, py))
    if not scored:
        return coarse
    scored.sort()
    best = scored[0]
    # Parabolic interpolation on the horizontal residual profile near the winner.
    same_row = [s for s in scored if s[2] == best[2] and abs(s[1] - best[1]) <= 1]
    dx_sub = float(best[1])
    if len(same_row) == 3:
        r_minus, r_0, r_plus = sorted(same_row, key=lambda s: s[1])[0][0], best[0], sorted(
            same_row, key=lambda s: s[1])[2][0]
        denom = (r_minus - 2 * r_0 + r_plus)
        if abs(denom) > 1e-6:
            dx_sub = best[1] + 0.5 * (r_minus - r_plus) / denom
    return HoleGuess(dx=round(dx_sub, 2), x=best[1], y=best[2], residual=round(best[0], 2),
                     bright_delta=coarse.bright_delta, alpha=coarse.alpha,
                     confidence=coarse.confidence)


def locate_hole_sharp(img: Image.Image, widget: SliderWidget) -> "HoleGuess | None":
    """Coarse content fit + core-window sub-pixel refinement."""
    coarse = locate_hole(img, widget)
    if coarse is None:
        return None
    return refine_hole(img, widget, coarse)


# ---------------------------------------------------------------------------
# Rim (outline) locator - the production default
# ---------------------------------------------------------------------------
# Why not content matching: the hole is NOT the piece's pixels whitened. Measured on recorded
# ground truth, ncc(parked piece, hole) = 0.10 while ncc(parked piece, placed piece) = 0.83, and
# the hole is a different render (mean 207/std 47 vs 169/59: heavy wash, contrast flattened).
# The only structure the hole shares with the piece is its bright outline. So the template here is
# the *outline* of the current challenge's parked piece (high-pass brightness, concentrated on the
# box border), correlated against the high-pass map of the photo. Verified against three human
# drags that the SDK accepted: errors -0.5 / +0.1 px, i.e. on the outline itself.
RIM_SIGMA = 2.0          # the rim is ~2 px thick
RIM_TOP_FRAC = 0.25      # template keeps the strongest quarter of the patch
RIM_ROW_LO_FRAC = 0.21   # parked-piece row band, as a fraction of photo height
RIM_ROW_HI_FRAC = 0.50   # observed rows 47..75 in a 169 px photo
RIM_ROW_X_MAX = 10
RIM_Y_TOL = 2            # the hole's row is the piece's row +-2
RIM_MIN_MARGIN = 25.0    # best peak must beat the best peak 8 px away by this much


def _rim_hp(photo_rgb: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(photo_rgb, cv2.COLOR_RGB2GRAY)
    return np.clip(g - cv2.GaussianBlur(g, (0, 0), RIM_SIGMA), 0, None).astype(np.float32)


def _rim_piece_row(hp: np.ndarray, piece: int) -> tuple[float, int]:
    """Row of the parked piece: brightness hugging all four sides of a piece-sized box.

    Constrained to the band where every recorded piece sat (47..75 of 169); the unconstrained
    search drifted to row 23 / 95 on an over-washed photo.
    """
    ph_h = hp.shape[0]
    lo = int(RIM_ROW_LO_FRAC * ph_h)
    hi = min(int(RIM_ROW_HI_FRAC * ph_h), ph_h - piece)
    best = None
    for y0 in range(lo, hi + 1):
        for x0 in range(0, RIM_ROW_X_MAX + 1):
            top = hp[y0:y0 + 3, x0 + 5:x0 + piece - 5].mean()
            bot = hp[y0 + piece - 3:y0 + piece, x0 + 5:x0 + piece - 5].mean()
            left = hp[y0 + 5:y0 + piece - 5, x0:x0 + 3].mean()
            right = hp[y0 + 5:y0 + piece - 5, x0 + piece - 3:x0 + piece].mean()
            parts = np.array([top, bot, left, right], dtype=np.float32)
            score = float(parts.mean() - 0.5 * parts.std())
            if best is None or score > best[0]:
                best = (score, y0)
    return (best[0], best[1]) if best else (0.0, 0)


def _rim_template(hp: np.ndarray, row: int, piece: int) -> np.ndarray:
    """Outline of the parked piece, taken at the photo's left edge.

    Anchoring at the left edge (not at the detected piece x) keeps the match coordinate directly
    comparable with the drag distance: a match at x means "the piece's sprite sits at x".
    """
    patch = hp[row:row + piece, 0:piece]
    thr = float(np.quantile(patch, 1.0 - RIM_TOP_FRAC))
    w = np.where(patch >= thr, patch, 0.0).astype(np.float32)
    norm = float(np.sqrt((w * w).sum()))
    return np.ascontiguousarray(w / norm if norm > 1e-9 else w, dtype=np.float32)


def locate_hole_rim(img: Image.Image, widget: SliderWidget) -> "HoleGuess | None":
    """Find the hole by matching the parked piece's bright outline.

    Content matching cannot work here: the hole is a different render (heavily washed, contrast
    flattened - ncc(piece, hole) = 0.10 vs 0.83 for the piece against its own placed copy). The
    outline is the only shared structure, so this matches the outline: high-pass brightness of the
    piece's rim, correlated at the piece's row. Ground truth from three human drags the SDK
    accepted: -0.5 px / +0.1 px.
    """
    piece = piece_size(widget)
    photo = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
    ph_h, ph_w, _ = photo.shape
    if ph_h < piece * 2 or ph_w < piece * 3:
        return None
    hp = _rim_hp(photo)
    squareness, row = _rim_piece_row(hp, piece)
    tpl = _rim_template(hp, row, piece)

    ph, pw = tpl.shape
    best: tuple[float, float, int, int] | None = None
    peaks: list[tuple[float, int, int]] = []
    for y in range(max(0, row - RIM_Y_TOL), min(ph_h - ph, row + RIM_Y_TOL) + 1):
        band = hp[y:y + ph]
        for x in range(piece + 8, ph_w - pw + 1):
            val = float((band[:, x:x + pw] * tpl).sum())
            peaks.append((val, x, y))
            if best is None or val > best[0]:
                best = (val, x, y)
    if best is None:
        return None

    val, x, y = best
    xf = float(x)
    band = hp[y:y + ph]
    lo = float((band[:, x - 1:x - 1 + pw] * tpl).sum()) if x > 0 else val
    hi = float((band[:, x + 1:x + 1 + pw] * tpl).sum()) if x + 1 + pw <= ph_w else val
    den = lo - 2 * val + hi
    if abs(den) > 1e-9:
        xf = x + 0.5 * (lo - hi) / den

    # margin against the strongest peak that is far enough away to be a different hypothesis
    runner = max((p for p in peaks if abs(p[1] - x) > 8), key=lambda p: p[0], default=(0.0, x, y))
    margin = val - runner[0]
    conf = "rim-strong" if margin >= RIM_MIN_MARGIN else "rim-weak"
    return HoleGuess(dx=round(xf, 2), x=x, y=y, residual=round(val, 1),
                     bright_delta=round(squareness, 2), alpha=round(margin, 1), confidence=conf)



def drag_continuous_to_hole(drv: m.MuvLuvWindowDriver, widget: SliderWidget, hole: "HoleGuess",
                            *, bias: float = SERVO_BIAS_PX, duration_ms: int = 700,
                            trace=None) -> dict:
    """One continuous human-speed drag, released exactly on the estimated hole.

    Verified better than the closed-loop servo: holding the button still for ~0.4 s twice while
    sampling frames looks like a bot and the SDK rejects the submission even when the piece lands
    within 0.6 px. Here the cursor never stops moving while the button is down.
    """
    geo = drv.get_geometry()
    ox, oy = geo["client_screen_origin"]
    hx, hy = widget.handle
    target_hwnd, lx, ly = drv._resolve_target_for_client_point(hx, hy)
    off_x, off_y = lx - hx, ly - hy
    u = m.user32
    target = hole.dx - bias
    mouse_dx = max(20, int(round(target / 0.875)))
    receipt = {"mode": "continuous", "hole_dx": hole.dx, "bias": bias,
               "target_piece_x": round(target, 2), "mouse_dx": mouse_dx,
               "duration_ms": duration_ms, "residual": hole.residual}

    prev = m.POINT()
    u.GetCursorPos(ctypes.byref(prev))
    u.SetCursorPos(ox + hx, oy + hy)
    time.sleep(0.05)
    u.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, m.make_lparam(lx, ly))
    time.sleep(0.03)
    if trace is not None:
        trace.snap("drag-before-down",
                   note=f"handle client({hx},{hy}) target piece x={target:.1f} mouse={mouse_dx} hole={hole.dx}")
        trace.event("drag_down", handle=[hx, hy], hwnd=target_hwnd, lparam=[lx, ly],
                    hole=hole.dx, target_piece_x=round(target, 2), mouse_dx=mouse_dx)
    u.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, m.make_lparam(lx, ly))
    time.sleep(0.08)
    steps = max(12, duration_ms // 30)
    t0 = time.perf_counter()
    released = False
    try:
        for i in range(1, steps + 1):
            t = i / steps
            cur = int(round(mouse_dx * (1 - (1 - t) ** 2.2)))   # fast start, gentle stop
            u.SetCursorPos(ox + hx + cur, oy + hy)
            u.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON,
                           m.make_lparam(lx + cur + off_x, ly + off_y))
            left = t0 + (duration_ms / 1000.0) * t - time.perf_counter()
            if left > 0:
                time.sleep(left)
        time.sleep(random.uniform(0.10, 0.18))
        if trace is not None:
            trace.snap("drag-before-release", note=f"mouse={mouse_dx} target piece x={target:.1f}")
            trace.event("drag_release", mouse=mouse_dx, target_piece_x=round(target, 2), hole=hole.dx)
        u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0,
                       m.make_lparam(lx + mouse_dx + off_x, ly + off_y))
        released = True
        receipt["ok"] = True
        return receipt
    finally:
        if not released:
            u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0,
                           m.make_lparam(lx + mouse_dx + off_x, ly + off_y))
        time.sleep(0.05)
        u.SetCursorPos(prev.x, prev.y)


def drag_human_like(drv: m.MuvLuvWindowDriver, widget: SliderWidget, hole: "HoleGuess",
                    *, bias: float = SERVO_BIAS_PX, trace=None) -> dict:
    """A drag that looks like a hand: grip dwell, uneven speed, micro-pauses, aim correction.

    Reason for this variant: the rejection text does not distinguish "landed wrong" from "flagged as
    a script", and our earlier drops used a perfectly smooth ease-out with a constant 0.12 s settle
    and identical timing every attempt - a textbook bot signature. Everything here perturbs the
    *motion*, never the final position: the cursor still stops exactly on the estimated hole.
    """
    geo = drv.get_geometry()
    drv.ensure_foreground()          # the client resolves hits from the real pointer: it must be on top
    ox, oy = geo["client_screen_origin"]
    hx, hy = widget.handle
    target_hwnd, lx, ly = drv._resolve_target_for_client_point(hx, hy)
    off_x, off_y = lx - hx, ly - hy
    u = m.user32

    target = hole.dx - bias
    mouse_dx = max(20, int(round(target / 0.875)))
    duration_ms = random.randint(950, 1350)
    steps = max(16, duration_ms // 26)
    receipt = {"mode": "human_like", "hole_dx": hole.dx, "bias": bias,
               "target_piece_x": round(target, 2), "mouse_dx": mouse_dx,
               "duration_ms": duration_ms, "residual": hole.residual}

    prev = m.POINT()
    u.GetCursorPos(ctypes.byref(prev))

    def move(cur_x: int, cur_y: int, down: bool) -> None:
        u.SetCursorPos(ox + hx + cur_x, oy + hy + cur_y)
        u.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON if down else 0,
                       m.make_lparam(lx + cur_x + off_x, ly + cur_y + off_y))

    # 1) travel to the handle like a hand, not teleport
    approach = [(random.randint(-6, -2), random.randint(-2, 2)), (0, 0)]
    for ax, ay in approach:
        move(ax, ay, False)
        time.sleep(random.uniform(0.04, 0.09))
    time.sleep(random.uniform(0.15, 0.30))

    if trace is not None:
        trace.snap("drag-before-down",
                   note=f"handle client({hx},{hy}) target piece x={target:.1f} mouse={mouse_dx}")
        trace.event("drag_down", handle=[hx, hy], hwnd=target_hwnd, lparam=[lx, ly],
                    hole=hole.dx, target_piece_x=round(target, 2), mouse_dx=mouse_dx)
    u.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, m.make_lparam(lx, ly))

    # 2) grip dwell with two tiny settling nudges
    for jx, jy in ((1, 0), (0, 1), (0, 0)):
        time.sleep(random.uniform(0.05, 0.09))
        move(jx, jy, True)

    # 3) uneven travel: eased path + slow random walk + two micro pauses + vertical wobble
    ys = 0.0
    wobble_dir = random.choice((-1, 1))
    pause_at = {int(steps * random.uniform(0.25, 0.4)), int(steps * random.uniform(0.6, 0.8))}
    t0 = time.perf_counter()
    cur_prev = 0
    for i in range(1, steps + 1):
        t = i / steps
        # slow-in, slow-out, with a slightly different exponent each run
        base = target * (1 - (1 - t) ** random.uniform(2.0, 2.6))
        base = target * (1 - (1 - t) ** 2.3) if i == 1 else base
        jitter = random.choice((-1, 0, 0, 0, 0, 1))
        cur = int(round(base)) + (jitter if i < steps - 2 else 0)
        cur = max(cur_prev, min(mouse_dx, cur)) if i > steps * 0.5 else cur
        cur_prev = cur
        ys = max(-2.0, min(2.0, ys + wobble_dir * random.uniform(0.0, 0.6)))
        if random.random() < 0.15:
            wobble_dir *= -1
        move(cur, int(round(ys)), True)
        dt = (duration_ms / 1000.0) / steps * random.uniform(0.6, 1.5)
        if i in pause_at:
            dt += random.uniform(0.03, 0.07)
        left = t0 + dt - time.perf_counter()
        if left > 0:
            time.sleep(min(left, 0.08))
    # 4) final 1 px creep onto the exact target, the way a hand settles
    cur_prev = int(round(cur_prev))
    for step in range(cur_prev, mouse_dx + 1):
        move(step, 0, True)
        time.sleep(random.uniform(0.012, 0.030))

    released = False
    try:
        time.sleep(random.uniform(0.05, 0.11))
        if trace is not None:
            trace.snap("drag-before-release", note=f"mouse={mouse_dx} target piece x={target:.1f}")
            trace.event("drag_release", mouse=mouse_dx, target_piece_x=round(target, 2), hole=hole.dx)
        u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0,
                       m.make_lparam(lx + mouse_dx + off_x, ly + off_y))
        released = True
        receipt["ok"] = True
        receipt["final_cursor"] = [mouse_dx, 0]
        return receipt
    finally:
        if not released:
            u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0,
                           m.make_lparam(lx + mouse_dx + off_x, ly + off_y))
        time.sleep(0.05)
        u.SetCursorPos(prev.x, prev.y)


def piece_template(img: Image.Image, widget: SliderWidget, hole: "HoleGuess") -> tuple[np.ndarray, int, int]:
    """The parked piece's own pixels: photo patch at the piece row, left edge."""
    pw = piece_size(widget)
    photo = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
    dy = hole.y
    return photo[dy:dy + pw, 0:pw].copy(), dy, pw


def track_piece_x(img: Image.Image, widget: SliderWidget, template: np.ndarray, dy: int) -> tuple[float, float]:
    """Sub-pixel x of the moving piece inside the photo, plus the NCC of that match."""
    photo = np.asarray(img.convert("RGB").crop(widget.photo)).astype(np.float32)
    th, tw, _ = template.shape
    t = template - template.mean()
    tn = float(np.sqrt((t * t).sum())) + 1e-6
    best = None
    row: dict[int, float] = {}
    for y in range(max(0, dy - 2), min(photo.shape[0] - th + 1, dy + 3)):
        for x in range(0, photo.shape[1] - tw + 1):
            win = photo[y:y + th, x:x + tw]
            wn = win - win.mean()
            ncc = float((t * wn).sum()) / (tn * (float(np.sqrt((wn * wn).sum())) + 1e-6))
            if y == dy:
                row[x] = ncc
            if best is None or ncc > best[0]:
                best = (ncc, x)
    ncc, x = best
    if (x - 1) in row and (x + 1) in row:
        a, b, c = row[x - 1], row[x], row[x + 1]
        den = a - 2 * b + c
        if abs(den) > 1e-9:
            x = x + 0.5 * (a - c) / den
    return float(x), float(ncc)


def servo_drag_to_hole(
    drv: m.MuvLuvWindowDriver,
    widget: SliderWidget,
    hole: "HoleGuess",
    *,
    bias: float = SERVO_BIAS_PX,
    template_img: Image.Image | None = None,
    trace=None,
) -> dict:
    """Drag the handle until the piece is measured on the hole, then release.

    Delivery recipe verified on this client: the hit position comes from the REAL cursor while the
    button events come from posted window messages, so the cursor is parked on the handle and
    travels with it (and is put back afterwards). The window therefore has to be fully on-screen.
    """
    geo = drv.get_geometry()
    cw, ch = geo["client_size"]
    ox, oy = geo["client_screen_origin"]
    hx, hy = widget.handle
    target_hwnd, lx, ly = drv._resolve_target_for_client_point(hx, hy)
    off_x, off_y = lx - hx, ly - hy
    u = m.user32

    base = template_img or fresh_frame(drv)
    template, dy, _ = piece_template(base, widget, hole)
    target_x = hole.dx - bias

    prev = m.POINT()
    u.GetCursorPos(ctypes.byref(prev))
    state = {"mouse": 0}
    receipt = {"bias": bias, "target_piece_x": target_x, "hole_dx": hole.dx,
               "residual": hole.residual, "confidence": hole.confidence, "samples": []}

    def move_to(mouse: int, steps: int = 4) -> None:
        start = state["mouse"]
        for k in range(1, steps + 1):
            cur = int(round(start + (mouse - start) * k / steps))
            u.SetCursorPos(ox + hx + cur, oy + hy)
            u.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON,
                           m.make_lparam(lx + cur + off_x, ly + off_y))
            if trace is not None:
                cur_pt = m.POINT()
                u.GetCursorPos(ctypes.byref(cur_pt))
                trace.event("servo_step", mouse=cur, wanted_cursor=[ox + hx + cur, oy + hy],
                            actual_cursor=[cur_pt.x, cur_pt.y],
                            clamped=(cur_pt.x != ox + hx + cur or cur_pt.y != oy + hy),
                            lparam=[lx + cur + off_x, ly + off_y])
            time.sleep(0.03)
        state["mouse"] = mouse
        time.sleep(0.18)

    u.SetCursorPos(ox + hx, oy + hy)
    time.sleep(0.06)
    u.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, m.make_lparam(lx, ly))
    time.sleep(0.03)
    if trace is not None:
        trace.snap("servo-before-down", capture=lambda: base,
                   note=f"handle client({hx},{hy}) screen({ox + hx},{oy + hy}) hole dx={hole.dx} bias={bias} target={target_x}")
        trace.event("servo_down", handle_client=[hx, hy], handle_screen=[ox + hx, oy + hy],
                    hwnd=target_hwnd, lparam=[lx, ly], off=[off_x, off_y],
                    hole=hole.dx, target_piece_x=target_x, template_dy=dy)
    u.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, m.make_lparam(lx, ly))
    time.sleep(0.07)
    released = False
    try:
        samples = []
        for mouse in (40, 80):
            move_to(mouse)
            frame = fresh_frame(drv)
            px, ncc = track_piece_x(frame, widget, template, dy)
            samples.append((mouse, px, ncc))
            receipt["samples"].append({"mouse": mouse, "piece_x": round(px, 2), "ncc": round(ncc, 3)})
            if trace is not None:
                trace.snap(f"servo-sample-m{mouse}", capture=lambda: frame,
                           note=f"piece x={px:.2f} ncc={ncc:.2f} mouse={mouse}")
                trace.event("servo_sample", mouse=mouse, piece_x=round(px, 2), ncc=round(ncc, 3))
            log_info(f"servo: mouse {mouse}px -> piece x={px:.1f} (ncc {ncc:.2f})")

        # If the piece never leaves the left edge the template is wrong (bad hole row): bail out
        # instead of burning a submission on a blind drop.
        if all(s[1] < 1.5 for s in samples) or min(s[2] for s in samples) < SERVO_MIN_NCC:
            receipt["ok"] = False
            receipt["reason"] = "piece_not_tracked"
            log_info("servo: 拼图块未能跟踪，放弃本次拖动（换题重来）。")
            return receipt

        gain = (samples[-1][1] - samples[0][1]) / max(1.0, samples[-1][0] - samples[0][0])
        if not (0.5 < gain < 1.5):
            gain = 0.875
        receipt["gain"] = round(gain, 4)

        for _ in range(4):
            px, ncc = track_piece_x(fresh_frame(drv), widget, template, dy)
            gap = target_x - px
            log_info(f"servo: piece x={px:.1f} gap={gap:+.1f}")
            if abs(gap) <= SERVO_SETTLE_PX:
                break
            step = int(round(gap / gain)) or (1 if gap > 0 else -1)
            move_to(state["mouse"] + step, steps=3)

        frame = fresh_frame(drv)
        px, ncc = track_piece_x(frame, widget, template, dy)
        receipt["final_piece_x"] = round(px, 2)
        receipt["final_ncc"] = round(ncc, 3)
        receipt["final_mouse"] = state["mouse"]
        log_info(f"servo: 松手于 piece x={px:.1f}（目标 {target_x:.1f}，缺口估计 {hole.dx}）")
        if trace is not None:
            trace.snap("servo-before-release", capture=lambda: frame,
                       note=f"final piece x={px:.2f} ncc={ncc:.2f} mouse={state['mouse']} target={target_x}")
            trace.event("servo_release", final_piece_x=round(px, 2), final_ncc=round(ncc, 3),
                        mouse=state["mouse"], target_piece_x=target_x, hole_dx=hole.dx)
        u.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON,
                       m.make_lparam(lx + state["mouse"] + off_x, ly + off_y))
        time.sleep(random.uniform(0.10, 0.16))
        u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0,
                       m.make_lparam(lx + state["mouse"] + off_x, ly + off_y))
        released = True
        receipt["ok"] = True
        return receipt
    finally:
        if not released:
            u.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, m.make_lparam(lx + state["mouse"] + off_x, ly + off_y))
        time.sleep(0.05)
        u.SetCursorPos(prev.x, prev.y)


# ---------------------------------------------------------------------------
# Verification / orchestration
# ---------------------------------------------------------------------------
SUBMIT_LABEL_RE = r"^(?:登入|登录|login|signin)$"


def submit_button(lines: list[dict]) -> dict | None:
    """The ordinary 登入 button of the guest-login form."""
    for ln in lines:
        if not (0.55 <= ln["ny"] <= 0.78 and 0.3 <= ln["nx"] <= 0.7):
            continue
        if re.match(SUBMIT_LABEL_RE, ln["text"].replace(" ", ""), re.IGNORECASE):
            return ln
    return None


def submit_fill(img: Image.Image, lines: list[dict]) -> str:
    """Fill colour beside the 登入 label: 'enabled' (rose pink) / 'disabled' / 'unknown'.

    This is the pass signal for the slider: no "验证成功" toast ever appears. When the SDK accepts
    the drop, the 登入 button flips from #bdbdbd grey to EROLABS rose pink while 请先通过验证 is
    still on screen -- so the button colour, not any text, tells us the challenge is done.
    """
    btn = submit_button(lines)
    if btn is None or not btn.get("bbox"):
        return "unknown"
    left, top, right, bottom = btn["bbox"]
    height = round(bottom - top)
    if height <= 0:
        return "unknown"
    middle = round((top + bottom) / 2)
    radius = max(1, height // 5)
    fills = []
    for x in (round(left - height), round(right + height)):
        box = (x - radius, middle - radius, x + radius + 1, middle + radius + 1)
        if box[0] < 0 or box[1] < 0 or box[2] > img.width or box[3] > img.height:
            return "unknown"
        fills.append(ImageStat.Stat(img.crop(box).convert("RGB")).median)
    if all(r > 150 and r - g > 65 and b - g > 30 and r - b > 25 for r, g, b in fills):
        return "enabled"
    if all(all(abs(c - 189) <= 16 for c in colour) for colour in fills):
        return "disabled"
    return "unknown"


def wait_for_captcha_result(drv: m.MuvLuvWindowDriver, *, deadline_s: float = 5.0,
                            poll_s: float = 0.3, trace=None) -> dict:
    """Poll until the challenge passes (登入 button turns pink), is rejected, or time runs out."""
    end = time.monotonic() + deadline_s
    last: dict = {"state": "pending", "texts": [], "fill": "unknown"}
    poll = 0
    while time.monotonic() < end:
        time.sleep(poll_s)
        poll += 1
        img = fresh_frame(drv)
        lines, texts = ocr_texts(drv, img)
        fill = submit_fill(img, lines)
        state = evaluate_post_drag(texts)
        if trace is not None:
            trace.snap(f"verdict-{poll:02d}-{state}", capture=lambda: img, note=f"poll fill={fill}")
            trace.event("verdict_poll", poll=poll, state=state, fill=fill, texts=texts[:6])
        if fill == "enabled":
            last = {"state": "verified", "texts": texts, "fill": fill}
            return last
        last = {"state": state, "texts": texts, "fill": fill}
        if state in ("verified", "failed"):
            if state == "failed":
                last.update(failure_caption(drv, img))
            return last
    return last


def failure_caption(drv: m.MuvLuvWindowDriver, img: Image.Image) -> dict:
    """Read the rejection text *verbatim*, from both places the SDK puts it.

    The SDK announces a rejection twice: the slider track turns into `失败` immediately, and one
    poll later a red banner reads `图形验证未成功。` over the photo. Both are read at 2x and stored
    with a red-pixel count, so a *third*, different wording - the one that would mark "flagged as
    non-human" rather than "landed wrong" - cannot slip through unnoticed.
    """
    banner = img.crop((450, 100, 830, 185)).resize((1140, 255), Image.LANCZOS)
    track = img.crop((515, 440, 765, 500)).resize((750, 180), Image.LANCZOS)
    arr = np.asarray(img.convert("RGB")).astype(np.int16)
    red_px = int(((arr[:, :, 0] > 140) & (arr[:, :, 1] < 95) & (arr[:, :, 2] < 95)).sum())
    out: dict = {"caption_red_px": red_px}
    for name, band in (("caption", banner), ("track", track)):
        try:
            out[name] = "".join(ln["text"] for ln in drv.ocr(band))
        except Exception:
            out[name] = ""
    return out


def solve_slider_captcha(drv: m.MuvLuvWindowDriver, *, max_attempts: int = 4,
                         frame_dir: str | pathlib.Path | None = None, ledger=None,
                         dry_run: bool = False, foreground: bool = False,
                         settle_s: float = 1.6, trace=None) -> dict:
    """Solve the slider captcha, retrying with a refreshed challenge when a drag is rejected."""
    result: dict = {"solved": False, "attempts": [], "state": "unknown"}
    save_dir = pathlib.Path(frame_dir) if frame_dir else None

    def record(kind: str, payload: dict) -> None:
        if ledger is not None:
            try:
                ledger.append(kind, payload)
            except Exception:
                pass

    def save(img: Image.Image, name: str) -> None:
        if save_dir is None:
            return
        try:
            save_dir.mkdir(parents=True, exist_ok=True)
            img.save(save_dir / name)
        except Exception:
            pass

    for attempt in range(1, max_attempts + 1):
        img = fresh_frame(drv)
        lines, texts = ocr_texts(drv, img)
        state = classify_texts(texts)
        save(img, f"captcha-attempt-{attempt:02d}-start.png")
        if submit_fill(img, lines) == "enabled" or state == "verified":
            result.update(solved=True, state="verified")
            return result
        if state not in ("challenge", "waiting", "failed"):
            # No captcha gate on screen (login form / game / chooser): nothing to solve here.
            log_info(f"页面状态 {state}，不处理滑块。")
            result["state"] = state
            return result
        if state == "failed":
            # A rejected challenge reloads itself with a fresh photo, but the "失败" caption lingers
            # for a couple of seconds and keeps classify_texts at "failed". Refresh and re-read a few
            # times instead of giving up: the caption never blocks input by itself.
            for _ in range(3):
                refresh_captcha(drv, lines)
                if trace is not None:
                    trace.snap(f"refresh-{attempt:02d}", note="refresh after rejection")
                img = fresh_frame(drv)
                lines, texts = ocr_texts(drv, img)
                state = classify_texts(texts)
                if submit_fill(img, lines) == "enabled" or state == "verified":
                    result.update(solved=True, state="verified")
                    return result
                if state != "failed":
                    break
            if state not in ("challenge", "waiting", "failed"):
                log_info(f"刷新后页面状态 {state}，不处理滑块。")
                result["state"] = state
                return result

        widget = find_slider_widget(img)
        if widget is None:
            log_info("未定位到验证码滑块，刷新/重进游客登入重试。")
            refresh_captcha(drv, lines)
            if find_slider_widget(fresh_frame(drv)) is None:
                reenter_guest_login(drv)
            record("captcha_widget_missing", {"attempt": attempt})
            continue

        # A challenge left mid-drag (mint progress fill / missing hint text) cannot be solved by
        # the "piece parked at the left edge" assumption: release the stray press and reload.
        if track_has_progress(img, widget):
            log_info("滑块处于拖动中/残留进度状态，先释放并刷新验证码。")
            release_stuck_drag(drv, widget)
            record("captcha_stuck_drag_released", {"attempt": attempt, "widget": dataclasses.asdict(widget)})
            refresh_captcha(drv, lines, photo=widget.photo)
            img = fresh_frame(drv)
            lines, texts = ocr_texts(drv, img)
            if classify_texts(texts) == "verified":
                result.update(solved=True, state="verified")
                return result
            widget = find_slider_widget(img)
            if widget is None:
                continue

        guess = locate_hole_rim(img, widget) if cv2 is not None else None
        locator = "rim"
        if guess is None:
            guess = locate_hole(img, widget)
            locator = "content"
        if guess is None or guess.dx < DRAG_MIN_PX:
            log_info("未能识别拼图缺口，刷新重试。")
            refresh_captcha(drv, lines, photo=widget.photo)
            record("captcha_hole_missing", {
                "attempt": attempt, "widget": {"photo": widget.photo, "track": widget.track},
                "guess": None if guess is None else dataclasses.asdict(guess),
            })
            continue

        log_info(f"[{locator}] 缺口定位 dx={guess.dx}px(拼图) 置信度={guess.confidence} "
                 f"score={guess.residual} conc={guess.bright_delta} margin={guess.alpha}")
        dx_mouse = piece_to_mouse_dx(guess.dx, widget)
        log_info(f"换算成鼠标位移 {dx_mouse}px（拼图/鼠标 ≈ {guess.dx / max(1, dx_mouse):.2f}）")
        record("captcha_hole_located", {
            "attempt": attempt, "dx": guess.dx, "dx_mouse": dx_mouse,
            "locator": locator,
            "confidence": guess.confidence,
            "residual": guess.residual, "bright_delta": guess.bright_delta, "alpha": guess.alpha,
            "widget": {"photo": widget.photo, "track": widget.track, "handle": widget.handle},
        })
        if dry_run:
            result.update(state="dry_run", guess=dataclasses.asdict(guess), dx_mouse=dx_mouse)
            return result

        # A bad fit means the template landed on the wrong patch of the photo; dragging it burns a
        # submission (the SDK counts rejections) for nothing, so swap the challenge instead.
        weak = (guess.confidence == "rim-weak") if locator == "rim" else (guess.residual > SERVO_MAX_RESIDUAL)
        if weak and attempt < max_attempts:
            log_info(f"缺口定位不可靠（{guess.confidence} score={guess.residual} "
                     f"conc={guess.bright_delta} margin={guess.alpha}），刷新换一道题。")
            record("captcha_hole_weak_refresh", {"attempt": attempt, "locator": locator,
                                                 "residual": guess.residual,
                                                 "bright_delta": guess.bright_delta,
                                                 "alpha": guess.alpha})
            refresh_captcha(drv, lines, photo=widget.photo, settle_s=settle_s)
            continue

        receipt = drag_human_like(drv, widget, guess, trace=trace)
        if not receipt.get("ok"):
            record("captcha_drag_aborted", {"attempt": attempt, **receipt})
            refresh_captcha(drv, lines, photo=widget.photo, settle_s=settle_s)
            continue
        post = wait_for_captcha_result(drv, trace=trace)
        save(fresh_frame(drv), f"captcha-attempt-{attempt:02d}-after.png")
        attempt_rec = {"attempt": attempt, "dx": guess.dx, "servo": receipt, "post": post}
        result["attempts"].append(attempt_rec)
        record("captcha_drag_attempt", attempt_rec)
        log_info(f"伺服拖动 -> {post['state']} (登入按钮 {post.get('fill')})")

        if post["state"] == "verified" or post.get("fill") == "enabled":
            result.update(solved=True, state="verified")
            log_info("滑块验证通过。")
            return result

        # Rejected: pause like a person would, then take a fresh challenge.
        time.sleep(random.uniform(2.0, 4.5))
        refresh_captcha(drv, lines, photo=widget.photo, settle_s=settle_s)

    result["state"] = "exhausted"
    return result


# ---------------------------------------------------------------------------
# Diagnostics (offline frame analysis)
# ---------------------------------------------------------------------------
def diagnose_frame(frame_path: str | pathlib.Path, out_dir: str | pathlib.Path | None = None) -> dict:
    img = Image.open(frame_path).convert("RGB")
    widget = find_slider_widget(img)
    report: dict = {"frame": str(frame_path), "size": list(img.size), "widget": None, "hole": None}
    if widget is None:
        return report
    report["widget"] = {"photo": list(widget.photo), "track": list(widget.track), "handle": list(widget.handle)}
    guess = locate_hole(img, widget)
    if guess is not None:
        report["hole"] = {"dx": guess.dx, "x": guess.x, "y": guess.y, "residual": guess.residual,
                          "bright_delta": guess.bright_delta, "alpha": guess.alpha,
                          "confidence": guess.confidence}
    target = pathlib.Path(out_dir) if out_dir else pathlib.Path(tempfile.gettempdir()) / "mlgg-captcha"
    try:
        target.mkdir(parents=True, exist_ok=True)
        px0, py0, px1, py1 = widget.photo
        crop = img.crop((px0 - 6, py0 - 6, px1 + 6, py1 + 6))
        overlay = crop.copy()
        if guess is not None:
            piece = img.crop((px0, py0 + guess.y, px0 + PIECE_W, py0 + guess.y + PIECE_H))
            overlay.paste(piece, (guess.x + 6, guess.y + 6))
        overlay = overlay.resize((overlay.width * 4, overlay.height * 4), Image.NEAREST)
        out_path = target / f"{pathlib.Path(frame_path).stem}-overlay.png"
        overlay.save(out_path)
        report["overlay"] = str(out_path)
    except Exception as exc:  # diagnostics must never break a run
        report["overlay_error"] = str(exc)
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Jigsaw slider captcha solver for the EROLABS guest login")
    sub = parser.add_subparsers(dest="cmd", required=True)

    solve = sub.add_parser("solve", help="solve the live slider captcha in the running game window")
    solve.add_argument("--attempts", type=int, default=4)
    solve.add_argument("--fg", action="store_true", help="use SendInput (requires the game window to be focused)")
    solve.add_argument("--dry-run", action="store_true", help="locate the hole but do not drag")
    solve.add_argument("--frame-dir", default=None)

    diag = sub.add_parser("diagnose", help="analyse a saved frame offline")
    diag.add_argument("--frame", required=True)
    diag.add_argument("--out", default=None)

    ref = sub.add_parser("refresh", help="click the captcha refresh icon")
    ref.add_argument("--frame-dir", default=None)

    args = parser.parse_args()

    if args.cmd == "diagnose":
        print(json.dumps(diagnose_frame(args.frame, args.out), ensure_ascii=False, indent=1))
        return

    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False, timeout_s=8.0)
    try:
        if args.cmd == "refresh":
            out = pathlib.Path(args.frame_dir) / "captcha-refresh-before.png" if args.frame_dir else None
            img = fresh_frame(drv, out)
            lines, _ = ocr_texts(drv, img)
            print(json.dumps(refresh_captcha(drv, lines), ensure_ascii=False))
            return
        outcome = solve_slider_captcha(drv, max_attempts=args.attempts, frame_dir=args.frame_dir,
                                       dry_run=args.dry_run, foreground=args.fg)
        print(json.dumps(outcome, ensure_ascii=False, indent=1))
    finally:
        drv.close_stream()


if __name__ == "__main__":
    main()
