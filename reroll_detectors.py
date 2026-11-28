from reroll_session import *

def has_blue_center_modal_header(img: Image.Image) -> bool:
    """Fast (<0.5ms) check whether a standard royal-blue header popup ('确认' / '道具详情') is open at (0.50, 0.083)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    hits = 0
    for nx_p in (0.36, 0.44, 0.56, 0.64):
        r, g, b = rgb.getpixel((int(nx_p * w), int(0.083 * h)))
        if b >= 205 and 110 <= g <= 188 and r <= 45 and (b - r) >= 165 and (b - g) >= 55:
            hits += 1
    return hits >= 3


def is_shared_gift_tab_selected(img: Image.Image) -> bool:
    """Checks whether the left '全服共享礼物' tab in < 礼物盒 is active (solid bright blue vs pale white)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    r, g, b = rgb.getpixel((int(0.032 * w), int(0.495 * h)))
    return b >= 185 and r <= 95 and (b - r) >= 100


def _sample_region_luma_white(
    rgb: Image.Image,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    step: int = 2,
) -> tuple[float, int, float]:
    """Returns (mean_max_rgb, peak_max_rgb, white_ratio) over a normalized crop using pure PIL."""
    w, h = rgb.size
    sum_luma = 0
    peak_luma = 0
    white_n = 0
    total_n = 0
    for yy in range(int(y0 * h), int(y1 * h), step):
        for xx in range(int(x0 * w), int(x1 * w), step):
            r, g, b = rgb.getpixel((xx, yy))
            luma = max(r, g, b)
            sum_luma += luma
            if luma > peak_luma:
                peak_luma = luma
            if r >= 225 and g >= 225 and b >= 225:
                white_n += 1
            total_n += 1
    if total_n == 0:
        return 0.0, 0, 0.0
    return sum_luma / total_n, peak_luma, white_n / total_n


def is_students_submenu_open_visual(img: Image.Image) -> bool:
    """
    Pure-PIL detector (~2ms) for the Home Lobby '学员' overlay submenu (角色强化 / 好感度 / 角色一览 / 等级链接):
      - Excludes subpages (pink '<') and blue-header popups (确认 / 道具详情).
      - Top currency bar [0.56..0.85, 0.035..0.068] is dimmed (peak <= 145 vs >= 250 on normal Home/Gacha).
      - Top-right white '✕' [0.952..0.978, 0.040..0.078] has white ratio >= 0.32 (0.445 open vs 0.240 closed Home).
      - Right-top '好感度' card [0.530..0.780, 0.205..0.385] is bright white (mean >= 220, white ratio >= 0.40).
    """
    if has_blue_center_modal_header(img) or has_subpage_back_button(img):
        return False
    rgb = img.convert("RGB")
    _, curr_peak, _ = _sample_region_luma_white(rgb, 0.56, 0.035, 0.85, 0.068, step=3)
    if curr_peak > 145:
        return False
    _, _, topx_white = _sample_region_luma_white(rgb, 0.952, 0.040, 0.978, 0.078, step=2)
    if topx_white < 0.32:
        return False
    fav_mean, _, fav_white = _sample_region_luma_white(rgb, 0.530, 0.205, 0.780, 0.385, step=4)
    if not (fav_mean >= 220.0 and fav_white >= 0.40):
        return False
    gap_mean, _, _ = _sample_region_luma_white(rgb, 0.495, 0.220, 0.515, 0.380, step=2)
    return gap_mean <= 145.0


def exit_subpage_to_home_safely(
    drv: m.MuvLuvWindowDriver,
    hx: float,
    hy: float,
    idle_guard_ms: int = 1800,
) -> str:
    """
    Clicks '🏠' / '首页' to leave a subpage only after verifying on a live capture that the subpage
    top-left '<' back pill is still present (never double-clicking onto Home Lobby's 资金 coin pill).
    """
    live_img, _ = capture_live_client(drv)
    if abs(hx - 0.848) < 0.02 and abs(hy - 0.052) < 0.02 and not has_subpage_back_button(live_img):
        return "already_left_subpage_skip_home_click"
    click_ui(drv, hx, hy, idle_guard_ms=idle_guard_ms, settle_s=0.55)
    for _ in range(4):
        p_img, _ = capture_live_client(drv)
        if not has_subpage_back_button(p_img):
            time.sleep(0.25)
            break
        time.sleep(0.35)
    return f"exit_subpage_to_home_for_roster({hx:.3f},{hy:.3f})"


def open_students_roster_from_home(
    drv: m.MuvLuvWindowDriver,
    portal_try_idx: int,
    idle_guard_ms: int = 1800,
    students_xy: tuple[float, float] = (0.690, 0.949),
) -> tuple[str, tuple[float, float]]:
    """
    Atomic closed-loop transition on Home Lobby:
      1. If '学员' submenu is not yet open visually, click bottom '学员' once and poll live frames until open.
      2. Immediately click '好感度' (or '角色强化' on even retries) and poll until '< 学员列表' or tutorial mounts.
    """
    live_img, _ = capture_live_client(drv)
    sx, sy = students_xy
    if not is_students_submenu_open_visual(live_img):
        click_ui(drv, sx, sy, idle_guard_ms=idle_guard_ms, settle_s=0.35)
        submenu_opened = False
        for _ in range(4):
            p_img, _ = capture_live_client(drv)
            if is_students_submenu_open_visual(p_img):
                submenu_opened = True
                break
            time.sleep(0.30)
        if not submenu_opened:
            return f"open_character_submenu_pending({sx:.3f},{sy:.3f})", (sx, sy)

    if portal_try_idx % 2 == 1:
        ax, ay = 0.660, 0.290
        tag = "open_affection_roster_from_home"
    else:
        ax, ay = 0.365, 0.500
        tag = "open_strengthen_roster_from_home"
    click_ui(drv, ax, ay, idle_guard_ms=idle_guard_ms, settle_s=0.55)
    for _ in range(5):
        p_img, _ = capture_live_client(drv)
        if has_subpage_back_button(p_img):
            break
        p_spot = detect_tutorial_bubble_or_spotlight(p_img)
        if p_spot["has_top_bubble"] or p_spot["has_bot_bubble"] or p_spot["pink_target"] is not None:
            break
        time.sleep(0.40)
    return f"{tag}({ax:.3f},{ay:.3f})", (ax, ay)


def poll_until_spend_modal_or_change(
    drv: m.MuvLuvWindowDriver,
    max_polls: int = 3,
    interval_s: float = 0.42,
) -> bool:
    """Waits briefly after clicking a pull button until the blue-header '确认' modal opens."""
    for _ in range(max_polls):
        time.sleep(interval_s)
        p_img, _ = capture_live_client(drv)
        if has_blue_center_modal_header(p_img):
            time.sleep(0.20)
            return True
        if ImageStat.Stat(p_img.convert("L")).mean[0] < 35.0:
            return False
    return False


def wait_until_game_foreground(drv: m.MuvLuvWindowDriver, max_wait_s: float = 20.0) -> bool:
    """
    Waits until the game window owns OS foreground (and the user's left mouse button is up),
    retrying force_game_foreground every 2s and settling 0.15s for Unity's OnApplicationFocus(true).
    """
    if force_game_foreground(drv, settle_s=0.10) and not m.left_button_is_down():
        time.sleep(0.15)
        return True
    warned = False
    deadline = time.monotonic() + max_wait_s
    last_retry = time.monotonic()
    while time.monotonic() < deadline:
        if m.user32.GetForegroundWindow() == drv.hwnd and not m.left_button_is_down():
            time.sleep(0.15)
            return True
        if not warned and m.user32.GetForegroundWindow() != drv.hwnd:
            print("\a", end="", flush=True)
            log_info("[焦点等待] 当前前台不是游戏窗口，请用鼠标点一下游戏窗口标题栏使其置顶（置顶后自动继续）...")
            warned = True
        now = time.monotonic()
        if now - last_retry >= 2.0:
            force_game_foreground(drv, settle_s=0.06, quiet=True)
            last_retry = now
        time.sleep(0.25)
    ok = m.user32.GetForegroundWindow() == drv.hwnd
    if ok:
        time.sleep(0.15)
    return ok


def unity_drag_fg(
    drv: m.MuvLuvWindowDriver,
    nx1: float,
    ny1: float,
    nx2: float,
    ny2: float,
    pre_click: bool = True,
    pre_click_gap_ms: int = 160,
    pre_hold_ms: int = 480,
    duration_ms: int = 680,
    post_hold_ms: int = 220,
    idle_guard_ms: int = 1800,
    restore_cursor: bool = False,
    mid_shot_path: pathlib.Path | None = None,
) -> dict:
    """
    Click -> Long-Press -> Closed-Loop Relative Slide -> Release for Unity 6 InputSystem `PartySlots`:
      - Replaces `SetCursorPos` during the drag with closed-loop relative `mouse_event(MOUSEEVENTF_MOVE, dx, dy)`
        so `RAWMOUSE` (`WM_INPUT`) receives non-zero `lLastX`/`lLastY` deltas on every tick.
      1. Ensures OS foreground (`Application.isFocused == true`) and positions cursor on `(sx1, sy1)`.
      2. Optionally delivers a single pre-click (`LEFTDOWN` + `LEFTUP`) on source card to latch `PointerStay`.
      3. Long-presses `LEFTDOWN` (`pre_hold_ms`) on source card (`questPrep.longTapLockLocation` guards details).
      4. Servos relative pointer deltas smoothly onto `(sx2, sy2)` without calling `SetCursorPos` while held.
      5. Settles at `(sx2, sy2)`, optionally saves `mid_shot_path`, releases `LEFTUP`, and dwells `420ms`.
    """
    m.wait_for_user_idle(idle_guard_ms)
    fg_ok = wait_until_game_foreground(drv, max_wait_s=15.0)
    geo = drv.get_geometry()
    cw, ch = geo["client_size"]
    ox, oy = geo["client_screen_origin"]
    sx1, sy1 = ox + int(round(nx1 * cw)), oy + int(round(ny1 * ch))
    sx2, sy2 = ox + int(round(nx2 * cw)), oy + int(round(ny2 * ch))

    prev_pt = m.POINT()
    m.user32.GetCursorPos(ctypes.byref(prev_pt))

    def _servo_relative_to(tx: int, ty: int, duration_s: float, max_step: int = 10) -> None:
        p0 = m.POINT()
        m.user32.GetCursorPos(ctypes.byref(p0))
        ticks = max(8, int(round(duration_s / 0.016)))
        for i in range(1, ticks + 1):
            t = i / ticks
            te = t * t * (3.0 - 2.0 * t)
            wx = int(round(p0.x + (tx - p0.x) * te))
            wy = int(round(p0.y + (ty - p0.y) * te))
            cur = m.POINT()
            m.user32.GetCursorPos(ctypes.byref(cur))
            dx = max(-max_step, min(max_step, wx - cur.x))
            dy = max(-max_step, min(max_step, wy - cur.y))
            if dx != 0 or dy != 0:
                m.user32.mouse_event(m.MOUSEEVENTF_MOVE, dx, dy, 0, 0)
            time.sleep(0.016)
        for _ in range(14):
            cur = m.POINT()
            m.user32.GetCursorPos(ctypes.byref(cur))
            if abs(cur.x - tx) <= 2 and abs(cur.y - ty) <= 2:
                break
            dx = max(-3, min(3, tx - cur.x))
            dy = max(-3, min(3, ty - cur.y))
            m.user32.mouse_event(m.MOUSEEVENTF_MOVE, dx, dy, 0, 0)
            time.sleep(0.014)

    # 3. Position & wake RawInput on source card (sx1, sy1)
    m.user32.SetCursorPos(sx1, sy1 - 12)
    time.sleep(0.04)
    _servo_relative_to(sx1, sy1, duration_s=0.10, max_step=5)
    time.sleep(0.08)

    # 4. Optional single click (单击上面卡片) to sync pointer & latch hover before long-press
    if pre_click:
        m.user32.mouse_event(m.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.055)
        m.user32.mouse_event(m.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(max(40, pre_click_gap_ms) / 1000.0)

    parked_start = m.POINT()
    m.user32.GetCursorPos(ctypes.byref(parked_start))

    # 6. Long-press (长按上面卡片)
    m.user32.mouse_event(m.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(max(40, pre_hold_ms) / 1000.0)

    # 7. Closed-loop relative downward slide (zero SetCursorPos calls while button is held)
    _servo_relative_to(sx2, sy2, duration_s=max(0.25, duration_ms / 1000.0), max_step=9)

    # 8. Destination settle + mid-drag screenshot
    m.user32.mouse_event(m.MOUSEEVENTF_MOVE, 0, 2, 0, 0)
    time.sleep(0.04)
    m.user32.mouse_event(m.MOUSEEVENTF_MOVE, 0, -2, 0, 0)
    time.sleep(max(100, post_hold_ms) / 1000.0)

    parked_end = m.POINT()
    m.user32.GetCursorPos(ctypes.byref(parked_end))

    if mid_shot_path is not None:
        try:
            drv.capture_printwindow().save(mid_shot_path)
        except Exception:
            pass

    # 9. Release (释放) & dwell on destination so OnDrop completes cleanly
    m.user32.mouse_event(m.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.42)

    if restore_cursor:
        m.user32.SetCursorPos(prev_pt.x, prev_pt.y)

    receipt = {
        "fg_ok": fg_ok,
        "from": [sx1, sy1],
        "to": [sx2, sy2],
        "parked_start": [parked_start.x, parked_start.y],
        "parked_end": [parked_end.x, parked_end.y],
        "pre_click": pre_click,
        "pre_click_gap_ms": pre_click_gap_ms,
        "pre_hold_ms": pre_hold_ms,
    }
    log_info(f"[Drag Receipt] {receipt}")
    return receipt


def is_sortie_button_enabled(img: Image.Image) -> bool:
    """
    Checks whether the bottom-right pink '出击' button on 关卡准备 is actually unmasked & clickable.
    Calibrated on 1280x720 live frames:
      - Masked under spotlight (step-050): RGB=(101, 33, 51) -> R=101
      - Masked under speech card (step-048): R~133
      - Enabled unmasked pink button: RGB~(240, 68, 130) -> R >= 185, R - G >= 80
    """
    rgb = img.convert("RGB")
    w, h = rgb.size
    samples = [
        rgb.getpixel((int(0.855 * w), int(0.932 * h))),
        rgb.getpixel((int(0.945 * w), int(0.932 * h))),
    ]
    best_r = max(px[0] for px in samples)
    best_diff = max(px[0] - px[1] for px in samples)
    return best_r >= 175 and best_diff >= 70


def has_subpage_back_button(img: Image.Image) -> bool:
    """Detects the top-left pink '<' back pill present on subpages (e.g. 序章, 关卡准备, 好感度, 学员)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    pink_n = 0
    for yy in range(int(0.032 * h), int(0.075 * h), 2):
        for xx in range(int(0.015 * w), int(0.072 * w), 2):
            r, g, b = rgb.getpixel((xx, yy))
            if r >= 200 and b >= 95 and (r - g) >= 80:
                pink_n += 1
    return pink_n >= 40


def detect_story_hud(img: Image.Image) -> dict:
    """
    Pure-PIL (<2ms) detector for ScenarioComponent full-screen story screens:
      - Distinguishes the sky-blue circular '<' / '×' menu button at (0.966, 0.057) from
        subpages (pink '<' top-left) and Home/Lobby '≡' hamburger buttons (blue_ratio <= 0.43).
      - Checks expanded toolbar circles: AllSkipButton (0.591, 0.057), SkipButton (0.654, 0.057,
        pink when IsSkip is active), and HistoryButton (0.716, 0.057).
      - Detects pink ScenarioChoiceComponent option bars on the right half.
    """
    if has_subpage_back_button(img):
        return {
            "is_story": False,
            "menu_expanded": False,
            "skip_active": False,
            "all_skip_visible": False,
            "choice_ys": [],
        }
    rgb = img.convert("RGB")
    w, h = rgb.size
    rx, ry = max(12, int(0.013 * w)), max(12, int(0.022 * h))
    cx, cy = int(0.966 * w), int(0.057 * h)
    blue_n = 0
    white_n = 0
    total_n = 0
    for yy in range(max(0, cy - ry), min(h, cy + ry + 1), 2):
        for xx in range(max(0, cx - rx), min(w, cx + rx + 1), 2):
            total_n += 1
            r, g, b = rgb.getpixel((xx, yy))
            if b >= 195 and g >= 115 and r <= 95 and (b - r) >= 110:
                blue_n += 1
            elif r >= 232 and g >= 232 and b >= 232:
                white_n += 1
    blue_ratio = blue_n / max(1, total_n)
    white_ratio = white_n / max(1, total_n)
    is_story = (blue_ratio >= 0.56) and (white_ratio >= 0.10)
    if not is_story:
        return {
            "is_story": False,
            "menu_expanded": False,
            "skip_active": False,
            "all_skip_visible": False,
            "choice_ys": [],
        }

    def _sample_circle(nx: float, ny: float = 0.057) -> tuple[int, int, int]:
        px_c, py_c = int(nx * w), int(ny * h)
        pink_c = blue_c = light_c = 0
        for yy in range(max(0, py_c - ry), min(h, py_c + ry + 1), 2):
            for xx in range(max(0, px_c - rx), min(w, px_c + rx + 1), 2):
                r, g, b = rgb.getpixel((xx, yy))
                if r >= 210 and b >= 110 and (r - g) >= 80:
                    pink_c += 1
                elif b >= 195 and (b - r) >= 70:
                    blue_c += 1
                elif r >= 175 and g >= 190 and b >= 200 and (max(r, g, b) - min(r, g, b)) <= 45:
                    light_c += 1
        return pink_c, blue_c, light_c

    skip_pink, skip_blue, skip_light = _sample_circle(0.654)
    _, _, hist_light = _sample_circle(0.716)
    _, all_blue, all_light = _sample_circle(0.591)

    menu_expanded = (skip_light >= 45) and (hist_light >= 45) and (skip_blue >= 18 or skip_pink >= 18)
    skip_active = menu_expanded and (skip_pink >= 18)
    all_skip_visible = menu_expanded and (all_light >= 45) and (all_blue >= 18)

    choice_ys: list[float] = []
    for ny_probe in (0.395, 0.445, 0.495, 0.545, 0.595):
        yy = int(ny_probe * h)
        pink_row = 0
        row_tot = 0
        for xx in range(int(0.50 * w), int(0.90 * w), 4):
            row_tot += 1
            r, g, b = rgb.getpixel((xx, yy))
            if r >= 205 and 85 <= g <= 175 and 115 <= b <= 205 and (r - g) >= 55:
                pink_row += 1
        if pink_row / max(1, row_tot) >= 0.55:
            choice_ys.append(ny_probe)

    return {
        "is_story": True,
        "menu_expanded": menu_expanded,
        "skip_active": skip_active,
        "all_skip_visible": all_skip_visible,
        "choice_ys": choice_ys,
    }


def is_talk_phone_overlay(img: Image.Image, lines: list[dict]) -> bool:
    """
    Detects the smartphone TALK incoming/active call modal (green header + '来电中...' / '00:xx' + '字幕/声音 ON'
    and top-right white '×' at (0.964, 0.048)), while excluding tutorial prose bubbles mentioning 'TALK'.
    """
    if find_line(lines, "^TALK$") and (
        find_line(lines, "来电中", "稍后", "接听", "字幕", "声音") or find_line(lines, "^TALK$", max_ny=0.15)
    ):
        return True
    rgb = img.convert("RGB")
    w, h = rgb.size
    white_n = 0
    for yy in range(int(0.022 * h), int(0.075 * h), 2):
        for xx in range(int(0.945 * w), int(0.985 * w), 2):
            r, g, b = rgb.getpixel((xx, yy))
            if r >= 225 and g >= 225 and b >= 225:
                white_n += 1
    if white_n < 45:
        return False
    for hx, hy in ((int(0.35 * w), int(0.085 * h)), (int(0.68 * w), int(0.085 * h))):
        r, g, b = rgb.getpixel((hx, hy))
        if g >= 185 and r <= 95 and b <= 130:
            return True
    return False


def detect_tweety_overlay(img: Image.Image, lines: list[dict]) -> str | None:
    """
    Detects the Tweety social feed modal:
      - 'choose_reply': '请选择留言' is visible (and '已选择留言' is not) -> click pink reply option pill
      - 'close': Tweety header / '已选择留言' / ('主界面' + '单独' left tabs) visible -> click top-right '×' (0.964, 0.048)
    """
    is_tweety = bool(
        find_line(lines, "Tweety", "tweety", max_ny=0.15)
        or find_line(lines, "请选择留言", "已选择留言")
        or (find_line(lines, "^主界面$", max_nx=0.26) and find_line(lines, "^单独$", max_nx=0.26))
    )
    if not is_tweety:
        return None
    if find_line(lines, "请选择留言") and not find_line(lines, "已选择留言"):
        return "choose_reply"
    return "close"


def pick_tweety_reply_coord(lines: list[dict], stagnant_streak: int) -> tuple[float, float]:
    ln_prompt = find_line(lines, "请选择留言")
    min_y = (float(ln_prompt["ny"]) + 0.02) if ln_prompt else 0.66
    opts = sorted(
        [
            ln for ln in lines
            if 0.30 <= float(ln.get("nx", 0.0)) <= 0.74
            and min_y <= float(ln.get("ny", 0.0)) <= 0.88
            and "请选择留言" not in ln.get("text", "")
        ],
        key=lambda x: float(x["ny"]),
    )
    if opts:
        chosen = opts[min(stagnant_streak, len(opts) - 1)]
        return round(float(chosen["nx"]), 3), round(float(chosen["ny"]), 3)
    return (0.510, 0.702) if (stagnant_streak % 2 == 0) else (0.510, 0.753)


def is_carousel_modal(lines: list[dict]) -> bool:
    """Detects multi-page Home Lobby promo/tutorial carousel modals with '关闭' (0.50, 0.875) + '下一步'/'前へ'."""
    has_close = find_line(lines, "^关闭$", min_ny=0.80, max_ny=0.93, min_nx=0.40, max_nx=0.60)
    has_nav = find_line(lines, "^下一步$", "下一页", "次へ", "前へ", "上一页", "上一步", min_ny=0.80, max_ny=0.93)
    return bool(has_close and has_nav)


def handle_carousel_modal_deterministic(
    drv: m.MuvLuvWindowDriver,
    img: Image.Image,
    idle_guard_ms: int = 1800,
) -> str:
    """
    Steps through multi-page carousel modals by clicking enabled bright '下一步' (0.630, 0.876)
    until '关闭' (0.500, 0.875) turns enabled (max luma >= 175), then clicks '关闭'.
    """
    cur_img = img
    clicks = 0
    for _ in range(8):
        w, h = cur_img.size
        close_max = cur_img.crop((int(0.43 * w), int(0.855 * h), int(0.47 * w), int(0.895 * h))).convert("L").getextrema()[1]
        next_max = cur_img.crop((int(0.602 * w), int(0.858 * h), int(0.654 * w), int(0.892 * h))).convert("L").getextrema()[1]
        if close_max >= 175:
            click_ui(drv, 0.500, 0.875, idle_guard_ms=idle_guard_ms, settle_s=0.30)
            return f"carousel_next_x{clicks}_then_close(close_max={close_max})"
        if next_max >= 175:
            click_ui(drv, 0.630, 0.876, idle_guard_ms=idle_guard_ms, settle_s=0.32)
            clicks += 1
            cur_img, _ = capture_live_client(drv)
        else:
            click_ui(drv, 0.500, 0.875, idle_guard_ms=idle_guard_ms)
            return f"carousel_fallback_close_after_{clicks}"
    w, h = cur_img.size
    close_max = cur_img.crop((int(0.43 * w), int(0.855 * h), int(0.47 * w), int(0.895 * h))).convert("L").getextrema()[1]
    if close_max >= 175:
        click_ui(drv, 0.500, 0.875, idle_guard_ms=idle_guard_ms, settle_s=0.30)
        return f"carousel_next_x{clicks}_then_close(close_max={close_max})"
    return f"carousel_next_x{clicks}_done"


def is_monthly_login_bonus_modal(lines: list[dict]) -> bool:
    return bool(
        find_line(lines, "每月登录奖励")
        or (find_line(lines, "累计登录") and find_line(lines, "DAY7", "DAY15", "DAY25"))
    )


def fast_forward_story_step(
    drv: m.MuvLuvWindowDriver,
    story_hud: dict,
    stagnant_streak: int,
    is_near_failed_fn,
    idle_guard_ms: int,
    skip_already_toggled: bool = False,
) -> tuple[str, tuple[float, float] | None]:
    """
    Fast-forwards ScenarioComponent story scenes at max speed regardless of dark backgrounds:
      1. Click ScenarioChoiceComponent option bars when present;
      2. Expand top-right '<' toolbar and activate SkipButton ('▷▷|', IsSkip=True) or AllSkipButton;
      3. Hold Left Ctrl (with verified foreground ownership so ctrl_skip_fg never aborts early).
    """
    force_game_foreground(drv, settle_s=0.05, quiet=True)
    if story_hud["choice_ys"]:
        cy = story_hud["choice_ys"][min(stagnant_streak, len(story_hud["choice_ys"]) - 1)]
        click_ui(drv, 0.73, cy, idle_guard_ms=idle_guard_ms)
        return f"click_story_choice(0.73,{cy})", (0.73, cy)
    if story_hud["all_skip_visible"] and not is_near_failed_fn((0.591, 0.057)):
        click_ui(drv, 0.591, 0.057, idle_guard_ms=idle_guard_ms)
        return "click_story_all_skip(0.591,0.057)", (0.591, 0.057)
    if not skip_already_toggled:
        if (not story_hud["menu_expanded"]) and (not is_near_failed_fn((0.966, 0.057))):
            click_ui(drv, 0.966, 0.057, idle_guard_ms=idle_guard_ms, settle_s=0.18)
            click_ui(drv, 0.654, 0.057, idle_guard_ms=idle_guard_ms)
            force_game_foreground(drv, settle_s=0.03, quiet=True)
            drv.ctrl_skip_fg(duration_ms=1400, idle_guard_ms=idle_guard_ms)
            return "story_expand_and_toggle_skip+ctrl1400ms", (0.654, 0.057)
        if story_hud["menu_expanded"] and (not story_hud["skip_active"]) and (not is_near_failed_fn((0.654, 0.057))):
            click_ui(drv, 0.654, 0.057, idle_guard_ms=idle_guard_ms)
            force_game_foreground(drv, settle_s=0.03, quiet=True)
            drv.ctrl_skip_fg(duration_ms=1400, idle_guard_ms=idle_guard_ms)
            return "story_toggle_skip_on+ctrl1400ms", (0.654, 0.057)
    drv.ctrl_skip_fg(duration_ms=1600, idle_guard_ms=idle_guard_ms)
    return "story_ctrl_skip_1600ms", None


def detect_tutorial_bubble_or_spotlight(img: Image.Image) -> dict:
    """
    Universal detector for forced tutorial overlays (<4ms pure PIL on 4px stride):
      - `has_top_bubble` / `has_bot_bubble`: white tutorial speech/TIPS card (`mean >= 192` on darkened scene)
      - `pink_target`: unmasked UI control pointed to by the compact neon-pink winged pointer (🩷🪽),
        such as '属性 🔄' at (0.950, 0.714), '赠送' on < 好感度, '+' slot, or '一键编队'
      - `formation_drag`: `(nx1, ny1, nx2, ny2)` when two vertical rows (BACK -> FRONT) of the 2x3
        player formation grid are spotlighted together for tank/position swap
      - `cutout_point` / `alt_cutout_point`: refined unmasked centroid around brightest 16x9 cells
    """
    rgb = img.convert("RGB")
    gray = rgb.convert("L")
    w, h = gray.size
    overall_mean = ImageStat.Stat(gray).mean[0]

    top_box = gray.crop((int(0.32 * w), int(0.10 * h), int(0.68 * w), int(0.27 * h)))
    top_stat = ImageStat.Stat(top_box)
    has_top_bubble = overall_mean < 115.0 and top_stat.mean[0] >= 192.0 and top_stat.stddev[0] <= 66.0

    bot_box = gray.crop((int(0.32 * w), int(0.68 * h), int(0.68 * w), int(0.86 * h)))
    bot_stat = ImageStat.Stat(bot_box)
    has_bot_bubble = overall_mean < 115.0 and bot_stat.mean[0] >= 192.0 and bot_stat.stddev[0] <= 66.0

    # Top resource bar max luma: >200 on normal unmasked UI, <175 when darkened by tutorial mask.
    # Dual-region check handles centered mission toasts (hdr_mid>=175 while hdr_rgt<175) AND
    # spotlights on top-right ≡ (hdr_mid<175), while rejecting pitch-black cutscenes (hdr_rgt<45).
    hdr_mid = gray.crop((int(0.50 * w), int(0.025 * h), int(0.82 * w), int(0.075 * h))).getextrema()[1]
    hdr_rgt = gray.crop((int(0.82 * w), int(0.025 * h), int(0.98 * w), int(0.075 * h))).getextrema()[1]
    header_is_dimmed = (hdr_mid < 175) or (45 <= hdr_rgt < 175)

    sx = max(1, round(w / 320))
    sy = max(1, round(h / 180))
    sample_scale = ((w / sx) * (h / sy)) / ((1280 / 4) * (720 / 4))
    min_pink = max(8, int(round(14 * sample_scale)))
    max_pink = max(60, int(round(220 * sample_scale)))
    min_grid_bright = max(20, int(round(40 * sample_scale)))

    pink_by_row: dict[float, list[tuple[float, float]]] = {}
    bright_pts: list[tuple[float, float]] = []
    unmasked_pts: list[tuple[float, float]] = []
    for y in range(0, h, sy):
        ny = y / h
        row_pinks: list[tuple[float, float]] = []
        for x in range(0, w, sx):
            nx = x / w
            if nx >= 0.965 and 0.42 <= ny <= 0.56:
                continue  # right-edge ERO floating icon
            if has_top_bubble and (0.14 <= nx <= 0.86 and 0.06 <= ny <= 0.32):
                continue
            if has_bot_bubble and (0.14 <= nx <= 0.86 and 0.64 <= ny <= 0.90):
                continue
            r, g, b = rgb.getpixel((x, y))
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            if luma >= 200.0:
                bright_pts.append((nx, ny))
            if luma >= 195.0 or max(r, g, b) >= 225:
                unmasked_pts.append((nx, ny))
            if r >= 235 and g <= 115 and b >= 135 and (r - g) >= 130:
                row_pinks.append((nx, ny))
        # Compact 🩷🪽 pointer spans <= 0.068 horizontally per row, unlike wide hot-pink buttons ('赠送', '出击')
        if row_pinks and (max(p[0] for p in row_pinks) - min(p[0] for p in row_pinks)) <= 0.068:
            pink_by_row[ny] = row_pinks

    pointer_pts: list[tuple[float, float]] = []
    clusters: list[list[float]] = []
    for ny in sorted(pink_by_row.keys()):
        if clusters and (ny - clusters[-1][-1]) <= 0.025:
            clusters[-1].append(ny)
        else:
            clusters.append([ny])
    for cl in clusters:
        pts = [pt for ry in cl for pt in pink_by_row[ry]]
        if min_pink <= len(pts) <= max_pink:
            pxs_c = [p[0] for p in pts]
            pys_c = [p[1] for p in pts]
            if (max(pxs_c) - min(pxs_c)) <= 0.080 and (max(pys_c) - min(pys_c)) <= 0.105:
                if len(pts) > len(pointer_pts):
                    pointer_pts = pts

    pink_target: tuple[float, float] | None = None
    formation_drag: tuple[float, float, float, float] | None = None
    formation_drag_col: float | None = None
    is_masked_ui = (not has_top_bubble) and (not has_bot_bubble) and overall_mean < 105.0 and header_is_dimmed

    if is_masked_ui and pointer_pts:
        pxs = [p[0] for p in pointer_pts]
        pys = [p[1] for p in pointer_pts]
        px_min, px_max = min(pxs), max(pxs)
        py_min, py_max = min(pys), max(pys)
        px_c = sum(pxs) / len(pxs)
        cand_pts = [
            (ux, uy)
            for ux, uy in unmasked_pts
            if not (px_min - 0.008 <= ux <= px_max + 0.008 and py_min - 0.008 <= uy <= py_max + 0.006)
        ]
        below = [(bx, by) for bx, by in cand_pts if abs(bx - px_c) <= 0.095 and (py_max + 0.004) <= by <= (py_max + 0.125)]
        above = [(bx, by) for bx, by in cand_pts if abs(bx - px_c) <= 0.095 and (py_min - 0.125) <= by <= (py_min - 0.004)]
        if len(above) > len(below) and len(above) >= 4:
            tx = sum(b[0] for b in above) / len(above)
            ty = sum(b[1] for b in above) / len(above)
            pink_target = (round(tx, 3), round(max(0.03, min(ty, py_min - 0.025)), 3))
        elif below:
            tx = sum(b[0] for b in below) / len(below)
            ty = sum(b[1] for b in below) / len(below)
            pink_target = (round(tx, 3), round(min(0.96, max(ty, py_max + 0.025)), 3))
        elif py_min <= 0.18:
            pink_target = (round(px_c, 3), round(max(0.04, py_min - 0.045), 3))
        else:
            pink_target = (round(px_c, 3), round(min(0.96, py_max + 0.042), 3))

    if is_masked_ui:
        grid_bright = [(bx, by) for bx, by in bright_pts if 0.03 <= bx <= 0.54 and 0.55 <= by <= 0.89]
        if len(grid_bright) >= min_grid_bright:
            gys = [p[1] for p in grid_bright]
            if (max(gys) - min(gys)) >= 0.16:
                raw_col_x = sum(p[0] for p in grid_bright) / len(grid_bright)
                # Snap to exact center of the 3 formation columns (left=0.118, center=0.279, right=0.438)
                col_x = min((0.118, 0.279, 0.438), key=lambda c: abs(c - raw_col_x))
                formation_drag_col = col_x
                # Exact hole centers from pixel diff: FromHole=(0.279, 0.644), ToHole=(0.279, 0.792)
                formation_drag = (col_x, 0.644, col_x, 0.792)

    # Find brightest non-bubble 16x9 cells and refine to unmasked pixel centroid
    grid = gray.resize((16, 9), Image.Resampling.BILINEAR)
    px = grid.load()
    cells: list[tuple[float, int, int]] = []
    for gy in range(9):
        for gx in range(16):
            nx_c = (gx + 0.5) / 16.0
            ny_c = (gy + 0.5) / 9.0
            if has_top_bubble and (0.14 <= nx_c <= 0.86 and 0.06 <= ny_c <= 0.32):
                continue
            if has_bot_bubble and (0.14 <= nx_c <= 0.86 and 0.64 <= ny_c <= 0.90):
                continue
            if nx_c >= 0.95 and 0.42 <= ny_c <= 0.56:
                continue
            cells.append((float(px[gx, gy]), gx, gy))

    cells.sort(key=lambda item: item[0], reverse=True)
    best_val, best_gx, best_gy = cells[0] if cells else (-1.0, 8, 4)

    def _refine_cell_centroid(gx: int, gy: int) -> tuple[float, float]:
        x_lo, x_hi = (gx - 0.6) / 16.0, (gx + 1.6) / 16.0
        y_lo, y_hi = (gy - 0.6) / 9.0, (gy + 1.6) / 9.0
        local_pts = [(ux, uy) for ux, uy in unmasked_pts if x_lo <= ux <= x_hi and y_lo <= uy <= y_hi]
        if local_pts:
            cx = sum(p[0] for p in local_pts) / len(local_pts)
            cy = sum(p[1] for p in local_pts) / len(local_pts)
            return round(min(0.98, max(0.02, cx)), 3), round(min(0.98, max(0.02, cy)), 3)
        return round((gx + 0.5) / 16.0, 3), round((gy + 0.5) / 9.0, 3)

    cutout_pt = _refine_cell_centroid(best_gx, best_gy)
    alt_cutout_pt: tuple[float, float] | None = None
    for _, ax, ay in cells[1:]:
        if max(abs(ax - best_gx), abs(ay - best_gy)) >= 2:
            alt_cutout_pt = _refine_cell_centroid(ax, ay)
            break

    has_tutorial_overlay = bool(
        has_top_bubble or has_bot_bubble or is_masked_ui or pink_target is not None or formation_drag_col is not None
    )
    return {
        "darkened": overall_mean < 110.0,
        "has_tutorial_overlay": has_tutorial_overlay,
        "has_top_bubble": has_top_bubble,
        "has_bot_bubble": has_bot_bubble,
        "pink_target": pink_target,
        "formation_drag": formation_drag,
        "formation_drag_col": formation_drag_col,
        "cutout_point": cutout_pt,
        "alt_cutout_point": alt_cutout_pt,
        "cutout_luma": best_val,
    }


def ask_vlm_next_ui_action(
    drv: m.MuvLuvWindowDriver,
    img: Image.Image,
    phase_goal: str,
    recent_actions: list[str],
    forbid_ctrl_skip: bool = False,
    failed_coords: list[tuple[float, float]] | None = None,
    extra_hint: str = "",
) -> dict:
    allowed_actions = "click或drag" if forbid_ctrl_skip else "click或drag或ctrl_skip或type或wait"
    extra_ban = (
        "4. 【硬性禁止】当前画面键盘快进(ctrl_skip)已实测完全无效！严禁输出 ctrl_skip 或 wait！"
        "请仔细寻找画面中唯一未变暗的高亮小控件（尤其是亮粉色带白翅膀的引导图标🩷🪽正下方指着的按钮，如右侧的『属性🔄』(0.95,0.71)、『一键编队』(0.92,0.84)或左侧编队槽位）并 click 点击，或按教学要求执行 drag 拖拽交换前后卫角色！\n"
        if forbid_ctrl_skip
        else ""
    )
    dead_str = (
        f"5. 【死锁禁区】以下归一化坐标在当前画面刚刚点击过且完全无效，严禁再次点击其附近：{failed_coords}\n"
        if failed_coords
        else ""
    )
    prompt = (
        f"你正在自动化游玩《Muv-Luv 少女庭园》(1280x720)。当前阶段目标：{phase_goal}\n"
        "重要规则：\n"
        "1. 若画面大部分变暗（新手强制引导遮罩），必须只操作未变暗的高亮控件（特别是亮粉色带翅膀图标🩷🪽正下方指向的白色高亮按钮或槽位），或执行 drag 拖拽；绝不要点击变暗遮罩下的暗红色按钮（如未解锁变暗的『出击』或带锁的『SKIP』）！\n"
        + ("2. 若当前是普通全屏剧情对话，可点右上角折叠菜单(<)/快进跳过按钮(▷▷|)，或使用 ctrl_skip。\n" if not forbid_ctrl_skip else "")
        + "3. 若当前有输入指挥官名字、关闭弹窗(×)或确认按钮，给出精确归一化坐标(0.0~1.0)。\n"
        + extra_ban
        + dead_str
        + (f"补充上下文：{extra_hint}\n" if extra_hint else "")
        + f"最近已执行动作：{recent_actions[-4:]}\n"
        "严格输出以下单行 JSON 骨架（只输出一个 JSON 对象，不要输出任何额外文字）：\n"
        f'{{"screen":"简述画面","action":"{allowed_actions}","nx":0.5,"ny":0.5,"nx2":0.5,"ny2":0.5,"text":"","reason":"原因"}}'
    )
    raw = drv.vlm_ask(img, prompt, max_tokens=280)
    return extract_json_object(raw)


def compute_visual_signature(img: Image.Image, lines: list[dict]) -> tuple[bytes, frozenset[str]]:
    """32x18 downsampled luma + normalized OCR token set, immune to idle glow, bottom-left chat ticker & LOADING overlay."""
    gray = img.convert("L")
    w, h = gray.size
    # Mask bottom-left world chat scrolling ticker (nx < 0.30, ny > 0.86) so scrolling banners don't reset stagnant_streak
    gray.paste(128, (0, int(0.86 * h), int(0.30 * w), h))
    thumb = gray.resize((32, 18), Image.Resampling.BILINEAR).tobytes()
    tokens_list: list[str] = []
    for ln in lines:
        raw_t = ln.get("text", "").strip()
        if len(raw_t) < 2:
            continue
        if float(ln.get("nx", 0.5)) < 0.30 and float(ln.get("ny", 0.5)) > 0.86:
            continue
        norm = re.sub(r"\s+", "", raw_t).lower()
        if not norm or "loading" in norm:
            continue
        tokens_list.append(norm)
    return thumb, frozenset(tokens_list)


def is_visually_same_screen(
    prev_sig: tuple[bytes, frozenset[str]] | None,
    curr_sig: tuple[bytes, frozenset[str]],
) -> bool:
    if prev_sig is None:
        return False
    prev_thumb, prev_tokens = prev_sig
    curr_thumb, curr_tokens = curr_sig
    mean_luma_diff = sum(abs(a - b) for a, b in zip(prev_thumb, curr_thumb)) / max(1, len(curr_thumb))
    if mean_luma_diff >= 4.8:
        return False
    if not prev_tokens and not curr_tokens:
        return True
    union_n = len(prev_tokens | curr_tokens)
    inter_n = len(prev_tokens & curr_tokens)
    return (inter_n / max(1, union_n)) >= 0.78


def is_reusable_fresh_window(drv: m.MuvLuvWindowDriver) -> tuple[bool, str]:
    """
    Checks if an already-open game window is on a fresh or mid-round unpulled session so re-running
    does NOT wipe credentials and force another CAPTCHA or lose Round 1 progress!
    """
    try:
        img, _ = capture_live_client(drv)
        lines = drv.ocr(img)
        if find_line(lines, "访客登入", "帐号登入", "图像验证", "请先通过验证", "向右滑动"):
            return True, "当前窗口处于 EROLABS 登录/验证界面"
        if find_line(lines, "生日设置", "请输入生日", "生日"):
            return True, "当前窗口正处于新账号【生日设置】界面（已通过登录验证）"
        if not is_tutorial_marked_cleared_in_registry():
            return True, "当前窗口处于新账号首次引导/大厅弹窗阶段（教程未标记完成）"
        if has_unpulled_active_round_in_runs():
            return True, "当前窗口处于本轮尚未抽完卡的活跃进度中，直接无缝接续领奖抽卡"
    except Exception:
        pass
    return False, ""


def is_gacha_folders_frame(img: Image.Image, lines: list[dict]) -> bool:
    """Detects the 3 cyan CONFIDENTIAL folders summon selection screen ('要选择指挥哪支队伍呢?')."""
    if has_subpage_back_button(img) or has_blue_center_modal_header(img):
        return False
    if find_line(lines, "普通招募", "招募概率", "RESULT", "确认", "是否使用", "首页", "礼物盒", "学员列表", "生日", "TOUCH", "START"):
        return False
    if find_line(lines, "选择指挥", "哪支队", "CONFIDENTIAL"):
        return True
    rgb = img.convert("RGB")
    w, h = rgb.size
    # Sample right half [0.45..0.92, 0.12..0.85] (avoids mascot character on left [0.08..0.44])
    cyan_hits = 0
    total = 0
    for yy in range(int(0.12 * h), int(0.85 * h), 16):
        for xx in range(int(0.45 * w), int(0.92 * w), 20):
            total += 1
            r, g, b = rgb.getpixel((xx, yy))
            if g >= 145 and b >= 165 and (b - r) >= 55:
                cyan_hits += 1
    return (cyan_hits / max(1, total)) >= 0.55


def pick_gacha_folder_coord(attempt: int = 0) -> tuple[float, float]:
    """Returns calibrated center of one of the 3 cyan CONFIDENTIAL folders (front, middle, back)."""
    folders = (
        (0.535, 0.625),
        (0.642, 0.575),
        (0.768, 0.530),
    )
    return folders[attempt % len(folders)]


def parse_gacha_top_currencies(lines: list[dict]) -> tuple[int | None, int | None]:
    """Extracts (tickets, diamonds) from the top status bar on the Gacha Banner page."""
    tickets: int | None = None
    diamonds: int | None = None
    for ln in lines:
        ny = float(ln.get("ny", 1.0))
        if ny > 0.08:
            continue
        cleaned = re.sub(r"[,\s]", "", ln.get("text", ""))
        if not cleaned.isdigit():
            continue
        nx = float(ln.get("nx", 0.0))
        if 0.56 <= nx <= 0.66:
            tickets = int(cleaned)
        elif 0.68 <= nx <= 0.81:
            diamonds = int(cleaned)
    return tickets, diamonds


def is_character_detail_ssr(img: Image.Image, lines: list[dict]) -> tuple[bool, str]:
    """
    Deterministic check on Character Detail / Affection screen using:
      1. Initial level cap OCR ('/160+' -> SSR vs '/140' or lower -> SR/R) on both < 好感度 & < 学员详情
      2. Explicit rarity OCR at bottom-left ('SSR' vs 'SR'/'R')
      3. Rainbow cool-hue vs gold pixel balance in badge boxes ([0.015..0.098,0.742..0.848] or [0.130..0.240,0.810..0.890]).
    """
    cap_is_ssr = False
    for ln in lines:
        nx, ny = float(ln.get("nx", 1.0)), float(ln.get("ny", 0.0))
        in_affection_cap = nx < 0.30 and 0.64 <= ny <= 0.76
        in_detail_cap = nx >= 0.52 and ny <= 0.25
        if in_affection_cap or in_detail_cap:
            m_cap = re.search(r"/\s*(\d{2,3})", ln.get("text", ""))
            if m_cap:
                cap = int(m_cap.group(1))
                if cap <= 140:
                    return False, f"level_cap_/{cap}"
                if cap >= 160:
                    cap_is_ssr = True

    explicit_ssr = False
    for ln in lines:
        if float(ln.get("nx", 1.0)) < 0.28 and 0.72 <= float(ln.get("ny", 0.0)) <= 0.92:
            txt = re.sub(r"\s+", "", ln.get("text", "")).upper()
            if txt in ("SR", "R"):
                return False, f"ocr_rarity_{txt}"
            if txt == "SSR":
                explicit_ssr = True

    rgb = img.convert("RGB")
    w, h = rgb.size
    best_cool = 0
    best_gold = 0
    badge_is_ssr = False
    for bx0, bx1, by0, by1 in ((0.015, 0.098, 0.742, 0.848), (0.130, 0.240, 0.810, 0.890)):
        gold_px = 0
        rainbow_cool_px = 0
        for yy in range(int(by0 * h), int(by1 * h), 2):
            for xx in range(int(bx0 * w), int(bx1 * w), 2):
                r, g, b = rgb.getpixel((xx, yy))
                if r >= 195 and g >= 135 and b <= 115 and (r - b) >= 90:
                    gold_px += 1
                if b >= 175 and ((b - r) >= 40 or (r >= 170 and (b - g) >= 30)):
                    rainbow_cool_px += 1
        if rainbow_cool_px >= 20 and gold_px < rainbow_cool_px * 1.5 and rainbow_cool_px > best_cool:
            badge_is_ssr = True
            best_cool, best_gold = rainbow_cool_px, gold_px

    if cap_is_ssr or explicit_ssr or badge_is_ssr:
        return True, f"cap_ssr={cap_is_ssr},ocr_ssr={explicit_ssr},cool={best_cool},gold={best_gold}"
    return False, f"non_ssr(cool={best_cool},gold={best_gold})"


def inspect_character_nameplate_with_vlm(drv: m.MuvLuvWindowDriver, img: Image.Image) -> tuple[str, str]:
    """Crops the bottom-left nameplate and asks 27B VLM with ZERO target names in the prompt."""
    w, h = img.size
    crop = img.crop((0, int(0.62 * h), int(0.52 * w), int(0.985 * h)))
    prompt = (
        "请观察画面左下角的角色铭牌：最左侧的大号艺术字母是稀有度（只能是 SSR、SR 或 R），"
        "右侧下方的白色大字是该角色的中文全名。请严格照抄画面上实际出现的文字，严禁猜测或编造，"
        '只输出单行JSON：{"rarity":"SSR或SR或R","name":"角色中文名"}'
    )
    try:
        raw = drv.vlm_ask(crop, prompt, max_tokens=128)
        data = extract_json_object(raw)
        return str(data.get("rarity", "")).strip().upper(), str(data.get("name", "")).strip()
    except Exception as e:
        log_info(f"[VLM Nameplate Warn] {e}")
        return "", ""


def inspect_roster_grid_ssrs_with_vlm(drv: m.MuvLuvWindowDriver, img: Image.Image) -> list[str]:
    """Queries 27B VLM on < 学员列表 with ZERO target character names in the prompt."""
    prompt = (
        "这是《Muv-Luv 少女庭园》的【学员列表】界面，每张卡片左下角标有稀有度（彩色SSR / 金色SR / 银蓝色R），"
        "卡片底部白底黑字写有角色中文名。请只逐字抄写左下角明确为彩色【SSR】卡片底部的角色中文名"
        "（严禁抄写SR或R卡片，严禁编造未出现的名字；若无SSR卡片则输出空数组）。"
        '只输出单行JSON：{"ssr_names":[]}'
    )
    try:
        raw = drv.vlm_ask(img, prompt, max_tokens=200)
        data = extract_json_object(raw)
        names = data.get("ssr_names", [])
        return [str(x).strip() for x in names if str(x).strip()]
    except Exception as e:
        log_info(f"[VLM Roster Warn] {e}")
        return []


def verify_owned_ssrs_in_roster(
    drv: m.MuvLuvWindowDriver,
    img: Image.Image,
    lines: list[dict],
    round_dir: pathlib.Path,
    tracker: RoundGachaTracker,
    idle_guard_ms: int = 1800,
    target_specs: tuple = TARGET_SPECS,
) -> None:
    """
    Authoritatively inspects owned cards on < 学员列表 across page 1 (+ page 2 if scrolled),
    cross-checking any target character name via its Character Detail / Affection screen
    (deterministic pixel/level-cap check + hallucination-free cropped nameplate VLM check).
    """
    cur_img, cur_lines = img, lines
    # Switch 好感度 OFF so every individual style card (SSR/SR/R) is visible with its rarity badge
    ln_on = find_line(cur_lines, "^ON$", min_nx=0.68, max_nx=0.77, max_ny=0.22)
    if ln_on:
        click_ui(drv, ln_on["nx"], ln_on["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.55)
        cur_img, _ = capture_live_client(drv)
        cur_lines = drv.ocr(cur_img)

    seen_cards: set[tuple[str, float, float]] = set()
    check_idx = 0

    for page_idx in (1, 2):
        page_path = round_dir / f"roster-page-{page_idx}.png"
        cur_img.save(page_path)

        # Collect cards whose names match any of our 7 target characters
        candidate_lines: list[dict] = []
        card_rows_count = 0
        for ln in cur_lines:
            ny = float(ln.get("ny", 0.0))
            if not (0.22 <= ny <= 0.90):
                continue
            txt = ln.get("text", "").strip()
            if len(txt) < 2 or txt in ("好感度", "获取顺序", "突破上限", "ON", "OFF", "ALL"):
                continue
            card_rows_count += 1
            hits = match_targets_in_text(txt, allow_short_fee=True, specs=target_specs)
            if hits:
                key = ("+".join(sorted(hits)), round(float(ln["nx"]), 1), round(ny, 1))
                if key not in seen_cards:
                    seen_cards.add(key)
                    candidate_lines.append(ln)

        # Inspect each matched target card's detail screen to verify SSR vs SR/R
        for ln in candidate_lines:
            check_idx += 1
            card_cx = float(ln["nx"])
            card_cy = max(0.24, float(ln["ny"]) - 0.10)
            click_ui(drv, card_cx, card_cy, idle_guard_ms=idle_guard_ms, settle_s=0.75)

            det_path = round_dir / f"roster-target-check-{check_idx:02d}.png"
            det_img, _ = capture_live_client(drv, det_path)
            det_spot = detect_tutorial_bubble_or_spotlight(det_img)
            if det_spot["has_top_bubble"]:
                click_ui(drv, 0.50, 0.20, idle_guard_ms=idle_guard_ms, settle_s=0.45)
                det_img, _ = capture_live_client(drv, det_path)
            det_lines = drv.ocr(det_img)

            ocr_is_ssr, ssr_reason = is_character_detail_ssr(det_img, det_lines)
            nameplate_lines = [
                x["text"] for x in det_lines
                if float(x.get("nx", 1.0)) < 0.48 and 0.70 <= float(x.get("ny", 0.0)) <= 0.985
            ]
            vlm_rarity, vlm_name = inspect_character_nameplate_with_vlm(drv, det_img)
            log_info(
                f"[SSR Roster Check] page={page_idx} card={ln['text']!r} -> "
                f"ocr_is_ssr={ocr_is_ssr}({ssr_reason}), vlm=({vlm_rarity!r}, {vlm_name!r})"
            )
            tracker.record_pull_evidence(
                pull_index=100 + check_idx,
                image_path=str(det_path),
                ocr_ssr_entries=nameplate_lines if ocr_is_ssr else [],
                vlm_ssr_entries=[vlm_name] if (vlm_rarity == "SSR" and vlm_name) else [],
                raw_ocr_lines=[],
            )
            # Return from detail screen to < 学员列表
            click_ui(drv, 0.042, 0.052, idle_guard_ms=idle_guard_ms, settle_s=0.65)

        # Secondary zero-hint VLM check on the full roster page grid
        vlm_grid_ssrs = inspect_roster_grid_ssrs_with_vlm(drv, cur_img)
        if vlm_grid_ssrs:
            log_info(f"[SSR Roster Grid VLM] page={page_idx} ssr_names={vlm_grid_ssrs}")
            unseen_vlm = [
                nm for nm in vlm_grid_ssrs
                if match_targets_in_text(nm, allow_short_fee=True, specs=target_specs)
            ]
            if unseen_vlm:
                tracker.record_pull_evidence(
                    pull_index=200 + page_idx,
                    image_path=str(page_path),
                    ocr_ssr_entries=[],
                    vlm_ssr_entries=unseen_vlm,
                    raw_ocr_lines=[],
                )

        if page_idx == 1 and card_rows_count >= 12:
            unity_drag_fg(
                drv, 0.50, 0.74, 0.50, 0.26,
                pre_click=False, pre_hold_ms=80, duration_ms=420, post_hold_ms=120,
                idle_guard_ms=idle_guard_ms, restore_cursor=False,
            )
            time.sleep(0.55)
            cur_img, _ = capture_live_client(drv)
            cur_lines = drv.ocr(cur_img)
        else:
            break

__all__ = [k for k in list(globals()) if not k.startswith("__")]
