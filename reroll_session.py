"""
Muv-Luv Girls Garden X (Muv-Luv 少女庭园) Automated Reroll Runner
Architecture:
  Observe (WGC stream / PrintWindow) -> Fast Deterministic Visual FSM / VLM Fallback ->
  Execute (Click / Drag / Ctrl-Skip / Clear+Type) -> Post-Action Frame Verification ->
  Hash-Linked Episode Ledger + Fail-Closed Dual-Evidence SSR Gate.
"""

import argparse
import ctypes
from datetime import datetime
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import winreg
from PIL import Image, ImageStat

import muvluv_driver as m
from target_matcher import TARGET_SPECS, RoundGachaTracker, build_target_specs, match_targets_in_text

ROOT_DIR = pathlib.Path(__file__).resolve().parent
RUNS_DIR = ROOT_DIR / "runs"
BACKUPS_DIR = ROOT_DIR / "backups"
LOCALLOW_DIR = pathlib.Path(os.environ["USERPROFILE"]) / "AppData" / "LocalLow" / "KMS" / "マブラヴ・ガールズガーデン"
REG_KEY_PATH = r"Software\KMS\マブラヴ・ガールズガーデン"

CAPTCHA_KEYWORDS = (
    "图像验证",
    "请先通过验证",
    "向右滑动",
    "拖动滑块",
    "滑动验证",
    "完成验证",
    "captcha.loading",
    "人机验证",
    "验证码",
    "安全验证",
    "Verify you are human",
    "Cloudflare",
    "Turnstile",
    "reCAPTCHA",
    "hCaptcha",
)

LOGIN_TEXT_VARIANTS = str.maketrans(
    "驗證圖請過動塊敗試誤時訪遊錄帳號設園學頁輸",
    "验证图请过动块败试误时访游录帐号设园学页输",
)
GUEST_TITLE = r"^(?:(?:访客|游客)(?:登入|登录)|guest(?:login|signin))$"
ACTIVE_CHALLENGE = (
    r"向右滑动|拖动滑块|captcha\.loading|验证(?:失败|未通过|已?过期)|未通过验证"
    r"|verification(?:failed|expired)"
)
VERIFIED_STATUS = (
    r"^[✓✔√✅]?(?:(?:人机|安全|图像)?验证(?:成功|已?通过|已?完成)|(?:已通过|已完成|通过)验证|已验证"
    r"|verified|verification(?:successful|succeeded|passed|completed?))"
    r"(?:[，,]?(?:耗时|用时)?\d+(?:\.\d+)?(?:秒|s))?[。.!！]*$"
)

AUTH_REG_SUBSTRINGS = (
    "PREF_USER_TOKEN",
    "AuthorizedUser",
    "ErolabsGuest",
    "MLGG_Tutorial_Cleared",
    "unity.player_session",
)


def log_info(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


class EpisodeLedger:
    def __init__(self, path: pathlib.Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, kind: str, payload: dict) -> None:
        rec = {
            "at": datetime.now().isoformat(),
            "kind": kind,
            "payload": payload,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def check_local_ai_services() -> None:
    vlm_hdrs = {"Authorization": f"Bearer {m.VLM_API_KEY}"} if m.VLM_API_KEY else {}
    for name, url, hdrs in [("OCR", m.OCR_HEALTH_URL, {}), ("VLM", m.VLM_MODELS_URL, vlm_hdrs)]:
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=5) as r:
                if r.status != 200:
                    raise RuntimeError(f"HTTP {r.status}")
            log_info(f"[Preflight] {name} 在线就绪 ({url})")
        except Exception as e:
            raise RuntimeError(f"[Preflight] 本地服务未就绪 {name} ({url}): {e}") from e


def backup_account_state(tag: str) -> pathlib.Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUPS_DIR / f"{tag}-{ts}"
    dest.mkdir(parents=True, exist_ok=True)
    reg_file = dest / "kms_muvluv.reg"
    subprocess.run(
        ["reg.exe", "export", f"HKCU\\{REG_KEY_PATH}", str(reg_file), "/y"],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    for fname in ("EROLABS_SDK_DOMAIN_V2", "analytics.db"):
        src = LOCALLOW_DIR / fname
        if src.exists():
            shutil.copy2(src, dest / fname)
    cookies_src = LOCALLOW_DIR / "com.Tivadar.Best.HTTP.v3" / "Cookies"
    if cookies_src.exists():
        shutil.copytree(cookies_src, dest / "Cookies", dirs_exist_ok=True)
    log_info(f"[Backup] 已保存账号注册表与会话快照 -> {dest}")
    return dest


def is_tutorial_marked_cleared_in_registry() -> bool:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY_PATH, 0, winreg.KEY_READ)
        i = 0
        cleared = False
        while True:
            try:
                name, val, _ = winreg.EnumValue(key, i)
                if "MLGG_Tutorial_Cleared" in name and val not in (0, b"\x00", b"\x00\x00\x00\x00", "0", False, None):
                    cleared = True
                    break
                i += 1
            except OSError:
                break
        winreg.CloseKey(key)
        return cleared
    except FileNotFoundError:
        return False


def has_unpulled_active_round_in_runs() -> bool:
    """Checks the latest non-empty run ledger to avoid wiping an active in-progress unpulled round."""
    if not RUNS_DIR.exists():
        return False
    run_dirs = sorted(
        (p for p in RUNS_DIR.glob("run-*") if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for rdir in run_dirs:
        ledger_p = rdir / "episode-ledger.jsonl"
        if not ledger_p.exists() or ledger_p.stat().st_size == 0:
            continue
        fv_p = rdir / "FINAL_VERDICT.json"
        if fv_p.exists():
            try:
                fv = json.loads(fv_p.read_text(encoding="utf-8"))
                if fv.get("verdict", {}).get("decision") in ("graduate_confirmed", "graduated_stop"):
                    return False
            except Exception:
                pass
        has_step = False
        has_evaluated = False
        try:
            for raw in ledger_p.read_text(encoding="utf-8").splitlines():
                if not raw.strip():
                    continue
                row = json.loads(raw)
                kind = row.get("kind")
                if kind == "step_executed":
                    has_step = True
                elif kind == "round_evaluated":
                    has_evaluated = True
        except Exception:
            continue
        return has_step and not has_evaluated
    return False


def clear_local_guest_credentials_offline() -> None:
    """
    Closes the game process immediately, wipes all guest/login tokens & WebView/HTTP cookies,
    and preserves DirectCache & com.unity.addressables (0-byte re-download).
    """
    pid = m.MuvLuvWindowDriver.find_pid()
    if pid is not None:
        log_info(f"[Reset] 正在关闭当前游戏进程 (PID={pid}) 以彻底清除旧登录状态...")
        subprocess.run(
            ["taskkill", "/F", "/PID", str(pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        for _ in range(25):
            if m.MuvLuvWindowDriver.find_pid() is None:
                break
            time.sleep(0.2)

    removed_keys = []
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY_PATH, 0, winreg.KEY_ALL_ACCESS)
        to_delete = []
        i = 0
        while True:
            try:
                name, _, _ = winreg.EnumValue(key, i)
                if any(k in name for k in AUTH_REG_SUBSTRINGS):
                    to_delete.append(name)
                i += 1
            except OSError:
                break
        for name in to_delete:
            try:
                winreg.DeleteValue(key, name)
                removed_keys.append(name)
            except OSError:
                pass
        winreg.CloseKey(key)
    except FileNotFoundError:
        pass

    for rel in (
        "EROLABS_SDK_DOMAIN_V2",
        r"com.Tivadar.Best.HTTP.v3\Cookies",
    ):
        p = LOCALLOW_DIR / rel
        if p.is_file():
            p.unlink(missing_ok=True)
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)

    for wv_candidate in (
        LOCALLOW_DIR / "EBWebView",
        LOCALLOW_DIR / "WebView2",
        pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "KMS" / "マブラヴ・ガールズガーデン" / "EBWebView",
        pathlib.Path(m.GAME_DIR) / "muv_luv_girlsgardenx_cl.exe.WebView2",
    ):
        if wv_candidate.exists():
            shutil.rmtree(wv_candidate, ignore_errors=True)

    m.apply_silent_fast_registry()
    log_info(f"[Reset] 已清除旧登录凭证 (清理注册表项 {len(removed_keys)} 个)，保留全部热更资源缓存。")


def extract_json_object(raw: str) -> dict:
    """Extracts the first valid JSON dict via raw_decode so trailing text/braces never raise Extra data."""
    raw = raw.strip()
    decoder = json.JSONDecoder()
    candidates: list[dict] = []
    idx = 0
    while True:
        brace = raw.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end_rel = decoder.raw_decode(raw[brace:])
            if isinstance(obj, dict):
                if "action" in obj or "is_gacha_result" in obj:
                    return obj
                candidates.append(obj)
            idx = brace + max(1, end_rel)
        except json.JSONDecodeError:
            idx = brace + 1
    if candidates:
        return candidates[0]
    raise ValueError(f"No JSON object found in VLM output: {raw[:200]}")


def is_blank_or_solid_transition_frame(img: Image.Image) -> bool:
    """Detects pure white/black fade transitions in <1ms so we never waste 5s calling VLM on them."""
    stat = ImageStat.Stat(img)
    return max(stat.stddev) < 9.5


def find_line(
    lines: list[dict],
    *patterns: str,
    min_ny: float = 0.0,
    max_ny: float = 1.0,
    min_nx: float = 0.0,
    max_nx: float = 1.0,
) -> dict | None:
    for ln in lines:
        if not (min_ny <= ln["ny"] <= max_ny and min_nx <= ln["nx"] <= max_nx):
            continue
        txt = ln["text"].replace(" ", "")
        for pat in patterns:
            if re.search(pat, txt, flags=re.IGNORECASE):
                return ln
    return None


def guest_submit_fill(img: Image.Image, button: dict) -> str:
    """Read just the fill on either side of the ordinary 登入 button's OCR label."""
    if not button.get("bbox"):
        return "unknown"
    left, top, right, bottom = button["bbox"]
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
    # The recorded disabled button is #bdbdbd. The enabled EROLABS button is rose pink.
    # Allow for capture/compression differences and require both interior samples to agree.
    if all(r > 150 and r - g > 65 and b - g > 30 and r - b > 25 for r, g, b in fills):
        return "enabled"
    if all(all(abs(c - 189) <= 16 for c in color) for color in fills):
        return "disabled"
    return "unknown"


def guest_login_view(img: Image.Image, lines: list[dict]) -> tuple[str, dict | None]:
    """Read the status and the separate submit button on the guest form."""
    labels = [
        {**ln, "text": "".join(ln["text"].split()).translate(LOGIN_TEXT_VARIANTS).lower()}
        for ln in lines
    ]
    title = find_line(labels, GUEST_TITLE, max_ny=0.45)
    submit = find_line(labels, r"^(?:登入|登录|login|signin)$", min_ny=0.55, min_nx=0.3, max_nx=0.7)
    if find_line(labels, ACTIVE_CHALLENGE):
        return "challenge", None
    if title and find_line(labels, r"请重试|重新验证|验证错误|再试一次"):
        return "challenge", None
    if title and submit and find_line(labels, r"^(?:返回|back)$", min_ny=submit["ny"]):
        fill = guest_submit_fill(img, submit)
        # 请先通过验证 remains on the form even after the user has completed verification.
        if fill == "enabled" or (fill == "unknown" and find_line(labels, VERIFIED_STATUS)):
            return "ready", submit
    if title or submit or any(kw.lower().replace(" ", "") in ln["text"] for ln in labels for kw in CAPTCHA_KEYWORDS):
        return "waiting", None
    # The chooser displays 访客登入 beside 帐号登入 as an option, below its logo.
    if find_line(labels, GUEST_TITLE, min_ny=0.45) and find_line(labels, r"^(?:帐|账)号(?:登入|登录)$"):
        return "chooser", None
    # A loading frame or a missing OCR label does not establish that login finished.
    title_screen = find_line(labels, r"^touchtostart$|^世界\d+[-－]\d+$") and find_line(labels, r"少女庭园|muv-luv")
    lobby = find_line(labels, "^招募$", min_ny=0.82) and find_line(labels, "^首页$|^学员$", min_ny=0.82)
    if title_screen or lobby or find_line(labels, r"生日设[置定]|请输入生日"):
        return "game", None
    return "other", None


def try_auto_captcha(drv: m.MuvLuvWindowDriver, ledger: EpisodeLedger,
                     frame_path: pathlib.Path) -> dict:
    """Run the slider solver once. The manual bell stays as the fallback."""
    try:
        import captcha_slider as cap
    except Exception as exc:            # pragma: no cover - module import problems
        ledger.append("captcha_auto_unavailable", {"error": str(exc)})
        log_info(f"滑块自动求解模块不可用：{exc}")
        return {"solved": False, "error": str(exc)}
    try:
        result = cap.solve_slider_captcha(
            drv, max_attempts=5, frame_dir=frame_path.parent / "captcha-frames", ledger=ledger,
        )
    except Exception as exc:            # pragma: no cover - runtime failure
        ledger.append("captcha_auto_error", {"error": str(exc)})
        log_info(f"自动过滑块出错，转人工兜底：{exc}")
        return {"solved": False, "error": str(exc)}
    ledger.append("captcha_auto_result", {
        "solved": bool(result.get("solved")), "state": result.get("state"),
        "attempts": [{k: a.get(k) for k in ("attempt", "dx", "dx_mouse")} for a in result.get("attempts", [])],
    })
    log_info("自动过滑块：通过，继续点【登入】。" if result.get("solved")
             else "自动过滑块未通过，转入人工兜底。")
    return result


def check_captcha_gate(
    drv: m.MuvLuvWindowDriver, img: Image.Image, lines: list[dict], ledger: EpisodeLedger, frame_path: pathlib.Path,
) -> bool:
    """Pass the login captcha: try the automated slider first, then wait for a human drag."""
    view, button = guest_login_view(img, lines)
    if view in ("other", "game", "chooser"):
        return False
    auto_calls = 0
    if view != "ready":
        joined = " | ".join(ln["text"] for ln in lines)
        keyword = next((kw for kw in CAPTCHA_KEYWORDS if kw.lower() in joined.lower()), None)
        ledger.append("captcha_blocked", {"keyword": keyword, "joined_ocr": joined, "frame": str(frame_path)})

    submitted = False
    attempt = 0
    heartbeat = 0
    while True:
        if view in ("game", "chooser"):
            evidence = frame_path.with_stem(f"{frame_path.stem}-{view}")
            img.save(evidence)
            ledger.append("guest_login_resumed", {"screen": view, "frame": str(evidence)})
            log_info("已识别游戏画面，继续运行。" if view == "game" else "已返回登录方式选择页，重新识别窗口。")
            return True
        if view == "challenge":
            if submitted:
                log_info("登录页再次要求验证，请手动完成本次滑块。")
            submitted = False
        if view in ("challenge", "waiting") and auto_calls < 4 and not m.left_button_is_down():
            # "challenge" = hint text visible; "waiting" = SDK collapsed the card after a rejection
            # (no slider at all), which the solver repairs itself with 返回 -> 访客登入.
            auto_calls += 1
            log_info(f"验证码尚未通过（view={view}），自动求解第 {auto_calls}/4 次…")
            try_auto_captcha(drv, ledger, frame_path)
            img, _ = drv.capture_client()
            lines = [] if is_blank_or_solid_transition_frame(img) else drv.ocr(img)
            view, button = guest_login_view(img, lines)
            if view != "ready" and auto_calls >= 4:
                print("\a", end="", flush=True)
                log_info("自动过滑块未成功：请在游戏窗口手动拖动滑块。验证通过后会自动点【登入】并继续，无需按回车。")
            elif view == "ready":
                submitted = False
                log_info("验证码已通过，准备点【登入】。")
        if view == "ready" and button and not submitted and not m.left_button_is_down():
            attempt += 1
            evidence = frame_path.with_stem(f"{frame_path.stem}-login-submit-{attempt}")
            img.save(evidence)
            submitted = True
            try:
                # this client drops posted clicks unless the real pointer is parked on the target,
                # so 登入 must go through click_fg (park -> post -> restore).
                receipt = drv.click_fg(button["nx"], button["ny"], hold_ms=55)
            except OSError as exc:
                ledger.append("guest_login_submit_error", {"error": str(exc), "frame": str(evidence)})
                log_info(f"窗口未确认接收点击，可手动点【登入】，随后会自动继续。{exc}")
            else:
                ledger.append("guest_login_submitted", {"button": button["text"], "receipt": receipt, "frame": str(evidence)})
                log_info("已点击【登入】，正在等待游戏画面。")

        time.sleep(0.5)
        img, _ = drv.capture_client()
        lines = [] if is_blank_or_solid_transition_frame(img) else drv.ocr(img)
        view, button = guest_login_view(img, lines)
        heartbeat += 1
        if heartbeat % 20 == 0 and view != "ready":
            log_info(f"等待验证码处理…（view={view}, 已自动尝试 {auto_calls}/4）")


def handle_birthday_dialog_deterministic(
    drv: m.MuvLuvWindowDriver,
    img: Image.Image,
    lines: list[dict],
    month: int = 6,
    day: int = 7,
    idle_guard_ms: int = 1800,
) -> str:
    """
    100% deterministic, ~1.2s handler for the '生日设置' modal (zero VLM calls!).
    Calibrated against exact 1280x720 screenshots (step-016 / 025 / 026 / 027):
      - Month TMP_InputField center: (0.431, 0.441)
      - Day TMP_InputField center:   (0.536, 0.441)
      - Neutral blur point:          (0.350, 0.350)
      - Pink '确定' button center:    (0.500, 0.760)
    Uses Ctrl+A + Backspace/Delete x4 before typing so wrong values like '31' are always erased!
    """
    # Check if this is a secondary confirmation popup ("确定将生日设为...吗？") without the two input boxes
    if not find_line(lines, "请输入生日") and find_line(lines, "确定", "OK", min_ny=0.50):
        ln_ok = find_line(lines, "确定", "OK", min_ny=0.50)
        assert ln_ok is not None
        click_ui(drv, ln_ok["nx"], ln_ok["ny"], idle_guard_ms=idle_guard_ms)
        return f"birthday_confirm_popup({ln_ok['nx']},{ln_ok['ny']})"

    # If red/pink format-error banner ("输入的生日格式不正确") is covering the input boxes right now,
    # tap neutral point inside modal and wait briefly for the toast banner to fade!
    if find_line(lines, "格式不正确"):
        click_ui(drv, 0.350, 0.350, idle_guard_ms=idle_guard_ms, settle_s=0.85)

    # Clear & type Month (e.g. "6")
    drv.clear_and_type_fg(0.431, 0.441, str(month), idle_guard_ms=idle_guard_ms, press_enter=True)
    time.sleep(0.18)

    # Clear & type Day (e.g. "7") — erases any prior "31" completely!
    drv.clear_and_type_fg(0.536, 0.441, str(day), idle_guard_ms=idle_guard_ms, press_enter=True)
    time.sleep(0.18)

    # Click neutral area inside modal to blur TMP_InputField & commit OnEndEdit validation
    click_ui(drv, 0.350, 0.350, idle_guard_ms=idle_guard_ms, settle_s=0.30)

    # Verify via fresh capture + crop OCR + bright-pink button check before clicking 确定!
    v_img, _ = capture_live_client(drv)
    w, h = v_img.size
    # Sample left side of '确定' button (away from center text): enabled is bright pink RGB(~245, 75, 138), disabled is dark RGB(~115, 45, 70)
    btn_r, btn_g, _ = v_img.getpixel((int(0.455 * w), int(0.760 * h)))
    row_crop = v_img.crop((int(0.36 * w), int(0.38 * h), int(0.64 * w), int(0.50 * h)))
    row_ocr = sorted(drv.ocr(row_crop), key=lambda item: item["cx"])
    row_text = " ".join(x["text"] for x in row_ocr)
    nums = [n for x in row_ocr for n in re.findall(r"\d+", x["text"])]
    log_info(f"[Birthday Check] 左->右OCR={row_text!r} 提取数字={nums} 确定按钮R={btn_r}")

    if nums == [str(month), str(day)] and btn_r >= 185 and "不正确" not in row_text:
        click_ui(drv, 0.500, 0.760, idle_guard_ms=idle_guard_ms)
        return f"birthday_verified_and_submitted({month}/{day})"

    return f"birthday_typed_pending_verify(nums={nums},btn_r={btn_r})"


def is_claim_all_enabled(img: Image.Image) -> bool:
    """Checks whether Present Box '批量领取' at (0.897, 0.804) is enabled bright pink vs disabled dark."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    samples = [
        rgb.getpixel((int(0.835 * w), int(0.804 * h))),
        rgb.getpixel((int(0.945 * w), int(0.804 * h))),
    ]
    best_r = max(px[0] for px in samples)
    best_diff = max(px[0] - px[1] for px in samples)
    return best_r >= 185 and best_diff >= 65


def is_spend_confirm_enabled(img: Image.Image) -> bool:
    """Checks whether the Gacha spend confirmation modal's pink '招募' button at (0.592, 0.901) is clickable."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    samples = [
        rgb.getpixel((int(0.545 * w), int(0.901 * h))),
        rgb.getpixel((int(0.635 * w), int(0.901 * h))),
    ]
    best_r = max(px[0] for px in samples)
    best_diff = max(px[0] - px[1] for px in samples)
    return best_r >= 195 and best_diff >= 95


def force_game_foreground(drv: m.MuvLuvWindowDriver, settle_s: float = 0.10, quiet: bool = False) -> bool:
    """
    Breaks Windows 11 foreground lock (e.g. when launched from Windows Terminal) so Unity's
    Application.isFocused becomes True — required for InputSystem InputActions (PartySlots clickAction/pointAction).
    """
    if m.user32.GetForegroundWindow() == drv.hwnd:
        return True
    for _ in range(5):
        fg = m.user32.GetForegroundWindow()
        if fg == drv.hwnd:
            time.sleep(settle_s)
            return True
        cur_tid = m.kernel32.GetCurrentThreadId()
        fg_tid = m.user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(m.user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            # Tapping VK_MENU (KEYDOWN + KEYUP) satisfies Windows 11's xxxSetForegroundWindow2 unlock check
            m.user32.keybd_event(0x12, 0, 0, 0)
            m.user32.keybd_event(0x12, 0, 0x0002, 0)
            if m.user32.IsIconic(drv.hwnd):
                m.user32.ShowWindow(drv.hwnd, m.SW_RESTORE)
            m.user32.BringWindowToTop(drv.hwnd)
            m.user32.SetForegroundWindow(drv.hwnd)
            try:
                m.user32.SwitchToThisWindow(drv.hwnd, True)
            except Exception:
                pass
            m.user32.SetFocus(drv.hwnd)
        finally:
            if attached:
                m.user32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(settle_s)
    ok = m.user32.GetForegroundWindow() == drv.hwnd
    if not ok and not quiet:
        log_info(f"[WARN] 无法抢回游戏前台焦点 (fg={m.user32.GetForegroundWindow()}, game={drv.hwnd})，请手动点一下游戏窗口！")
    return ok


def capture_live_client(
    drv: m.MuvLuvWindowDriver,
    out_path: str | pathlib.Path | None = None,
) -> tuple[Image.Image, str]:
    """
    Drains the 2-buffer WGC Direct3D11CaptureFramePool (which freezes once 2 pre-action frames fill
    its slots) and waits ~2 VSync intervals (36ms) so the second read captures the live window state.
    """
    drv.capture_client(None)
    time.sleep(0.036)
    return drv.capture_client(out_path)


def click_ui(
    drv: m.MuvLuvWindowDriver,
    nx: float,
    ny: float,
    *,
    hold_ms: int = 45,
    idle_guard_ms: int = 1800,
    settle_s: float = 0.0,
) -> dict:
    """Delivers a foreground hardware click WITHOUT snapping the cursor back onto random UI widgets."""
    res = drv.click_fg(nx, ny, hold_ms=hold_ms, idle_guard_ms=idle_guard_ms, restore_cursor=False)
    if settle_s > 0:
        time.sleep(settle_s)
    return res

__all__ = [k for k in list(globals()) if not k.startswith("__")]
