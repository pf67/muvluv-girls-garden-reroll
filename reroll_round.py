from reroll_session import *
from reroll_detectors import *

def execute_round(
    drv: m.MuvLuvWindowDriver,
    round_idx: int,
    run_root: pathlib.Path,
    ledger: EpisodeLedger,
    birthday_month: int = 6,
    birthday_day: int = 7,
    idle_guard_ms: int = 1800,
    max_steps_per_round: int = 480,
    target_specs: tuple = TARGET_SPECS,
    required_target_count: int = 2,
) -> tuple[m.MuvLuvWindowDriver, dict]:
    round_dir = run_root / f"round-{round_idx:03d}"
    round_dir.mkdir(parents=True, exist_ok=True)
    tracker = RoundGachaTracker(target_specs=target_specs)

    stage = "login_and_prologue"
    gifts_claimed = False
    shared_gift_tab_checked = False
    entered_standard_gacha = False
    exhausted_10_pull = False
    attempted_1_pull = False
    exhausted_1_pull = False
    pulls_done = 0
    history_checked = False
    stagnant_streak = 0
    title_click_streak = 0  # consecutive TOUCH TO START clicks that changed nothing
    last_sha = ""
    last_vis_sig: tuple[bytes, frozenset[str]] | None = None
    last_mute_ts = 0.0
    recent_actions: list[str] = []
    last_clicked_coord: tuple[float, float] | None = None
    failed_coords_on_screen: list[tuple[float, float]] = []
    reset_attempts = 0
    reached_title_during_reset = False
    title_menu_clicks = 0
    submenu_portal_tries = 0
    story_skip_toggled_in_ep = False

    def is_near_failed(pt: tuple[float, float], radius: float = 0.048) -> bool:
        return any(math.hypot(pt[0] - fx, pt[1] - fy) < radius for fx, fy in failed_coords_on_screen)

    for step in range(1, max_steps_per_round + 1):
        now = time.monotonic()
        if now - last_mute_ts >= 30.0:
            m.mute_process_audio_sessions(drv.pid)
            last_mute_ts = now

        # Ensure game owns foreground before Unity UI interaction steps
        if step == 1 or stagnant_streak >= 1:
            force_game_foreground(drv, settle_s=0.06)

        frame_path = round_dir / f"step-{step:03d}-{stage}.png"
        img, sha = capture_live_client(drv, frame_path)

        # Fast-path 0: Pure white / pure black loading transition (<1ms check, 0s VLM wasted!)
        if is_blank_or_solid_transition_frame(img):
            log_info(f"[R{round_idx:02d} S{step:03d}][{stage}] 过渡纯色帧，快速等待 0.5s...")
            time.sleep(0.5)
            continue

        lines = drv.ocr(img)

        if check_captcha_gate(drv, img, lines, ledger, frame_path):
            last_sha = ""
            last_vis_sig = None
            stagnant_streak = 0
            failed_coords_on_screen.clear()
            last_clicked_coord = None
            continue

        curr_vis_sig = compute_visual_signature(img, lines)
        stagnant_streak = (stagnant_streak + 1) if (sha == last_sha or is_visually_same_screen(last_vis_sig, curr_vis_sig)) else 0
        if stagnant_streak == 0:
            failed_coords_on_screen.clear()
        elif last_clicked_coord is not None and not is_near_failed(last_clicked_coord, radius=0.03):
            failed_coords_on_screen.append(last_clicked_coord)
        last_clicked_coord = None

        last_sha = sha
        last_vis_sig = curr_vis_sig
        ocr_texts = [ln["text"] for ln in lines]
        joined = " | ".join(ocr_texts)
        log_info(f"[R{round_idx:02d} S{step:03d}][{stage}][stag={stagnant_streak}] OCR={ocr_texts[:8]}")

        action_taken = None
        allow_ocr_reflex = stagnant_streak < 2
        is_battle_prep_screen = bool(
            find_line(lines, "关卡准备", "出击准备", "查看通关阵容", "一键编队", "编队列表", "PLAYERMEMORY")
        )
        is_in_battle_hud = (not is_battle_prep_screen) and bool(
            find_line(lines, "^TURN") or (find_line(lines, "^QUEST$") and find_line(lines, "^PLAYER$", "^ENEMY$"))
        )
        spot = detect_tutorial_bubble_or_spotlight(img)
        story_hud = detect_story_hud(img)
        if not story_hud["is_story"]:
            story_skip_toggled_in_ep = False
        talk_overlay = is_talk_phone_overlay(img, lines)
        tweety_state = detect_tweety_overlay(img, lines)
        is_subpage = has_subpage_back_button(img)
        carousel_modal = is_carousel_modal(lines)
        login_bonus_modal = is_monthly_login_bonus_modal(lines)
        has_tutorial_overlay = (
            (not story_hud["is_story"])
            and (not talk_overlay)
            and (tweety_state is None)
            and spot["has_tutorial_overlay"]
        )

        # =====================================================================
        # STAGE 1: GUEST LOGIN + BIRTHDAY 6.7 + PROLOGUE FAST-FORWARD (0-1 ~ 0-8)
        # =====================================================================
        if stage == "login_and_prologue":
            # Detect true unlocked Home Lobby (excludes < 好感度 / < 序章 subpages and welcome/carousel modals)
            has_gift = find_line(lines, "^礼物$", "礼物盒", min_nx=0.84)
            has_right_sidebar = find_line(lines, "^任务$", "^好友$", "好友", min_nx=0.88)
            has_bottom_nav = find_line(lines, "^首页$", "^剧情$", "^关卡$", "^学员$", "^道具$", "^招募$", "^商店$", min_ny=0.82)
            if (
                has_bottom_nav
                and (has_gift or has_right_sidebar)
                and not is_subpage
                and not story_hud["is_story"]
                and not talk_overlay
                and tweety_state is None
                and not carousel_modal
                and not login_bonus_modal
                and not has_tutorial_overlay
                and not find_line(lines, "前往剧情", "跳过剧情", "是否跳过", "各项设置", "返回标题界面")
            ):
                stage = "claim_gifts"
                log_info("[FSM] 已进入自由主界面大厅，切换至礼物盒领奖阶段！")
                continue

            is_startup_students_submenu = bool(
                find_line(lines, "^好感度$", "好感度", min_nx=0.48, max_nx=0.80, min_ny=0.22, max_ny=0.44)
                and find_line(lines, "角色强化", min_nx=0.20, max_nx=0.52, min_ny=0.60, max_ny=0.84)
            )
            if round_idx == 1 and step <= 3 and (
                find_line(lines, "角色一览", max_ny=0.12)
                or find_line(lines, "学员列表", max_ny=0.12)
                or is_startup_students_submenu
            ):
                stage = "verify_ssr_roster"
                gifts_claimed = True
                shared_gift_tab_checked = True
                entered_standard_gacha = True
                exhausted_10_pull = True
                exhausted_1_pull = True
                log_info("[FSM] 检测到当前窗口处于抽卡后学员菜单/角色页，直接切入学员列表核验与重置流程！")
                continue

            if (
                round_idx == 1
                and step <= 3
                and not find_line(lines, "5次招募", "招募5次")
                and (
                    find_line(lines, "招募概率", "招募说明", "再招募一次", "前往招募首页", "心愿单", "心愿单设置")
                    or (find_line(lines, "^招募$", max_ny=0.12) and find_line(lines, "普通招募", "招募10次", "招募1次"))
                    or (find_line(lines, "^RESULT$", max_ny=0.28) and find_line(lines, "CALLING"))
                )
            ):
                stage = "gacha_standard"
                gifts_claimed = True
                shared_gift_tab_checked = True
                entered_standard_gacha = True
                log_info("[FSM] 检测到当前窗口已处于招募/结算界面，直接接续普通招募流程！")
                continue

            if (
                round_idx == 1
                and step <= 4
                and has_bottom_nav
                and is_subpage
                and not has_tutorial_overlay
                and find_line(lines, "^排名$", "^关卡$", "^剧情$", "^礼物盒$", "^道具$", "^商店$", max_ny=0.12)
            ):
                stage = "claim_gifts"
                log_info("[FSM] 检测到当前处于已通关序章的子页面，切入礼物盒检查与招募流程！")
                continue

            # Deterministic Birthday Handler (runs even if stagnant_streak >= 2 so it ALWAYS fixes '31'!)
            if find_line(lines, "生日设置", "请输入生日") or (find_line(lines, "生日") and find_line(lines, "无法修改", "所有世界")):
                action_taken = handle_birthday_dialog_deterministic(
                    drv, img, lines, month=birthday_month, day=birthday_day, idle_guard_ms=idle_guard_ms
                )

            # Deterministic 4-Strategy PartySlots Swap Handler on 关卡准备 (0-5 ⤵ curved arrow: FRONT <-> BACK)
            elif (
                is_battle_prep_screen
                and not is_sortie_button_enabled(img)
                and spot["formation_drag_col"] is not None
                and (spot["pink_target"] is None or spot["pink_target"][0] <= 0.56)
                and not find_line(lines, "^关闭$", "确认")
                and stagnant_streak < 4
            ):
                col_x = spot["formation_drag_col"]
                mid_shot = round_dir / f"step-{step:03d}-mid-drag.png"
                if stagnant_streak == 0:
                    # Try 1: Click top card -> 160ms gap -> 480ms long-press -> relative downward slide -> release
                    receipt = unity_drag_fg(
                        drv, col_x, 0.644, col_x, 0.792,
                        pre_click=True, pre_click_gap_ms=160, pre_hold_ms=480,
                        duration_ms=680, post_hold_ms=220,
                        idle_guard_ms=idle_guard_ms, restore_cursor=False, mid_shot_path=mid_shot,
                    )
                    action_taken = (
                        f"party_swap_click_hold480_slide({col_x},0.644->{col_x},0.792)"
                        f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]"
                    )
                elif stagnant_streak == 1:
                    # Try 2: Fast click -> 75ms gap -> 520ms long-press -> relative downward slide -> release
                    receipt = unity_drag_fg(
                        drv, col_x, 0.644, col_x, 0.792,
                        pre_click=True, pre_click_gap_ms=75, pre_hold_ms=520,
                        duration_ms=680, post_hold_ms=220,
                        idle_guard_ms=idle_guard_ms, restore_cursor=False, mid_shot_path=mid_shot,
                    )
                    action_taken = (
                        f"party_swap_fastclick_hold520_slide({col_x},0.644->{col_x},0.792)"
                        f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]"
                    )
                elif stagnant_streak == 2:
                    # Try 3: Direct 550ms long-press -> relative downward slide -> release (no pre-click)
                    receipt = unity_drag_fg(
                        drv, col_x, 0.644, col_x, 0.792,
                        pre_click=False, pre_hold_ms=550,
                        duration_ms=720, post_hold_ms=240,
                        idle_guard_ms=idle_guard_ms, restore_cursor=False, mid_shot_path=mid_shot,
                    )
                    action_taken = (
                        f"party_swap_hold550_slide({col_x},0.644->{col_x},0.792)"
                        f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]"
                    )
                else:
                    # Try 4: Reverse fallback BACK (0.792) -> FRONT (0.644) with click + 480ms hold
                    receipt = unity_drag_fg(
                        drv, col_x, 0.792, col_x, 0.644,
                        pre_click=True, pre_click_gap_ms=150, pre_hold_ms=480,
                        duration_ms=680, post_hold_ms=220,
                        idle_guard_ms=idle_guard_ms, restore_cursor=False, mid_shot_path=mid_shot,
                    )
                    action_taken = (
                        f"party_swap_reverse_click_hold480({col_x},0.792->{col_x},0.644)"
                        f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]"
                    )

            # Priority Story Skip / Unlock Handlers (run even when stagnant_streak >= 2 so dark/low-OCR story scenes never stall!)
            elif find_line(lines, "是否跳过"):
                ln_ok = find_line(lines, "确定", "OK", "^跳过$", min_ny=0.45)
                nx, ny = (ln_ok["nx"], ln_ok["ny"]) if ln_ok else (0.62, 0.62)
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (nx, ny)
                action_taken = f"confirm_skip_popup({nx},{ny})"

            elif find_line(lines, "跳过剧情", "^SKIP$", "^跳过$") and stagnant_streak < 3:
                ln_sk = find_line(lines, "跳过剧情", "^SKIP$", "^跳过$")
                assert ln_sk is not None
                click_ui(drv, ln_sk["nx"], ln_sk["ny"], idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (ln_sk["nx"], ln_sk["ny"])
                action_taken = f"click_skip({ln_sk['text']})"

            elif is_gacha_folders_frame(img, lines):
                fx, fy = pick_gacha_folder_coord(stagnant_streak)
                click_ui(drv, fx, fy, idle_guard_ms=idle_guard_ms, settle_s=0.40)
                last_clicked_coord = (fx, fy)
                action_taken = f"click_prologue_gacha_folder({fx:.3f},{fy:.3f})"

            elif find_line(lines, "^RESULT$", max_ny=0.28) and find_line(lines, "CALLING"):
                click_ui(drv, 0.50, 0.50, idle_guard_ms=idle_guard_ms, settle_s=0.25)
                action_taken = "advance_prologue_gacha_result(0.50,0.50)"

            elif find_line(lines, "前往剧情") and stagnant_streak < 3:
                ln_go = find_line(lines, "前往剧情")
                assert ln_go is not None
                click_ui(drv, ln_go["nx"], ln_go["ny"], idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (ln_go["nx"], ln_go["ny"])
                action_taken = f"click_go_to_story({ln_go['text']})"

            elif talk_overlay and stagnant_streak < 4:
                if is_near_failed((0.964, 0.048)) and find_line(lines, "稍后"):
                    click_ui(drv, 0.435, 0.715, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                    last_clicked_coord = (0.435, 0.715)
                    action_taken = "click_talk_later_fallback(0.435,0.715)"
                else:
                    click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                    last_clicked_coord = (0.964, 0.048)
                    action_taken = "close_talk_overlay_top_right_x(0.964,0.048)"

            elif tweety_state == "choose_reply" and stagnant_streak < 4:
                tx, ty = pick_tweety_reply_coord(lines, stagnant_streak)
                click_ui(drv, tx, ty, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (tx, ty)
                action_taken = f"click_tweety_reply({tx},{ty})"

            elif tweety_state == "close" and stagnant_streak < 4:
                click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (0.964, 0.048)
                action_taken = "close_tweety_overlay_top_right_x(0.964,0.048)"

            elif carousel_modal:
                action_taken = handle_carousel_modal_deterministic(drv, img, idle_guard_ms)

            elif login_bonus_modal and stagnant_streak < 4:
                click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                last_clicked_coord = (0.964, 0.048)
                action_taken = "close_monthly_login_bonus_x(0.964,0.048)"

            elif (
                story_hud["is_story"]
                and stagnant_streak < 4
                and not find_line(lines, "注意事项", "TOUCH", "START", "访客登入")
            ):
                action_taken, last_clicked_coord = fast_forward_story_step(
                    drv,
                    story_hud,
                    stagnant_streak,
                    is_near_failed,
                    idle_guard_ms,
                    skip_already_toggled=story_skip_toggled_in_ep,
                )
                if "toggle_skip" in action_taken:
                    story_skip_toggled_in_ep = True

            elif (
                not spot["has_top_bubble"]
                and not spot["has_bot_bubble"]
                and spot["pink_target"] is not None
                and stagnant_streak < 3
                and not is_near_failed(spot["pink_target"])
                and not find_line(lines, "5次招募", "招募5次", "TOUCH", "START", "访客登入", "注意事项")
            ):
                px_n, py_n = spot["pink_target"]
                click_ui(drv, px_n, py_n, idle_guard_ms=idle_guard_ms, settle_s=0.45)
                last_clicked_coord = (px_n, py_n)
                action_taken = f"click_pink_pointer_target({px_n},{py_n})"

            elif allow_ocr_reflex:
                # 1. Splash '注意事项' screen -> instant tap (no VLM needed!)
                if find_line(lines, "注意事项", "年满18周岁", "基本免费"):
                    click_ui(drv, 0.50, 0.55, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (0.50, 0.55)
                    action_taken = "click_splash_notice"

                # 4. EROLABS WebView Guest Login button (min_ny=0.30 avoids top title!)
                elif find_line(lines, "访客登入", "游客登录", "游客", "Guest", min_ny=0.30):
                    ln_guest = find_line(lines, "访客登入", "游客登录", "游客", "Guest", min_ny=0.30)
                    assert ln_guest is not None
                    gy = max(0.48, ln_guest["ny"] - 0.04)
                    click_ui(drv, ln_guest["nx"], gy, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (ln_guest["nx"], gy)
                    action_taken = f"click_guest_login({ln_guest['text']})"

                # 6. Agreement / Terms / Bulk Download / Commander Name OK
                elif find_line(lines, "同意", "接受", "下载", "协议", "条款", "名字", "昵称", "名称") and find_line(lines, "同意", "确定", "OK", min_ny=0.40):
                    ln_agree = find_line(lines, "同意", "确定", "OK", min_ny=0.40)
                    if ln_agree:
                        click_ui(drv, ln_agree["nx"], ln_agree["ny"], idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (ln_agree["nx"], ln_agree["ny"])
                        action_taken = f"click_modal_ok({ln_agree['text']})"

                # 7. Title Screen TOUCH TO START
                elif find_line(lines, "TOUCH", "START") or (find_line(lines, "少女庭园") and find_line(lines, "世界")):
                    title_click_streak += 1
                    if title_click_streak == 4:
                        log_info("[warn] 标题页连续 4 次点击无变化，检查输入通道（前台/遮挡/客户端响应）")
                    if title_click_streak >= 8:
                        fg = m.user32.GetForegroundWindow()
                        raise RuntimeError(
                            f"标题点击无响应：点击 TOUCH TO START {title_click_streak} 次画面无任何变化；"
                            f"前台窗口={fg} 游戏窗口={drv.hwnd} 前台是否游戏={fg == drv.hwnd}。"
                            "先确认游戏窗口在前台、未被遮挡，且真人手动点击能进入下一步，再重跑。"
                        )
                    click_ui(drv, 0.50, 0.865, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (0.50, 0.865)
                    action_taken = "click_touch_to_start"

                # 8. Tutorial Fixed 5-Pull Gacha
                elif find_line(lines, "5次招募", "招募5次"):
                    ln_5 = find_line(lines, "5次招募", "招募5次")
                    assert ln_5 is not None
                    click_ui(drv, ln_5["nx"], ln_5["ny"], idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (ln_5["nx"], ln_5["ny"])
                    action_taken = "click_tutorial_5_pull"

                # 8.5 Universal Tutorial Overlay Handler (Speech Cards, Pink Winged Pointer 🩷🪽, & Formation Drag!)
                #     Works across 关卡准备 (0-5 属性🔄 & 坦克前卫编队拖拽), 战斗, 序章地图, 强化, 招募引导!
                elif spot["has_top_bubble"] and stagnant_streak == 0:
                    click_ui(drv, 0.50, 0.20, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (0.50, 0.20)
                    action_taken = "click_tutorial_top_bubble(0.50,0.20)"
                elif spot["has_bot_bubble"] and stagnant_streak == 0:
                    click_ui(drv, 0.50, 0.77, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (0.50, 0.77)
                    action_taken = "click_tutorial_bot_bubble(0.50,0.77)"
                elif is_battle_prep_screen and spot["formation_drag"] is not None and stagnant_streak == 0:
                    x1, y1, x2, y2 = spot["formation_drag"]
                    drv.drag_fg(x1, y1, x2, y2, duration_ms=520, steps=22, idle_guard_ms=idle_guard_ms)
                    action_taken = f"drag_formation_tank_to_front({x1},{y1}->{x2},{y2})"
                elif stagnant_streak == 1 and (spot["has_top_bubble"] or spot["has_bot_bubble"]) and spot["cutout_luma"] >= 115:
                    cx_n, cy_n = spot["cutout_point"]
                    click_ui(drv, cx_n, cy_n, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (cx_n, cy_n)
                    action_taken = f"click_tutorial_spotlight_cutout({cx_n},{cy_n})"

                # 9. Generic modal Next / Close / Tap Screen / Reward OK / Battle Result during prologue
                elif find_line(lines, "获得了以下奖励", "获得", "确认", max_ny=0.35) and find_line(lines, "^OK$", "^确定$", min_ny=0.50):
                    ln_ok = find_line(lines, "^OK$", "^确定$", min_ny=0.50)
                    assert ln_ok is not None
                    click_ui(drv, ln_ok["nx"], ln_ok["ny"], idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (ln_ok["nx"], ln_ok["ny"])
                    action_taken = f"click_reward_modal_ok({ln_ok['text']})"
                elif find_line(lines, "^下一步$", "^继续$", "下一关"):
                    ln_adv = find_line(lines, "^下一步$", "^继续$", "下一关")
                    assert ln_adv is not None
                    click_ui(drv, ln_adv["nx"], ln_adv["ny"], idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (ln_adv["nx"], ln_adv["ny"])
                    action_taken = f"click_next({ln_adv['text']})"
                elif find_line(lines, "^关闭$", "点击屏幕", "TAP"):
                    if stagnant_streak == 1 and find_line(lines, "^确认$", max_ny=0.15) and find_line(lines, "^关闭$"):
                        # Blue-header info modal (e.g. 定位说明) has a top-right '×' button at (0.742, 0.082)
                        click_ui(drv, 0.742, 0.082, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (0.742, 0.082)
                        action_taken = "click_modal_header_x(0.742,0.082)"
                    else:
                        ln_next = find_line(lines, "^关闭$", "点击屏幕", "TAP")
                        assert ln_next is not None
                        click_ui(drv, ln_next["nx"], ln_next["ny"], idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (ln_next["nx"], ln_next["ny"])
                        action_taken = f"click_next({ln_next['text']})"

                # 9.5 Stage-select (序章 0-1..0-8) & Battle start buttons: 开始关卡 / 播放剧情 / 开始战斗
                elif find_line(lines, "开始关卡", "播放剧情", "^PLAY$", "开始剧情", "开始战斗", "战斗开始"):
                    ln_play = find_line(lines, "开始关卡", "播放剧情", "^PLAY$", "开始剧情", "开始战斗", "战斗开始")
                    assert ln_play is not None
                    click_ui(drv, ln_play["nx"], ln_play["ny"], idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (ln_play["nx"], ln_play["ny"])
                    action_taken = f"click_enter_stage({ln_play['text']})"

                # 9.6 Battle Prep (关卡准备): ONLY click 出击 when it is bright pink & unmasked!
                elif find_line(lines, "^出击$", "直接出击", min_ny=0.65) and is_sortie_button_enabled(img):
                    ln_auto_party = find_line(lines, "自动编队", "一键编队")
                    if stagnant_streak == 1 and ln_auto_party:
                        click_ui(drv, ln_auto_party["nx"], ln_auto_party["ny"], idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (ln_auto_party["nx"], ln_auto_party["ny"])
                        action_taken = f"click_auto_formation({ln_auto_party['text']})"
                    else:
                        ln_sortie = find_line(lines, "^出击$", "直接出击", min_ny=0.65)
                        assert ln_sortie is not None
                        click_ui(drv, ln_sortie["nx"], ln_sortie["ny"], idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (ln_sortie["nx"], ln_sortie["ny"])
                        action_taken = f"click_sortie({ln_sortie['text']})"

                # 9.7 True In-Battle HUD (TURN / QUEST — excludes 关卡准备!):
                elif is_in_battle_hud:
                    if stagnant_streak == 0:
                        time.sleep(0.45)
                        action_taken = "battle_auto_running_wait"

                elif find_line(lines, "LOADING"):
                    time.sleep(0.5)
                    action_taken = "wait_loading_overlay"

                # 9.8 Subpage Return-to-Home Reflex (after tutorial bond unlock or chapter 1 map)
                elif (
                    (is_subpage or find_line(lines, "1章1节"))
                    and not is_battle_prep_screen
                    and not has_tutorial_overlay
                    and not find_line(lines, "开始关卡", "播放剧情", "确认", "确定", "前往剧情", "5次招募", "招募5次")
                    and (find_line(lines, "好感度", "学员", "角色一览") or find_line(lines, "1章1节"))
                ):
                    ln_home = find_line(lines, "^首页$", min_ny=0.80)
                    hx, hy = (ln_home["nx"], ln_home["ny"]) if ln_home else (0.848, 0.055)
                    if not is_near_failed((hx, hy)):
                        click_ui(drv, hx, hy, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (hx, hy)
                        action_taken = f"return_to_home_lobby({hx},{hy})"

                # 10. Dialogue / Cutscene Fast-Forward fallback: allow dark story backgrounds (only block real tutorial overlays!)
                elif (
                    stagnant_streak == 0
                    and len(lines) >= 2
                    and not is_battle_prep_screen
                    and not is_in_battle_hud
                    and not has_tutorial_overlay
                    and not find_line(
                        lines,
                        "^TURN",
                        "^QUEST$",
                        "MAINQUEST",
                        "NEXTREWARD",
                        "通关奖励",
                        "开始关卡",
                        "播放剧情",
                        "出击准备",
                        "关卡准备",
                        "编队",
                        "出击",
                        "升级",
                        "强化",
                        "胜利",
                        "学员",
                        "招募",
                        "礼物",
                        "^TALK$",
                        "来电中",
                        "字幕",
                    )
                ):
                    force_game_foreground(drv, settle_s=0.05, quiet=True)
                    drv.ctrl_skip_fg(duration_ms=1400, idle_guard_ms=idle_guard_ms)
                    action_taken = "ctrl_skip_1400ms"

        # =====================================================================
        # STAGE 2: CLAIM RESOURCES FROM PRESENT BOX (礼物 + 全服共享礼物 -> 批量领取)
        # =====================================================================
        elif stage == "claim_gifts":
            in_gift_box = bool(find_line(lines, "礼物盒", max_ny=0.12) or find_line(lines, "领取记录", max_nx=0.16))

            if find_line(lines, "是否跳过"):
                ln_ok = find_line(lines, "确定", "OK", "^跳过$", min_ny=0.45)
                nx, ny = (ln_ok["nx"], ln_ok["ny"]) if ln_ok else (0.62, 0.62)
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (nx, ny)
                action_taken = f"claim_gifts_confirm_skip({nx},{ny})"
            elif talk_overlay and stagnant_streak < 4:
                click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                last_clicked_coord = (0.964, 0.048)
                action_taken = "close_talk_overlay_top_right_x(0.964,0.048)"
            elif tweety_state == "choose_reply" and stagnant_streak < 4:
                tx, ty = pick_tweety_reply_coord(lines, stagnant_streak)
                click_ui(drv, tx, ty, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (tx, ty)
                action_taken = f"claim_gifts_tweety_reply({tx},{ty})"
            elif tweety_state == "close" and stagnant_streak < 4:
                click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (0.964, 0.048)
                action_taken = "claim_gifts_close_tweety_x(0.964,0.048)"
            elif carousel_modal:
                action_taken = handle_carousel_modal_deterministic(drv, img, idle_guard_ms)
            elif login_bonus_modal and stagnant_streak < 4:
                click_ui(drv, 0.964, 0.048, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                last_clicked_coord = (0.964, 0.048)
                action_taken = "close_monthly_login_bonus_x(0.964,0.048)"
            elif story_hud["is_story"] and stagnant_streak < 4:
                action_taken, last_clicked_coord = fast_forward_story_step(
                    drv,
                    story_hud,
                    stagnant_streak,
                    is_near_failed,
                    idle_guard_ms,
                    skip_already_toggled=story_skip_toggled_in_ep,
                )
                if "toggle_skip" in action_taken:
                    story_skip_toggled_in_ep = True
            elif find_line(lines, "前往剧情") and stagnant_streak < 3:
                ln_go = find_line(lines, "前往剧情")
                assert ln_go is not None
                click_ui(drv, ln_go["nx"], ln_go["ny"], idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (ln_go["nx"], ln_go["ny"])
                action_taken = f"claim_gifts_go_story({ln_go['nx']},{ln_go['ny']})"
            elif find_line(lines, "^公告$", max_ny=0.14):
                click_ui(drv, 0.925, 0.083, idle_guard_ms=idle_guard_ms, settle_s=0.60)
                last_clicked_coord = (0.925, 0.083)
                action_taken = "close_notice_modal_x(0.925,0.083)"
            elif has_blue_center_modal_header(img) or find_line(lines, "道具详情", "获得了以下奖励", "领取结果"):
                fresh_img, _ = capture_live_client(drv)
                if not has_blue_center_modal_header(fresh_img):
                    time.sleep(0.35)
                    action_taken = "gift_popup_already_closed_wait"
                else:
                    cx, cy = (0.500, 0.885) if is_near_failed((0.743, 0.083)) else (0.743, 0.083)
                    click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                    last_clicked_coord = (cx, cy)
                    action_taken = f"dismiss_gift_popup_x({cx},{cy})"
            elif allow_ocr_reflex:
                if in_gift_box:
                    if is_claim_all_enabled(img):
                        fresh_img, _ = capture_live_client(drv)
                        if has_blue_center_modal_header(fresh_img):
                            click_ui(drv, 0.743, 0.083, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                            last_clicked_coord = (0.743, 0.083)
                            action_taken = "close_gift_modal_before_claim(0.743,0.083)"
                        elif is_claim_all_enabled(fresh_img):
                            click_ui(drv, 0.897, 0.804, idle_guard_ms=idle_guard_ms, settle_s=0.35)
                            gifts_claimed = True
                            last_clicked_coord = (0.897, 0.804)
                            closed_reward = False
                            for _ in range(3):
                                time.sleep(0.40)
                                poll_img, _ = capture_live_client(drv)
                                if has_blue_center_modal_header(poll_img):
                                    click_ui(drv, 0.743, 0.083, idle_guard_ms=idle_guard_ms, settle_s=0.60)
                                    closed_reward = True
                                    break
                            action_taken = (
                                "click_claim_all_and_close_reward(0.897,0.804)"
                                if closed_reward
                                else "click_claim_all(0.897,0.804)"
                            )
                        else:
                            time.sleep(0.30)
                            action_taken = "claim_all_state_changed_wait"
                    elif not is_shared_gift_tab_selected(img) and not shared_gift_tab_checked:
                        click_ui(drv, 0.064, 0.495, idle_guard_ms=idle_guard_ms, settle_s=0.80)
                        chk_img, _ = capture_live_client(drv)
                        if is_shared_gift_tab_selected(chk_img):
                            shared_gift_tab_checked = True
                        last_clicked_coord = (0.064, 0.495)
                        action_taken = f"switch_to_shared_gift_tab(0.064,0.495)[selected={shared_gift_tab_checked}]"
                    else:
                        ln_gacha = find_line(lines, "^招募$", min_ny=0.80)
                        gx, gy = (ln_gacha["nx"], ln_gacha["ny"]) if ln_gacha else (0.864, 0.945)
                        click_ui(drv, gx, gy, idle_guard_ms=idle_guard_ms, settle_s=1.05)
                        stage = "gacha_standard"
                        last_clicked_coord = (gx, gy)
                        action_taken = f"gifts_done_go_gacha({gx},{gy})"
                elif find_line(lines, "LOADING"):
                    time.sleep(0.5)
                    action_taken = "claim_gifts_wait_loading"
                elif is_subpage or find_line(lines, "1章1节", "好感度", "^剧情$", "^关卡$", "^排名$", max_ny=0.14):
                    hx, hy = (0.351, 0.950) if is_near_failed((0.848, 0.052)) else (0.848, 0.052)
                    exit_res = exit_subpage_to_home_safely(drv, hx, hy, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (hx, hy) if "skip" not in exit_res else None
                    action_taken = f"claim_gifts_{exit_res}"
                elif find_line(lines, "^礼物$", min_nx=0.88, max_ny=0.35):
                    ln_gift = find_line(lines, "^礼物$", min_nx=0.88, max_ny=0.35)
                    assert ln_gift is not None
                    click_ui(drv, ln_gift["nx"], ln_gift["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.90)
                    last_clicked_coord = (ln_gift["nx"], ln_gift["ny"])
                    action_taken = "open_gift_box"
                else:
                    click_ui(drv, 0.958, 0.235, idle_guard_ms=idle_guard_ms, settle_s=0.90)
                    last_clicked_coord = (0.958, 0.235)
                    action_taken = "click_calibrated_gift_icon(0.958,0.235)"

        # =====================================================================
        # STAGE 3: STANDARD POOL (普通招募) DETERMINISTIC PULL LOOP
        # =====================================================================
        elif stage == "gacha_standard":
            is_spend_modal = bool(
                find_line(lines, "是否使用", "进行10次招募", "进行1次招募", "进行普通招募", "将优先消耗")
            )
            is_settled_result = (not is_spend_modal) and bool(
                find_line(lines, "再招募一次", "前往招募首页", "再来10次", min_ny=0.86)
            )
            is_insufficient = entered_standard_gacha and bool(
                find_line(lines, "无法进行更多招募", "购买宝石", "前往商店", "数量不足", "钻石不足")
            )
            is_banner_page = (not is_spend_modal) and (not is_settled_result) and bool(
                find_line(lines, "招募概率", "招募说明", "招募10次")
            )
            is_wishlist_window = bool(
                find_line(lines, "心愿单设置", "心愿单说明", "全部设置完毕", "从各属性中选择", "选择心愿")
                or (
                    find_line(lines, "心愿单", max_ny=0.18)
                    and find_line(lines, "取消", "关闭", "保存", "确定", min_ny=0.75)
                )
            )
            is_unlock_or_info_modal = (not is_spend_modal) and (not is_settled_result) and bool(
                find_line(lines, "功能解锁", "解锁条件", max_ny=0.45)
                or find_line(lines, "已满足心愿单", "心愿单的解锁", max_ny=0.65)
            )

            # 0A. Feature-unlock / info popup (e.g. 40 pulls -> 功能解锁 -> 已满足心愿单的解锁条件！ -> 关闭)
            if is_unlock_or_info_modal and allow_ocr_reflex:
                ln_close = find_line(lines, "^关闭$", "关闭", "^确定$", "OK", min_ny=0.60)
                cx, cy = (ln_close["nx"], ln_close["ny"]) if ln_close else (0.50, 0.76)
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (cx, cy)
                action_taken = f"dismiss_gacha_unlock_modal({cx:.3f},{cy:.3f})"

            # 0B. Tutorial spotlight / winged pink pointer (e.g. 心愿单 [未设置] @ 40 pulls)
            elif spot["pink_target"] is not None and allow_ocr_reflex:
                px, py = spot["pink_target"]
                click_ui(drv, px, py, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (px, py)
                action_taken = f"click_gacha_tutorial_pink_target({px:.3f},{py:.3f})"

            elif spot["has_top_bubble"] and allow_ocr_reflex:
                click_ui(drv, 0.50, 0.20, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (0.50, 0.20)
                action_taken = "dismiss_gacha_tutorial_top_bubble"

            elif (spot["has_bot_bubble"] or find_line(lines, "缩小招募池", "每种属性都可以设定")) and allow_ocr_reflex:
                click_ui(drv, 0.50, 0.76, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (0.50, 0.76)
                action_taken = "dismiss_gacha_tutorial_bot_bubble"

            elif has_tutorial_overlay and spot["cutout_point"] is not None and stagnant_streak == 1:
                cx, cy = spot["cutout_point"]
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (cx, cy)
                action_taken = f"click_gacha_tutorial_cutout({cx:.3f},{cy:.3f})"

            # 0C. Wishlist selection/setup modal when no tutorial spotlight target remains
            elif is_wishlist_window and not has_tutorial_overlay and allow_ocr_reflex:
                ln_close = find_line(lines, "^取消$", "取消", "^关闭$", "关闭", "^返回$", min_ny=0.72)
                cx, cy = (ln_close["nx"], ln_close["ny"]) if ln_close else (0.822, 0.083)
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (cx, cy)
                action_taken = f"close_wishlist_window({cx:.3f},{cy:.3f})"

            # 1. Out of currency notice dialog
            elif is_insufficient:
                live_img, _ = capture_live_client(drv)
                live_has_modal = has_blue_center_modal_header(live_img) or bool(
                    find_line(drv.ocr(live_img), "无法进行更多招募", "购买宝石", "数量不足", "钻石不足")
                )
                if not live_has_modal:
                    time.sleep(0.25)
                    action_taken = "ignore_stale_insufficient_modal"
                else:
                    ln_cancel = find_line(lines, "^取消$", "取消", "^关闭$", "关闭", "^返回$", "^确定$", "^OK$")
                    cx, cy = (ln_cancel["nx"], ln_cancel["ny"]) if ln_cancel else (0.743, 0.083)
                    click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                    exhausted_10_pull = True
                    if attempted_1_pull:
                        exhausted_1_pull = True
                    if exhausted_10_pull and exhausted_1_pull:
                        stage = "verify_ssr_roster"
                        exit_res = exit_subpage_to_home_safely(drv, 0.848, 0.052, idle_guard_ms=idle_guard_ms)
                        action_taken = f"gacha_currency_exhausted_{exit_res}"
                    else:
                        action_taken = "dismiss_insufficient_currency_modal"

            # 2. Spend Confirmation Popup ('是否使用以下道具进行普通招募 10次/1次？')
            elif is_spend_modal:
                if find_line(lines, "LOADING"):
                    time.sleep(0.85)
                    action_taken = "wait_gacha_spend_loading"
                else:
                    fresh_img, _ = capture_live_client(drv)
                    if not has_blue_center_modal_header(fresh_img):
                        time.sleep(0.35)
                        action_taken = "abort_stale_spend_modal"
                    elif is_spend_confirm_enabled(fresh_img):
                        click_ui(drv, 0.558, 0.886, idle_guard_ms=idle_guard_ms, settle_s=1.10)
                        last_clicked_coord = (0.558, 0.886)
                        action_taken = "confirm_gacha_spend(0.558,0.886)"
                    else:
                        click_ui(drv, 0.743, 0.083, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                        if find_line(lines, "10次", max_ny=0.45):
                            exhausted_10_pull = True
                        else:
                            exhausted_1_pull = True
                        if exhausted_10_pull and exhausted_1_pull:
                            stage = "verify_ssr_roster"
                            exit_res = exit_subpage_to_home_safely(drv, 0.848, 0.052, idle_guard_ms=idle_guard_ms)
                            action_taken = f"gacha_spend_disabled_{exit_res}"
                        else:
                            action_taken = "cancel_disabled_gacha_spend_x(0.743,0.083)"

            # 3. Settled RESULT screen ('前往招募首页' + '再招募一次' visible at bottom)
            elif is_settled_result:
                pulls_done += 1
                res_img_path = round_dir / f"gacha-result-{pulls_done:02d}.png"
                shutil.copy2(frame_path, res_img_path)
                fresh_img, _ = capture_live_client(drv)
                if has_blue_center_modal_header(fresh_img):
                    time.sleep(0.25)
                    action_taken = "settled_result_modal_already_open_wait"
                else:
                    ln_again = find_line(lines, "再招募一次", "再来10次", min_ny=0.86)
                    ln_home = find_line(lines, "前往招募首页", "前往招募", min_ny=0.86)
                    if (not exhausted_10_pull) and ln_again and (not is_near_failed((ln_again["nx"], ln_again["ny"]))):
                        click_ui(drv, ln_again["nx"], ln_again["ny"], idle_guard_ms=idle_guard_ms)
                        poll_until_spend_modal_or_change(drv)
                        last_clicked_coord = (ln_again["nx"], ln_again["ny"])
                        action_taken = f"post_pull_continue({ln_again['text']})"
                    elif ln_home:
                        click_ui(drv, ln_home["nx"], ln_home["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.85)
                        last_clicked_coord = (ln_home["nx"], ln_home["ny"])
                        action_taken = f"post_pull_return_banner({ln_home['text']})"
                    else:
                        click_ui(drv, 0.721, 0.940, idle_guard_ms=idle_guard_ms, settle_s=0.85)
                        last_clicked_coord = (0.721, 0.940)
                        action_taken = "post_pull_return_banner(0.721,0.940)"

            # 4. Gacha animation / 3 CONFIDENTIAL cyan folders / card flip RESULT+CALLING
            elif find_line(lines, "^SKIP$", "^跳过$"):
                ln_sk = find_line(lines, "^SKIP$", "^跳过$")
                assert ln_sk is not None
                click_ui(drv, ln_sk["nx"], ln_sk["ny"], idle_guard_ms=idle_guard_ms)
                action_taken = "skip_gacha_anim"
            elif is_gacha_folders_frame(img, lines):
                fx, fy = pick_gacha_folder_coord(stagnant_streak)
                click_ui(drv, fx, fy, idle_guard_ms=idle_guard_ms, settle_s=0.40)
                last_clicked_coord = (fx, fy)
                action_taken = f"click_gacha_folder({fx:.3f},{fy:.3f})"
            elif find_line(lines, "^RESULT$", max_ny=0.28) and find_line(lines, "CALLING"):
                click_ui(drv, 0.50, 0.50, idle_guard_ms=idle_guard_ms, settle_s=0.25)
                action_taken = "advance_gacha_animation(0.50,0.50)"

            # 5. Gacha Banner Page (普通招募) or navigate from Home/Subpage
            elif is_banner_page and allow_ocr_reflex and not has_tutorial_overlay:
                is_std_selected = bool(
                    find_line(lines, "普通招募", "每日04", "1日1次", min_nx=0.45, max_nx=0.82, min_ny=0.55, max_ny=0.80)
                )
                if not is_std_selected:
                    ln_std = find_line(lines, "普通招募", max_nx=0.25)
                    bx, by = (ln_std["nx"], ln_std["ny"]) if ln_std else (0.095, 0.215)
                    click_ui(drv, bx, by, idle_guard_ms=idle_guard_ms)
                    entered_standard_gacha = True
                    action_taken = f"select_standard_banner({bx},{by})"
                else:
                    entered_standard_gacha = True
                    tickets, diamonds = parse_gacha_top_currencies(lines)
                    can_10 = (not exhausted_10_pull) and (
                        (tickets is not None and tickets >= 10)
                        or (diamonds is not None and diamonds >= 3000)
                        or (tickets is None and diamonds is None)
                    )
                    can_1 = (not exhausted_1_pull) and (
                        (tickets is not None and tickets >= 1)
                        or (diamonds is not None and diamonds >= 300)
                        or (tickets is None and diamonds is None)
                    )
                    if can_10:
                        fresh_img, _ = capture_live_client(drv)
                        if has_blue_center_modal_header(fresh_img):
                            time.sleep(0.25)
                            action_taken = "spend_modal_already_open_before_10_pull"
                        else:
                            click_ui(drv, 0.908, 0.800, idle_guard_ms=idle_guard_ms)
                            poll_until_spend_modal_or_change(drv)
                            last_clicked_coord = (0.908, 0.800)
                            action_taken = f"click_10_pull(0.908,0.800)[t={tickets},d={diamonds}]"
                    elif can_1:
                        fresh_img, _ = capture_live_client(drv)
                        if has_blue_center_modal_header(fresh_img):
                            time.sleep(0.25)
                            action_taken = "spend_modal_already_open_before_1_pull"
                        else:
                            ln_1_free = find_line(lines, "招募1次", "1次招募", min_nx=0.66, max_nx=0.82, min_ny=0.72, max_ny=0.85)
                            px, py = (ln_1_free["nx"], 0.800) if ln_1_free else (0.738, 0.800)
                            attempted_1_pull = True
                            click_ui(drv, px, py, idle_guard_ms=idle_guard_ms)
                            poll_until_spend_modal_or_change(drv)
                            last_clicked_coord = (px, py)
                            action_taken = f"click_1_pull_free({px},{py})[t={tickets},d={diamonds}]"
                    else:
                        exhausted_10_pull = True
                        exhausted_1_pull = True
                        stage = "verify_ssr_roster"
                        exit_res = exit_subpage_to_home_safely(drv, 0.848, 0.052, idle_guard_ms=idle_guard_ms)
                        action_taken = f"gacha_all_spent_{exit_res}[t={tickets},d={diamonds}]"

            elif find_line(lines, "注意事项", "年满18周岁", "基本免费"):
                click_ui(drv, 0.50, 0.55, idle_guard_ms=idle_guard_ms)
                action_taken = "gacha_tap_splash_notice"

            elif allow_ocr_reflex:
                has_nav_or_home = is_subpage or bool(
                    find_line(lines, "^首页$", "^剧情$", "^关卡$", "^学员$", "^道具$", "^招募$", "^商店$", min_ny=0.82)
                )
                if entered_standard_gacha and not has_nav_or_home:
                    click_ui(drv, 0.535, 0.625, idle_guard_ms=idle_guard_ms, settle_s=0.30)
                    action_taken = "advance_gacha_anim_tap(0.535,0.625)"
                else:
                    ln_g = find_line(lines, "^招募$", min_ny=0.85)
                    gx, gy = (ln_g["nx"], ln_g["ny"]) if ln_g else (0.864, 0.945)
                    click_ui(drv, gx, gy, idle_guard_ms=idle_guard_ms, settle_s=1.05)
                    action_taken = f"enter_gacha_page({gx},{gy})"

        # =====================================================================
        # STAGE 3.5: AUTHORITATIVE SSR VERIFICATION VIA < 学员列表 -> DETAIL
        # =====================================================================
        elif stage == "verify_ssr_roster":
            roster_unlock_modal = bool(
                find_line(lines, "功能解锁", "解锁条件", max_ny=0.45)
                or find_line(lines, "已满足心愿单", "心愿单的解锁", max_ny=0.65)
            )
            roster_wishlist_modal = bool(
                find_line(lines, "心愿单设置", "心愿单说明", "全部设置完毕", "从各属性中选择", "选择心愿")
                or (
                    find_line(lines, "心愿单", max_ny=0.18)
                    and find_line(lines, "取消", "关闭", "保存", "确定", min_ny=0.75)
                )
            )
            if find_line(lines, "是否跳过"):
                ln_ok = find_line(lines, "确定", "OK", "^跳过$", min_ny=0.45)
                nx, ny = (ln_ok["nx"], ln_ok["ny"]) if ln_ok else (0.62, 0.62)
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms)
                action_taken = f"roster_confirm_skip({nx},{ny})"
            elif roster_unlock_modal and allow_ocr_reflex:
                ln_close = find_line(lines, "^关闭$", "关闭", "^确定$", "OK", min_ny=0.60)
                cx, cy = (ln_close["nx"], ln_close["ny"]) if ln_close else (0.50, 0.76)
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (cx, cy)
                action_taken = f"roster_dismiss_unlock_modal({cx:.3f},{cy:.3f})"
            elif roster_wishlist_modal and not has_tutorial_overlay and allow_ocr_reflex:
                ln_close = find_line(lines, "^取消$", "取消", "^关闭$", "关闭", "^返回$", min_ny=0.72)
                cx, cy = (ln_close["nx"], ln_close["ny"]) if ln_close else (0.822, 0.083)
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                last_clicked_coord = (cx, cy)
                action_taken = f"roster_close_wishlist_window({cx:.3f},{cy:.3f})"
            elif has_blue_center_modal_header(img) or find_line(lines, "道具详情", "钻石详情", max_ny=0.22):
                live_img, _ = capture_live_client(drv)
                if not has_blue_center_modal_header(live_img):
                    time.sleep(0.25)
                    action_taken = "roster_popup_already_closed_wait"
                else:
                    cx, cy = (0.500, 0.885) if is_near_failed((0.743, 0.083)) else (0.743, 0.083)
                    click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                    last_clicked_coord = (cx, cy)
                    action_taken = f"roster_dismiss_blue_modal_x({cx:.3f},{cy:.3f})"
            elif find_line(lines, "^公告$", max_ny=0.14):
                click_ui(drv, 0.925, 0.083, idle_guard_ms=idle_guard_ms, settle_s=0.60)
                last_clicked_coord = (0.925, 0.083)
                action_taken = "roster_close_notice_modal_x(0.925,0.083)"
            elif spot["pink_target"] is not None and allow_ocr_reflex:
                px, py = spot["pink_target"]
                click_ui(drv, px, py, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (px, py)
                action_taken = f"click_roster_tutorial_pink_target({px:.3f},{py:.3f})"
            elif spot["has_top_bubble"] and allow_ocr_reflex:
                click_ui(drv, 0.50, 0.20, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (0.50, 0.20)
                action_taken = "dismiss_roster_tutorial_bubble"
            elif spot["has_bot_bubble"] and allow_ocr_reflex:
                click_ui(drv, 0.50, 0.78, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (0.50, 0.78)
                action_taken = "dismiss_roster_tutorial_bot_bubble"
            elif has_tutorial_overlay and spot["cutout_point"] is not None and stagnant_streak == 1:
                cx, cy = spot["cutout_point"]
                click_ui(drv, cx, cy, idle_guard_ms=idle_guard_ms)
                last_clicked_coord = (cx, cy)
                action_taken = f"click_roster_tutorial_cutout({cx:.3f},{cy:.3f})"
            elif find_line(lines, "学员列表", max_ny=0.12) or find_line(lines, "突破上限", "获取顺序", max_ny=0.22):
                verify_owned_ssrs_in_roster(
                    drv=drv,
                    img=img,
                    lines=lines,
                    round_dir=round_dir,
                    tracker=tracker,
                    idle_guard_ms=idle_guard_ms,
                    target_specs=target_specs,
                )
                verdict = tracker.evaluate_graduation(required_distinct=required_target_count)
                ledger.append("round_evaluated", {"round": round_idx, "pulls_done": pulls_done, "verdict": verdict})
                if verdict["should_stop"]:
                    return drv, {"verdict": verdict, "pulls_done": pulls_done, "round_dir": str(round_dir)}
                log_info(f"🔄 [本轮未达标] {verdict['reason']} -> 优先尝试游戏内【返回标题 -> 账号数据删除】（免重登EROLABS免验证码）")
                stage = "reset_after_round"
                reset_attempts = 0
                reached_title_during_reset = False
                title_menu_clicks = 0
                continue
            elif allow_ocr_reflex and not has_tutorial_overlay:
                in_gacha_scene = bool(
                    find_line(lines, "^招募$", "兑换", max_ny=0.12)
                    or find_line(lines, "招募概率", "招募说明", "社团招募", "心愿单")
                )
                is_students_submenu = is_students_submenu_open_visual(img) or bool(
                    find_line(lines, "^好感度$", "好感度", min_nx=0.48, max_nx=0.80, min_ny=0.22, max_ny=0.44)
                    or find_line(lines, "角色强化", min_nx=0.20, max_nx=0.52, min_ny=0.60, max_ny=0.84)
                    or find_line(lines, "等级链接", min_nx=0.45, max_nx=0.82, min_ny=0.65, max_ny=0.86)
                    or find_line(lines, "^角色一览$", "角色一览", min_nx=0.48, max_nx=0.72, min_ny=0.46, max_ny=0.65)
                )
                if is_students_submenu and in_gacha_scene:
                    # CharacterTopWindow opened over < 招募 cannot jump to < 学员列表; close submenu X (0.965, 0.058) first!
                    click_ui(drv, 0.965, 0.058, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                    last_clicked_coord = (0.965, 0.058)
                    action_taken = "close_submenu_over_gacha_x(0.965,0.058)"
                elif in_gacha_scene or find_line(lines, "角色一览", max_ny=0.12) or find_line(lines, "总亲密度", "所属校舍", "更换服装") or (
                    is_subpage and not find_line(lines, "学员列表", max_ny=0.12)
                ):
                    # Always return to 首页 Home Lobby first before opening 学员!
                    ln_home_bot = find_line(lines, "^首页$", min_ny=0.85)
                    if is_near_failed((0.848, 0.052)) and ln_home_bot:
                        hx, hy = ln_home_bot["nx"], ln_home_bot["ny"]
                    elif is_near_failed((0.848, 0.052)):
                        hx, hy = 0.351, 0.950
                    else:
                        hx, hy = 0.848, 0.052
                    action_taken = exit_subpage_to_home_safely(drv, hx, hy, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (hx, hy) if "skip" not in action_taken else None
                else:
                    submenu_portal_tries += 1
                    ln_ch = find_line(lines, "^学员$", min_ny=0.85)
                    students_xy = (ln_ch["nx"], ln_ch["ny"]) if ln_ch else (0.690, 0.949)
                    action_taken, last_clicked_coord = open_students_roster_from_home(
                        drv,
                        submenu_portal_tries,
                        idle_guard_ms=idle_guard_ms,
                        students_xy=students_xy,
                    )

        # =====================================================================
        # STAGE 4: END-OF-ROUND RESET
        # Priority 1: Official in-game ≡ -> 返回标题界面 -> 标题页 ≡ -> 账号数据删除/删除数据
        #             (Keeps EROLABS SDK session alive so NO login CAPTCHA is triggered!)
        # Priority 2: Fallback offline credential clear if client hides in-game delete.
        # =====================================================================
        elif stage == "reset_after_round":
            reset_attempts += 1

            def _offline_reset_and_relaunch(reason_msg: str) -> tuple[m.MuvLuvWindowDriver, dict]:
                log_info(reason_msg)
                drv.close_stream()
                clear_local_guest_credentials_offline()
                new_drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=True, timeout_s=45.0)
                m.mute_process_audio_sessions(new_drv.pid)
                time.sleep(4.0)
                return new_drv, {
                    "verdict": tracker.evaluate_graduation(required_distinct=required_target_count),
                    "pulls_done": pulls_done,
                    "round_dir": str(round_dir),
                }

            delete_blocked = bool(find_line(lines, "账号无法删除", "无法创建新账号"))
            title_menu_no_acct = bool(
                find_line(lines, "清除缓存")
                and not find_line(lines, "账号管理", "帐号管理", "账号数据删除", "删除数据")
            )
            acct_mgmt_no_del = bool(
                find_line(lines, "用户ID", "玩家ID", "用户等级")
                and not find_line(lines, "账号数据删除", "删除数据", "删除保存在")
            )
            confirm_return_title = bool(
                find_line(lines, "返回标题界面吗", "确定返回标题", "记录将不会保存")
                or (find_line(lines, "返回标题") and find_line(lines, "^取消$", "取消", min_ny=0.50))
            )
            in_global_menu = bool(
                find_line(lines, "各项设置", "个人资料设置", "主页设置", "输入兑换码")
                or find_line(lines, "^返回标题界面$", "返回标题界面", max_nx=0.42, min_ny=0.48, max_ny=0.64)
            )

            # 1. In-game deletion finished!
            if find_line(lines, "账号数据已删除", "数据已删除"):
                ln_ok = find_line(lines, "^确定$", "^OK$", "^0K$", "^关闭$", "确定", "关闭", min_ny=0.45)
                nx, ny = (ln_ok["nx"], ln_ok["ny"]) if ln_ok else (0.50, 0.65)
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms, settle_s=1.50)
                return drv, {
                    "verdict": tracker.evaluate_graduation(required_distinct=required_target_count),
                    "pulls_done": pulls_done,
                    "round_dir": str(round_dir),
                }

            # 2. Client hides or blocks in-game delete -> instant offline credential clear (0 wasted steps)
            elif delete_blocked or title_menu_no_acct or acct_mgmt_no_del:
                return _offline_reset_and_relaunch(
                    "[Reset] 客户端未开放或限制游戏内删档，立即执行本地凭证清理重启下一轮..."
                )

            # 3. Terms / First Delete Confirmation ('请务必确认以下注意事项' / '需要同意注意事项' / '确定要删除保存在设备上的')
            elif find_line(lines, "需要同意注意事项", "请务必确认以下注意事项", "确定要删除保存在", "游玩数据将全部删除"):
                ln_agree = find_line(lines, "同意注意事项", "需要同意", "同意上述", "^同意$")
                if ln_agree:
                    click_ui(drv, max(0.28, ln_agree["nx"] - 0.10), ln_agree["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.25)
                ln_yes = find_line(lines, "^删除数据$", "^确定$", "^OK$", "^0K$", "^删除$", min_ny=0.55)
                ln_cancel = find_line(lines, "^取消$", "取消", min_ny=0.55)
                if ln_yes:
                    nx, ny = ln_yes["nx"], ln_yes["ny"]
                elif ln_cancel and ln_cancel["nx"] < 0.48:
                    nx, ny = 0.592, ln_cancel["ny"]
                else:
                    nx, ny = 0.592, 0.820
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                action_taken = f"confirm_delete_terms({nx:.3f},{ny:.3f})"

            # 4. Final Delete Confirmation ('确定要删除吗？' / '删除后的数据将无法恢复' / '点击确定将执行删除')
            elif find_line(lines, "确定要删除", "无法恢复", "点击确定将执行删除", "数据将会丢失"):
                ln_yes = find_line(lines, "^确定$", "^OK$", "^0K$", "^删除$", "^删除数据$", "^是$", min_ny=0.48)
                ln_cancel = find_line(lines, "^取消$", "取消", min_ny=0.48)
                if ln_yes:
                    nx, ny = ln_yes["nx"], ln_yes["ny"]
                elif ln_cancel and ln_cancel["nx"] < 0.48:
                    nx, ny = 0.592, ln_cancel["ny"]
                else:
                    nx, ny = 0.592, 0.650
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms, settle_s=1.20)
                action_taken = f"confirm_final_delete({nx:.3f},{ny:.3f})"

            # 5. AccountDeleteOrRequestKeyIssueWindow / AccountManagementWindow ('删除数据' / '账号数据删除' — never '请求码'!)
            elif find_line(lines, "^删除数据$", "^账号数据删除$", "删除保存在设备上"):
                ln_del = find_line(lines, "^删除数据$", "^账号数据删除$", "删除保存在设备上")
                assert ln_del is not None
                click_ui(drv, ln_del["nx"], ln_del["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.65)
                action_taken = f"click_delete_data_btn({ln_del['text']})"

            # 6. TitleMenuWindow -> '账号管理'
            elif find_line(lines, "^账号管理$", "^帐号管理$", "账号管理", "帐号管理"):
                ln_acct = find_line(lines, "^账号管理$", "^帐号管理$", "账号管理", "帐号管理")
                assert ln_acct is not None
                click_ui(drv, ln_acct["nx"], ln_acct["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.65)
                action_taken = f"open_account_management({ln_acct['text']})"

            # 7. Confirm Return to Title ('确定返回标题界面吗？')
            elif confirm_return_title:
                ln_ok = find_line(lines, "^OK$", "^0K$", "^确定$", "^是$", min_ny=0.50)
                ln_cancel = find_line(lines, "^取消$", "取消", min_ny=0.50)
                if ln_ok:
                    nx, ny = ln_ok["nx"], ln_ok["ny"]
                elif ln_cancel and ln_cancel["nx"] < 0.48:
                    nx, ny = 0.592, ln_cancel["ny"]
                else:
                    nx, ny = 0.592, 0.650
                click_ui(drv, nx, ny, idle_guard_ms=idle_guard_ms, settle_s=1.80)
                action_taken = f"confirm_return_to_title({nx:.3f},{ny:.3f})"

            # 8. In-game GlobalMenu -> '返回标题界面' (calibrated (0.284, 0.555), NEVER '登出' at (0.411, 0.555)!)
            elif in_global_menu:
                ln_ret = find_line(lines, "返回标题界面", "^返回标题$")
                rx, ry = (ln_ret["nx"], ln_ret["ny"]) if ln_ret else (0.284, 0.555)
                click_ui(drv, rx, ry, idle_guard_ms=idle_guard_ms, settle_s=0.55)
                action_taken = f"click_return_to_title({rx:.3f},{ry:.3f})"

            # 9. Splash / Loading transition while returning to Title Screen
            elif find_line(lines, "注意事项", "年满18周岁", "基本免费"):
                reset_attempts = max(0, reset_attempts - 1)
                click_ui(drv, 0.50, 0.55, idle_guard_ms=idle_guard_ms)
                action_taken = "reset_tap_splash_notice"
            elif find_line(lines, "EROLABS", "LOADING"):
                reset_attempts = max(0, reset_attempts - 1)
                time.sleep(0.45)
                action_taken = "reset_wait_transition"

            # 10. Title Screen ('TOUCH TO START' / '世界02-02' / 'ID:点击显示') -> open top-right ≡ (0.955, 0.068)
            elif find_line(lines, "TOUCH", "START", "点击显示") or (find_line(lines, "少女庭园") and find_line(lines, "世界")):
                reached_title_during_reset = True
                if title_menu_clicks < 2:
                    title_menu_clicks += 1
                    click_ui(drv, 0.955, 0.068, idle_guard_ms=idle_guard_ms, settle_s=0.75)
                    action_taken = f"open_title_hamburger_menu_{title_menu_clicks}(0.955,0.068)"
                else:
                    return _offline_reset_and_relaunch(
                        "[Reset] 标题页菜单未响应或无账号管理入口，执行本地凭证清理重启下一轮..."
                    )

            # 11. Any in-game screen -> open top-right ≡ (0.963, 0.052) or fallback after 8 attempts
            elif reset_attempts >= 8:
                return _offline_reset_and_relaunch("[Reset] 达到游戏内重置尝试上限，切换为本地凭证清理重启下一轮...")
            else:
                ln_close = find_line(lines, "^关闭$", min_ny=0.60)
                if ln_close:
                    click_ui(drv, ln_close["nx"], ln_close["ny"], idle_guard_ms=idle_guard_ms, settle_s=0.55)
                    action_taken = "close_submodal_before_menu"
                elif recent_actions and recent_actions[-1] == "open_home_hamburger_menu(0.963,0.052)":
                    time.sleep(0.65)
                    action_taken = "wait_global_menu_open"
                else:
                    click_ui(drv, 0.963, 0.052, idle_guard_ms=idle_guard_ms, settle_s=0.65)
                    action_taken = "open_home_hamburger_menu(0.963,0.052)"

        # =====================================================================
        # FALLBACK: 27B VISION VLM ACTION PLANNER (with anti-ctrl_skip & anti-dead-coord gates!)
        # =====================================================================
        if action_taken is None:
            goal_desc = {
                "login_and_prologue": "快速推进序章剧情(0-1至0-8)及新手引导（支持click点击高亮对话框/高亮UI按钮、drag拖拽编队），直到进入底部有首页/学员/招募的主界面大厅",
                "claim_gifts": "在主界面点击右侧礼物图标(0.958,0.235)，点击批量领取拿完所有开服钻石和招募券，然后点击底部招募(0.864,0.945)",
                "gacha_standard": "选择【普通招募】（避开进度锁定的当期精选池和社团池），点击10次招募/1次招募并跳过动画，点再招募一次花光免费钻和券，然后前往学员页",
                "verify_ssr_roster": "若当前在招募或其他子页，必须先点右上角🏠首页(0.848,0.052)回到主界面大厅，再点底部【学员】(0.690,0.949)打开子菜单，点击【好感度】(0.660,0.290)或【角色强化】(0.365,0.500)进入【学员列表】（严禁在招募页直接开学员菜单，严禁点击角色一览！）",
                "reset_after_round": "点击右上角菜单(0.963,0.052)，选择『返回标题界面』(0.284,0.555)（严禁点登出），确认返回标题后点右上角菜单(0.955,0.068) -> 『账号管理』 -> 『删除数据』",
            }[stage]
            sortie_enabled = is_sortie_button_enabled(img)
            forbid_ctrl = (not story_hud["is_story"]) and (
                stagnant_streak >= 1 or is_in_battle_hud or is_battle_prep_screen or has_tutorial_overlay
            )
            extra_hint = ""
            if is_battle_prep_screen:
                extra_hint = (
                    "当前是【关卡准备】编队界面。我方6格坐标：前卫(FRONT)左(0.118,0.642) 中(0.278,0.642) 右(0.438,0.642)，"
                    "后卫(BACK)左(0.118,0.788) 中(0.278,0.788) 右(0.438,0.788)；右侧『属性🔄』按钮在(0.950,0.710)，『一键编队』在(0.925,0.840)。"
                    + ("注意右下角『出击』当前处于变暗锁定状态，严禁点击『出击』！" if not sortie_enabled else "")
                )
            try:
                plan = ask_vlm_next_ui_action(
                    drv,
                    img,
                    goal_desc,
                    recent_actions,
                    forbid_ctrl_skip=forbid_ctrl,
                    failed_coords=failed_coords_on_screen,
                    extra_hint=extra_hint,
                )
                act = plan.get("action", "wait")
                vx = float(plan.get("nx", 0.5))
                vy = float(plan.get("ny", 0.5))
                blocked_locked_sortie = (
                    act == "click" and is_battle_prep_screen and (not sortie_enabled) and vx >= 0.80 and vy >= 0.88
                )
                blocked_repeat_click = act == "click" and stagnant_streak >= 1 and is_near_failed((vx, vy))
                blocked_story_collapse = (
                    story_hud["is_story"] and story_hud["menu_expanded"] and act == "click" and vx >= 0.93 and vy <= 0.10
                )

                if blocked_story_collapse:
                    action_taken, last_clicked_coord = fast_forward_story_step(
                        drv, story_hud, stagnant_streak, is_near_failed, idle_guard_ms
                    )
                elif (forbid_ctrl and act in ("ctrl_skip", "wait")) or blocked_locked_sortie or blocked_repeat_click:
                    if spot["pink_target"] is not None and not is_near_failed(spot["pink_target"]):
                        nx_f, ny_f = spot["pink_target"]
                        click_ui(drv, nx_f, ny_f, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (nx_f, ny_f)
                        action_taken = f"host_override_pink_pointer({nx_f},{ny_f})"
                    elif is_battle_prep_screen and spot["formation_drag"] is not None:
                        x1, y1, x2, y2 = spot["formation_drag"]
                        receipt = unity_drag_fg(
                            drv, x1, y1, x2, y2,
                            pre_click=True, pre_hold_ms=480, duration_ms=680, post_hold_ms=220,
                            idle_guard_ms=idle_guard_ms, restore_cursor=False,
                        )
                        action_taken = (
                            f"host_override_formation_drag({x1},{y1}->{x2},{y2})"
                            f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]"
                        )
                    elif spot["has_top_bubble"] and not is_near_failed((0.50, 0.20)):
                        click_ui(drv, 0.50, 0.20, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (0.50, 0.20)
                        action_taken = "host_override_top_bubble(0.50,0.20)"
                    elif spot["has_bot_bubble"] and not is_near_failed((0.50, 0.77)):
                        click_ui(drv, 0.50, 0.77, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (0.50, 0.77)
                        action_taken = "host_override_bot_bubble(0.50,0.77)"
                    elif not is_near_failed(spot["cutout_point"]):
                        nx_f, ny_f = spot["cutout_point"]
                        click_ui(drv, nx_f, ny_f, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (nx_f, ny_f)
                        action_taken = f"host_override_cutout({nx_f},{ny_f}):replaced_{act}"
                    elif spot.get("alt_cutout_point") and not is_near_failed(spot["alt_cutout_point"]):
                        nx_f, ny_f = spot["alt_cutout_point"]
                        click_ui(drv, nx_f, ny_f, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (nx_f, ny_f)
                        action_taken = f"host_override_alt_cutout({nx_f},{ny_f}):replaced_{act}"
                    elif act == "click" and not blocked_locked_sortie and not is_near_failed((vx, vy)):
                        click_ui(drv, vx, vy, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (vx, vy)
                        action_taken = f"host_allow_vlm_click({vx},{vy})"
                    else:
                        nx_f, ny_f = (0.50, 0.45) if not is_near_failed((0.50, 0.45)) else (0.964, 0.048)
                        click_ui(drv, nx_f, ny_f, idle_guard_ms=idle_guard_ms)
                        last_clicked_coord = (nx_f, ny_f)
                        action_taken = f"host_override_safe_escape({nx_f},{ny_f}):replaced_{act}"
                elif act == "click":
                    click_ui(drv, vx, vy, idle_guard_ms=idle_guard_ms)
                    last_clicked_coord = (vx, vy)
                    action_taken = f"vlm_click({vx},{vy}):{plan.get('reason','')}"
                elif act == "drag":
                    receipt = unity_drag_fg(
                        drv,
                        vx, vy,
                        float(plan["nx2"]), float(plan["ny2"]),
                        pre_click=True, pre_hold_ms=480, duration_ms=680, post_hold_ms=220,
                        idle_guard_ms=idle_guard_ms, restore_cursor=False,
                    )
                    action_taken = (
                        f"vlm_drag({vx},{vy}->{plan.get('nx2')},{plan.get('ny2')})"
                        f"[fg={receipt['fg_ok']},start={receipt['parked_start']},end={receipt['parked_end']}]:{plan.get('reason','')}"
                    )
                elif act == "ctrl_skip":
                    force_game_foreground(drv, settle_s=0.05, quiet=True)
                    drv.ctrl_skip_fg(duration_ms=1400, idle_guard_ms=idle_guard_ms)
                    action_taken = f"vlm_ctrl_skip:{plan.get('reason','')}"
                elif act == "type" and plan.get("text"):
                    drv.clear_and_type_fg(vx, vy, str(plan["text"]), idle_guard_ms=idle_guard_ms)
                    action_taken = f"vlm_type({plan.get('text')}):{plan.get('reason','')}"
                else:
                    action_taken = f"vlm_wait:{plan.get('reason','')}"
            except Exception as e:
                log_info(f"[VLM Fallback Error] {e}")
                action_taken = "wait_on_vlm_error"

        recent_actions.append(action_taken)
        ledger.append("step_executed", {
            "round": round_idx,
            "step": step,
            "stage": stage,
            "sha256": sha,
            "action": action_taken,
        })
        fast_sleep = 0.05 if (action_taken and ("ctrl_skip" in action_taken or "story_" in action_taken)) else 0.32
        time.sleep(fast_sleep)

    verdict = tracker.evaluate_graduation(required_distinct=required_target_count)
    if verdict["should_stop"]:
        return drv, {"verdict": verdict, "pulls_done": pulls_done, "round_dir": str(round_dir)}
    return drv, {
        "verdict": {
            "decision": "round_step_budget_exceeded",
            "should_stop": True,
            "reason": f"单轮步数达到上限 ({max_steps_per_round})，为安全起见暂停并保留现场供检查",
        },
        "pulls_done": pulls_done,
        "round_dir": str(round_dir),
    }

__all__ = [k for k in list(globals()) if not k.startswith("__")]
