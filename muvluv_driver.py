import base64
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
import pathlib
import subprocess
import time
import urllib.error
import urllib.request
from PIL import Image

try:                      # optional evidence recorder; never essential to the driver
    import input_trace as _trace
except Exception:         # pragma: no cover
    _trace = None

# Ensure Per-Monitor DPI Awareness v2 (-4) before any Win32 geometry call
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.windll.kernel32

try:
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    user32.SetProcessDPIAware()

REPO_ROOT = pathlib.Path(__file__).resolve().parent
DEFAULT_GAME_EXE = r"D:\软件\游戏相关\1124_0_1_MuvLuvGirlsGardenX\muv_luv_girlsgardenx_cl.exe"
DEFAULT_WGC_HELPER = str(REPO_ROOT / "native" / "wgc-capture" / "WgcCapture.exe")

GAME_EXE = DEFAULT_GAME_EXE
GAME_DIR = str(pathlib.Path(GAME_EXE).parent)
WGC_HELPER = DEFAULT_WGC_HELPER
OCR_URL = ""
OCR_HEALTH_URL = ""
VLM_URL = ""
VLM_MODELS_URL = ""
VLM_MODEL = "local"
VLM_API_KEY = ""


def configure_runtime_paths(
    game_exe: str | None = None,
    wgc_helper: str | None = None,
) -> dict[str, str]:
    """Configures game executable, working directory, and WGC helper path at runtime."""
    global GAME_EXE, GAME_DIR, WGC_HELPER
    raw_exe = (
        game_exe.strip()
        if (game_exe is not None and game_exe.strip())
        else (os.environ.get("MUVLUV_GAME_EXE", "") or DEFAULT_GAME_EXE).strip()
    )
    exe_path = pathlib.Path(raw_exe)
    GAME_EXE = str(exe_path)
    GAME_DIR = str(exe_path.parent)

    raw_wgc = (
        wgc_helper.strip()
        if (wgc_helper is not None and wgc_helper.strip())
        else (os.environ.get("MUVLUV_WGC_HELPER", "") or DEFAULT_WGC_HELPER).strip()
    )
    WGC_HELPER = raw_wgc
    return {
        "game_exe": GAME_EXE,
        "game_dir": GAME_DIR,
        "wgc_helper": WGC_HELPER,
    }


def normalize_ocr_urls(raw_url: str) -> tuple[str, str]:
    """Normalizes base or /ocr URL to (ocr_endpoint, health_endpoint)."""
    cleaned = (raw_url or "http://127.0.0.1:18082").strip().rstrip("/")
    if not cleaned:
        cleaned = "http://127.0.0.1:18082"
    if cleaned.lower().endswith("/ocr"):
        root = cleaned[:-4].rstrip("/")
    elif cleaned.lower().endswith("/health"):
        root = cleaned[:-7].rstrip("/")
    else:
        root = cleaned
    return f"{root}/ocr", f"{root}/health"


def normalize_vlm_urls(raw_url: str) -> tuple[str, str]:
    """Normalizes OpenAI-compatible base, /v1, or /chat/completions URL to (chat_url, models_url)."""
    cleaned = (raw_url or "http://127.0.0.1:18080/v1").strip().rstrip("/")
    if not cleaned:
        cleaned = "http://127.0.0.1:18080/v1"
    low = cleaned.lower()
    if low.endswith("/chat/completions"):
        v1_root = cleaned[:-17].rstrip("/")
    elif low.endswith("/models"):
        v1_root = cleaned[:-7].rstrip("/")
    elif low.endswith("/v1") or "/v1/" in low:
        v1_root = cleaned
    else:
        v1_root = f"{cleaned}/v1"
    return f"{v1_root}/chat/completions", f"{v1_root}/models"


def configure_endpoints(
    ocr_url: str | None = None,
    vlm_url: str | None = None,
    vlm_model: str | None = None,
    vlm_api_key: str | None = None,
) -> dict[str, str]:
    """Updates runtime OCR/VLM endpoints and credentials used by MuvLuvWindowDriver."""
    global OCR_URL, OCR_HEALTH_URL, VLM_URL, VLM_MODELS_URL, VLM_MODEL, VLM_API_KEY
    env_ocr = os.environ.get("MUVLUV_OCR_BASE_URL") or os.environ.get("AIRI_OCR_BASE_URL") or "http://127.0.0.1:18082"
    env_vlm = os.environ.get("MUVLUV_VLM_BASE_URL") or os.environ.get("AIRI_VLM_BASE_URL") or "http://127.0.0.1:18080/v1"
    raw_ocr = ocr_url if (ocr_url is not None and ocr_url.strip()) else env_ocr
    raw_vlm = vlm_url if (vlm_url is not None and vlm_url.strip()) else env_vlm
    OCR_URL, OCR_HEALTH_URL = normalize_ocr_urls(raw_ocr)
    VLM_URL, VLM_MODELS_URL = normalize_vlm_urls(raw_vlm)
    if vlm_model is not None:
        VLM_MODEL = vlm_model.strip() or "auto"
    else:
        env_model = os.environ.get("MUVLUV_VLM_MODEL") or os.environ.get("AIRI_VLM_MODEL") or "local"
        VLM_MODEL = env_model.strip()
    if vlm_api_key is not None:
        VLM_API_KEY = vlm_api_key.strip()
    else:
        env_key = os.environ.get("MUVLUV_VLM_API_KEY") or os.environ.get("AIRI_VLM_API_KEY") or ""
        VLM_API_KEY = env_key.strip()
    return {
        "ocr_url": OCR_URL,
        "ocr_health_url": OCR_HEALTH_URL,
        "vlm_url": VLM_URL,
        "vlm_models_url": VLM_MODELS_URL,
        "vlm_model": VLM_MODEL,
    }


configure_runtime_paths()
configure_endpoints()

DWMWA_EXTENDED_FRAME_BOUNDS = 9
SW_SHOWNOACTIVATE = 4
SW_MINIMIZE = 6
SW_RESTORE = 9

WM_ACTIVATE = 0x0006
WA_ACTIVE = 1
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MK_LBUTTON = 0x0001
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def get_user_idle_ms() -> int:
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if user32.GetLastInputInfo(ctypes.byref(lii)):
        tick = kernel32.GetTickCount()
        return int((tick - lii.dwTime) & 0xFFFFFFFF)
    return 999999


def left_button_is_down() -> bool:
    """Check whether the user is still holding the mouse during the manual handoff."""
    return bool(user32.GetAsyncKeyState(0x01) & 0x8000)


def wait_for_user_idle(min_idle_ms: int = 1800, max_wait_s: float = 2.5) -> None:
    """
    Yields briefly ONLY while the user's physical mouse is actively moving right now.
    Avoids GetLastInputInfo() self-triggering on synthetic mouse_event calls.
    """
    if min_idle_ms <= 0:
        return
    deadline = time.monotonic() + max_wait_s
    p1 = POINT()
    p2 = POINT()
    while time.monotonic() < deadline:
        if not user32.GetCursorPos(ctypes.byref(p1)):
            return
        time.sleep(0.08)
        if not user32.GetCursorPos(ctypes.byref(p2)):
            return
        if abs(p2.x - p1.x) <= 3 and abs(p2.y - p1.y) <= 3:
            return
        time.sleep(0.25)


def apply_silent_fast_registry() -> None:
    """Ensures Inu_LocalSetting has AllMute=true, fast text, skill cut, and 1280x720 windowed."""
    import winreg
    key_path = r"Software\KMS\マブラヴ・ガールズガーデン"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
    except FileNotFoundError:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)

    setting_val_name = "Inu_LocalSetting_h2671978131"
    obj = None
    i = 0
    while True:
        try:
            name, val, vtype = winreg.EnumValue(key, i)
            if name.startswith("Inu_LocalSetting"):
                setting_val_name = name
                if isinstance(val, bytes):
                    raw = val.rstrip(b"\x00").decode("utf-8", errors="ignore")
                    if raw:
                        obj = json.loads(raw)
                break
            i += 1
        except OSError:
            break

    if not isinstance(obj, dict):
        obj = {}
    sound = obj.setdefault("Sound", {})
    for k in ["AllMute", "BgmMute", "SeMute", "VoiceMute", "BackgroundVoiceMute", "ActualBackgroundVoiceMute"]:
        sound[k] = True
    for k in ["BgmVolume", "SeVolume", "VoiceVolume", "BackgroundVoiceVolume", "ActualBackgroundVoiceVolume"]:
        sound[k] = 0
    for k in ["EnableBgm", "EnableSe", "EnableVoice", "EnableBackgroundVoice"]:
        sound[k] = False
    sys_cfg = obj.setdefault("System", {})
    sys_cfg["QualityLevel"] = sys_cfg.get("QualityLevel", 1)
    sys_cfg["SkillMovieCut"] = 1
    scen = obj.setdefault("Scenario", {})
    scen["ScenarioTextSpeed"] = 2
    scen["ScenarioVoiceDownload"] = False
    scen["DoNotShowVoiceDownload"] = True
    scen["DoNotShowIfPlayRated"] = True
    asset_dl = obj.setdefault("AssetDownload", {})
    asset_dl["IsBulkAssetDownloadConfirmed"] = True

    encoded = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\x00").encode("utf-8")
    winreg.SetValueEx(key, setting_val_name, 0, winreg.REG_BINARY, encoded)

    dwords = {
        "Screenmanager Fullscreen mode_h3630240806": 3,
        "Screenmanager Resolution Width_h182942802": 1280,
        "Screenmanager Resolution Window Width_h2524650974": 1280,
        "Screenmanager Resolution Height_h2627697771": 720,
        "Screenmanager Resolution Window Height_h1684712807": 720,
        "Screenmanager Resolution Use Native_h1405027254": 0,
    }
    for k, v in dwords.items():
        winreg.SetValueEx(key, k, 0, winreg.REG_DWORD, v)
    winreg.CloseKey(key)


def mute_process_audio_sessions(pid: int) -> bool:
    """Mutes the target PID's Windows CoreAudio session(s) without muting system master volume."""
    ps_script = f"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

[Guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), ComImport] class MMDeviceEnumeratorComObject {{ }}
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator {{
    int NotImpl1();
    [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppDevice);
}}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice {{
    [PreserveSig] int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
}}
[Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionManager2 {{
    int NotImpl1(); int NotImpl2();
    [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator SessionEnum);
}}
[Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionEnumerator {{
    [PreserveSig] int GetCount(out int SessionCount);
    [PreserveSig] int GetSession(int SessionCount, out IAudioSessionControl Session);
}}
[Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl {{ }}
[Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl2 {{
    int NotImpl1(); int NotImpl2(); int NotImpl3(); int NotImpl4(); int NotImpl5();
    int NotImpl6(); int NotImpl7(); int NotImpl8(); int NotImpl9();
    [PreserveSig] int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string pRetVal);
    [PreserveSig] int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string pRetVal);
    [PreserveSig] int GetProcessId(out uint pRetVal);
}}
[Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface ISimpleAudioVolume {{
    [PreserveSig] int SetMasterVolume(float fLevel, ref Guid EventContext);
    [PreserveSig] int GetMasterVolume(out float pfLevel);
    [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, ref Guid EventContext);
    [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool pbMute);
}}

public static class ProcessAudioMuter {{
    public static int MutePid(uint targetPid) {{
        int muted = 0;
        var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
        IMMDevice device;
        if (enumerator.GetDefaultAudioEndpoint(0, 1, out device) != 0 || device == null) return 0;
        Guid iid = typeof(IAudioSessionManager2).GUID;
        object obj;
        if (device.Activate(ref iid, 23, IntPtr.Zero, out obj) != 0 || obj == null) return 0;
        var mgr = (IAudioSessionManager2)obj;
        IAudioSessionEnumerator sessionEnum;
        if (mgr.GetSessionEnumerator(out sessionEnum) != 0 || sessionEnum == null) return 0;
        int count;
        sessionEnum.GetCount(out count);
        Guid ctx = Guid.Empty;
        for (int i = 0; i < count; i++) {{
            IAudioSessionControl ctl;
            sessionEnum.GetSession(i, out ctl);
            var ctl2 = ctl as IAudioSessionControl2;
            var vol = ctl as ISimpleAudioVolume;
            if (ctl2 != null && vol != null) {{
                uint spid;
                ctl2.GetProcessId(out spid);
                if (spid == targetPid) {{
                    vol.SetMute(true, ref ctx);
                    vol.SetMasterVolume(0.0f, ref ctx);
                    muted++;
                }}
            }}
        }}
        return muted;
    }}
}}
'@
[ProcessAudioMuter]::MutePid({pid})
"""
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        return int(res.stdout.strip().splitlines()[-1]) > 0
    except Exception:
        return False


def find_game_windows(pid: int | None = None) -> list[dict]:
    results = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        wpid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if pid is not None and wpid.value != pid:
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        crect = RECT()
        user32.GetClientRect(hwnd, ctypes.byref(crect))
        cw, ch = crect.right - crect.left, crect.bottom - crect.top
        if cw > 100 and ch > 100:
            results.append({
                "hwnd": int(hwnd),
                "pid": int(wpid.value),
                "class": cls_buf.value,
                "title": title_buf.value,
                "client_w": cw,
                "client_h": ch,
            })
        return True

    user32.EnumWindows(enum_cb, 0)
    return results


def list_child_windows(parent_hwnd: int) -> list[dict]:
    children = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_child_cb(hwnd, _lparam):
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        vis = bool(user32.IsWindowVisible(hwnd))
        wrect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(wrect))
        children.append({
            "hwnd": int(hwnd),
            "class": cls_buf.value,
            "title": title_buf.value,
            "visible": vis,
            "rect": [wrect.left, wrect.top, wrect.right, wrect.bottom],
        })
        return True

    user32.EnumChildWindows(parent_hwnd, enum_child_cb, 0)
    return children


class MuvLuvWindowDriver:
    def __init__(self, pid: int, hwnd: int):
        self.pid = pid
        self.hwnd = hwnd
        self._wgc_proc: subprocess.Popen | None = None

    @classmethod
    def find_pid(cls) -> int | None:
        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == ctypes.c_void_p(-1).value:
            return None
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if pe.szExeFile.lower() == "muv_luv_girlsgardenx_cl.exe":
                        # A killed client can linger as a 0-thread zombie entry; it owns no window,
                        # so never attach to it or a relaunch looks like "no Unity window".
                        if int(pe.cntThreads) > 0:
                            return int(pe.th32ProcessID)
                    if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            kernel32.CloseHandle(snap)
        return None

    @classmethod
    def attach_or_launch(cls, launch_if_missing: bool = True, timeout_s: float = 35.0) -> "MuvLuvWindowDriver":
        pid = cls.find_pid()
        if pid is not None:
            pass
        elif launch_if_missing:
            apply_silent_fast_registry()
            proc = subprocess.Popen([GAME_EXE], cwd=GAME_DIR)
            pid = proc.pid
        else:
            raise RuntimeError("Game process muv_luv_girlsgardenx_cl is not running.")

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            wins = find_game_windows(pid)
            unity_wins = [w for w in wins if w["class"] == "UnityWndClass" and w["client_w"] >= 640]
            if unity_wins:
                hwnd = unity_wins[0]["hwnd"]
                drv = cls(pid=pid, hwnd=hwnd)
                mute_process_audio_sessions(pid)
                return drv
            time.sleep(0.5)
        raise TimeoutError(f"Timed out waiting for UnityWndClass window of PID {pid}")

    def refresh_hwnd(self) -> int:
        pid = self.find_pid()
        if pid is None:
            raise RuntimeError("Game process is no longer running.")
        if pid != self.pid:
            self.pid = pid
            self.close_stream()
        wins = find_game_windows(self.pid)
        unity_wins = [w for w in wins if w["class"] == "UnityWndClass" and w["client_w"] >= 400] or wins
        if unity_wins and unity_wins[0]["hwnd"] != self.hwnd:
            self.hwnd = unity_wins[0]["hwnd"]
            self.close_stream()
        return self.hwnd

    def close_stream(self) -> None:
        if self._wgc_proc and self._wgc_proc.poll() is None:
            try:
                self._wgc_proc.kill()
            except Exception:
                pass
        self._wgc_proc = None

    def get_geometry(self) -> dict:
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            time.sleep(0.2)
        dwm_rect = RECT()
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(self.hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(dwm_rect),
            ctypes.sizeof(RECT),
        )
        if hr != 0:
            user32.GetWindowRect(self.hwnd, ctypes.byref(dwm_rect))
        cli_rect = RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(cli_rect))
        pt = POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return {
            "dwm": (dwm_rect.left, dwm_rect.top, dwm_rect.right, dwm_rect.bottom),
            "dwm_size": (dwm_rect.right - dwm_rect.left, dwm_rect.bottom - dwm_rect.top),
            "client_screen_origin": (pt.x, pt.y),
            "client_size": (cli_rect.right - cli_rect.left, cli_rect.bottom - cli_rect.top),
        }

    def _ensure_wgc_stream(self) -> subprocess.Popen:
        if self._wgc_proc is None or self._wgc_proc.poll() is not None:
            self._wgc_proc = subprocess.Popen(
                [WGC_HELPER, "stream-window", "--stdin"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        return self._wgc_proc

    def capture_printwindow(self) -> Image.Image:
        """Captures exact client area (e.g. 1280x720) via PrintWindow(PW_RENDERFULLCONTENT=2)."""
        self.refresh_hwnd()
        geo = self.get_geometry()
        cw, ch = geo["client_size"]
        wrect = RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(wrect))
        ww = max(cw, wrect.right - wrect.left)
        wh = max(ch, wrect.bottom - wrect.top)

        hwnd_dc = user32.GetWindowDC(self.hwnd)
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, ww, wh)
        old = gdi32.SelectObject(mem_dc, bmp)
        try:
            ok = user32.PrintWindow(self.hwnd, mem_dc, 2)
            if not ok:
                raise RuntimeError("PrintWindow(PW_RENDERFULLCONTENT) failed.")

            class BITMAPINFOHEADER(ctypes.Structure):
                _fields_ = [
                    ("biSize", wintypes.DWORD),
                    ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long),
                    ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD),
                ]

            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = ww
            bmi.biHeight = -wh  # top-down
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0
            buf = ctypes.create_string_buffer(ww * wh * 4)
            gdi32.GetDIBits(mem_dc, bmp, 0, wh, buf, ctypes.byref(bmi), 0)
            img = Image.frombuffer("RGBA", (ww, wh), buf, "raw", "BGRA", 0, 1).convert("RGB")
            cli_l, cli_t = geo["client_screen_origin"]
            ox, oy = max(0, cli_l - wrect.left), max(0, cli_t - wrect.top)
            return img.crop((ox, oy, min(img.width, ox + cw), min(img.height, oy + ch)))
        finally:
            gdi32.SelectObject(mem_dc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(self.hwnd, hwnd_dc)

    def capture_wgc_oneshot(self, timeout_s: float = 3.0) -> Image.Image:
        """Captures full DWM-composited window (including WebView overlays) via WgcCapture.exe."""
        self.refresh_hwnd()
        geo = self.get_geometry()
        dwm_w, dwm_h = geo["dwm_size"]
        if dwm_w <= 0 or dwm_h <= 0:
            raise RuntimeError("Empty DWM bounds for WGC capture.")
        req = json.dumps({
            "windowId": str(self.hwnd),
            "width": dwm_w,
            "height": dwm_h,
            "format": "png",
            "quality": 95,
            "requireFreshFrame": False,
        })
        res = subprocess.run(
            [WGC_HELPER, "capture-window", "--stdin"],
            input=req,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_s,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode != 0 or not res.stdout.strip():
            raise RuntimeError(f"WGC helper exited {res.returncode}: {res.stderr.strip()}")
        resp = json.loads(res.stdout.strip().splitlines()[-1])
        if not resp.get("ok"):
            raise RuntimeError(f"WGC failed: {resp.get('message')}")
        raw_bytes = base64.b64decode(resp["imageBase64"])
        wgc_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")

        dwm_l, dwm_t, _, _ = geo["dwm"]
        cli_l, cli_t = geo["client_screen_origin"]
        cli_w, cli_h = geo["client_size"]
        sx = wgc_img.width / max(1, dwm_w)
        sy = wgc_img.height / max(1, dwm_h)
        crop_box = (
            max(0, int(round((cli_l - dwm_l) * sx))),
            max(0, int(round((cli_t - dwm_t) * sy))),
            min(wgc_img.width, int(round((cli_l - dwm_l + cli_w) * sx))),
            min(wgc_img.height, int(round((cli_t - dwm_t + cli_h) * sy))),
        )
        if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
            wgc_img = wgc_img.crop(crop_box)
        return wgc_img

    def capture_client(self, out_path: str | pathlib.Path | None = None, prefer_wgc: bool = True) -> tuple[Image.Image, str]:
        img: Image.Image | None = None
        if prefer_wgc and os.path.exists(WGC_HELPER):
            try:
                geo = self.get_geometry()
                dwm_w, dwm_h = geo["dwm_size"]
                if dwm_w > 0 and dwm_h > 0:
                    proc = self._ensure_wgc_stream()
                    req = {
                        "windowId": str(self.hwnd),
                        "width": dwm_w,
                        "height": dwm_h,
                        "format": "png",
                        "quality": 95,
                        "requireFreshFrame": False,
                    }
                    assert proc.stdin and proc.stdout
                    proc.stdin.write(json.dumps(req) + "\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    if line:
                        resp = json.loads(line)
                        if resp.get("ok"):
                            raw_bytes = base64.b64decode(resp["imageBase64"])
                            wgc_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                            dwm_l, dwm_t, _, _ = geo["dwm"]
                            cli_l, cli_t = geo["client_screen_origin"]
                            cli_w, cli_h = geo["client_size"]
                            sx = wgc_img.width / max(1, dwm_w)
                            sy = wgc_img.height / max(1, dwm_h)
                            crop_box = (
                                max(0, int(round((cli_l - dwm_l) * sx))),
                                max(0, int(round((cli_t - dwm_t) * sy))),
                                min(wgc_img.width, int(round((cli_l - dwm_l + cli_w) * sx))),
                                min(wgc_img.height, int(round((cli_t - dwm_t + cli_h) * sy))),
                            )
                            if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
                                wgc_img = wgc_img.crop(crop_box)
                            img = wgc_img
                        else:
                            self.close_stream()
                    else:
                        self.close_stream()
            except Exception:
                self.close_stream()
                img = None
        if img is None:
            img = self.capture_printwindow()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        sha = hashlib.sha256(png_bytes).hexdigest()
        if out_path is not None:
            p = pathlib.Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(png_bytes)
        return img, sha

    def ocr(self, img_or_bytes: Image.Image | bytes) -> list[dict]:
        if isinstance(img_or_bytes, Image.Image):
            buf = io.BytesIO()
            img_or_bytes.save(buf, format="PNG")
            png_bytes = buf.getvalue()
            w, h = img_or_bytes.size
        else:
            png_bytes = img_or_bytes
            im = Image.open(io.BytesIO(png_bytes))
            w, h = im.size
        b64 = base64.b64encode(png_bytes).decode("ascii")
        payload = json.dumps({"imageDataUrl": f"data:image/png;base64,{b64}"}).encode("utf-8")
        req = urllib.request.Request(OCR_URL, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            body = json.loads(r.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"OCR failed: {body}")
        out = []
        for line in body.get("lines", []):
            box = line.get("box", [])
            if not box:
                continue
            xs = [pt["x"] for pt in box]
            ys = [pt["y"] for pt in box]
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)
            out.append({
                "text": line.get("text", ""),
                "score": line.get("score", 0.0),
                "cx": cx,
                "cy": cy,
                "nx": round(cx / max(1, w), 4),
                "ny": round(cy / max(1, h), 4),
                "bbox": [min(xs), min(ys), max(xs), max(ys)],
            })
        return out

    def _vlm_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if VLM_API_KEY:
            headers["Authorization"] = f"Bearer {VLM_API_KEY}"
        return headers

    def _discover_vlm_model(self, fallback_model: str) -> str:
        try:
            req = urllib.request.Request(VLM_MODELS_URL, headers=self._vlm_headers())
            with urllib.request.urlopen(req, timeout=3) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace")).get("data", [])
            if data and isinstance(data[0], dict) and data[0].get("id"):
                return str(data[0]["id"])
        except Exception:
            pass
        return fallback_model

    def vlm_ask(self, img: Image.Image, prompt: str, max_tokens: int = 512) -> str:
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        cfg_model = VLM_MODEL
        if not cfg_model or cfg_model.lower() == "auto":
            model_id = getattr(self, "_resolved_vlm_model", None) or self._discover_vlm_model("local")
            self._resolved_vlm_model = model_id
        elif getattr(self, "_vlm_config_model", None) != cfg_model:
            self._vlm_config_model = cfg_model
            self._resolved_vlm_model = cfg_model
            model_id = cfg_model
        else:
            model_id = getattr(self, "_resolved_vlm_model", None) or cfg_model

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ]

        def _post_vlm(payload: dict) -> str:
            req = urllib.request.Request(
                VLM_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers=self._vlm_headers(),
            )
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read().decode("utf-8"))
            return resp["choices"][0]["message"]["content"]

        body: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        if not getattr(self, "_vlm_omit_enable_thinking", False):
            body["enable_thinking"] = False

        try:
            return _post_vlm(body)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if e.code in (400, 404, 422):
                discovered = self._discover_vlm_model(model_id)
                retry_body = {
                    "model": discovered,
                    "messages": messages,
                    "temperature": 0.1,
                    "max_tokens": max_tokens,
                }
                try:
                    out = _post_vlm(retry_body)
                    self._resolved_vlm_model = discovered
                    self._vlm_omit_enable_thinking = True
                    return out
                except urllib.error.HTTPError as e2:
                    err_body2 = e2.read().decode("utf-8", errors="replace")
                    raise RuntimeError(f"HTTP {e2.code}: {err_body2[:300]}") from e2
            raise RuntimeError(f"HTTP {e.code}: {err_body[:300]}") from e

    def _resolve_target_for_client_point(self, cx: int, cy: int) -> tuple[int, int, int]:
        """Resolves child HWND (e.g. WebView) if one covers (cx, cy), returning (target_hwnd, local_x, local_y)."""
        geo = self.get_geometry()
        sx = geo["client_screen_origin"][0] + cx
        sy = geo["client_screen_origin"][1] + cy
        pt = POINT(cx, cy)
        child = user32.ChildWindowFromPointEx(self.hwnd, pt, 0x0001 | 0x0002)  # skip invisible/disabled
        if child and child != self.hwnd:
            # Find deepest descendant
            while True:
                cpt = POINT(sx, sy)
                user32.ScreenToClient(child, ctypes.byref(cpt))
                sub = user32.ChildWindowFromPointEx(child, cpt, 0x0001 | 0x0002)
                if not sub or sub == child:
                    return int(child), int(cpt.x), int(cpt.y)
                child = sub
        return self.hwnd, cx, cy

    def ensure_window_active_msg(self, target_hwnd: int | None = None) -> None:
        h = target_hwnd or self.hwnd
        WM_ACTIVATEAPP = 0x001C
        WM_SETFOCUS = 0x0007
        cur_tid = kernel32.GetCurrentThreadId()
        pid_tmp = wintypes.DWORD(0)
        win_tid = user32.GetWindowThreadProcessId(h, ctypes.byref(pid_tmp))
        attached = False
        if win_tid and win_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, win_tid, True))
        try:
            user32.SetActiveWindow(h)
            user32.SetFocus(h)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, win_tid, False)
        user32.SendMessageW(self.hwnd, WM_ACTIVATEAPP, 1, 0)
        user32.SendMessageW(self.hwnd, WM_ACTIVATE, WA_ACTIVE, 0)
        user32.SendMessageW(h, WM_SETFOCUS, 0, 0)

    def click_bg(self, nx: float, ny: float, hold_ms: int = 55, *, activate: bool = True,
                 label: str = "") -> dict:
        """Post a click to the target child window, optionally leaving keyboard focus untouched."""
        geo = self.get_geometry()
        cw, ch = geo["client_size"]
        cx = int(round(nx * cw))
        cy = int(round(ny * ch))
        target_hwnd, lx, ly = self._resolve_target_for_client_point(cx, cy)
        if activate:
            self.ensure_window_active_msg(target_hwnd)
        lp = make_lparam(lx, ly)
        if _trace:
            _trace.snap(f"bg-click-before-{label or 'x'}", note=f"post {label} @client({cx},{cy})")
            _trace.event("click_bg", label=label, client=[cx, cy], local=[lx, ly],
                         hwnd=target_hwnd, lparam=lp, hold_ms=hold_ms, activate=activate)
        user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.025)
        if not user32.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp):
            raise ctypes.WinError()
        time.sleep(hold_ms / 1000.0)
        if not user32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, lp):
            raise ctypes.WinError()
        if _trace:
            _trace.snap(f"bg-click-after-{label or 'x'}", note=f"after post {label}")
        return {"mode": "bg", "target_hwnd": target_hwnd, "client": [cx, cy], "local": [lx, ly]}

    def ensure_foreground(self, settle_s: float = 0.12, retries: int = 6) -> bool:
        """Raise and verify the OS foreground.

        This is the precondition for every pointer path. Proven 2026-11-26 on the live client:
        with another window in front (chat/console), BOTH posted WM_LBUTTONDOWN and hardware
        mouse_event clicks are dropped on the 标题 page; as soon as the game owns the foreground,
        a hardware click advances 标题 -> 生日设置.

        A plain SetForegroundWindow from a background process is refused by Windows (this is why
        earlier attempts reported "clicks do nothing"), so we borrow the input queue of whichever
        thread currently owns the foreground: attach -> raise -> detach. That call succeeds and the
        window keeps the foreground afterwards.
        """
        if user32.GetForegroundWindow() == self.hwnd:
            return True
        for _ in range(max(1, retries)):
            fg = user32.GetForegroundWindow()
            if fg == self.hwnd:
                return True
            cur_tid = kernel32.GetCurrentThreadId()
            fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                user32.BringWindowToTop(self.hwnd)
                user32.SetForegroundWindow(self.hwnd)
                user32.SetFocus(self.hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
            time.sleep(settle_s)
        return user32.GetForegroundWindow() == self.hwnd

    def click_fg(self, nx: float, ny: float, hold_ms: int = 45, idle_guard_ms: int = 1800,
                 restore_cursor: bool = True, label: str = "") -> dict:
        """Deliver a click on whichever surface owns the point.

        Two proven channels (2026-11-26, live client):
        * SDK/web page (point resolves to a Chrome_* child): park the real cursor and post the
          button messages - the CEF native channel, accepted even while the game is not raised.
        * Unity page (point resolves to the game hwnd itself): a REAL hardware press
          (SetCursorPos + mouse_event), which only lands while the game owns the foreground.
          The earlier "hardware is dropped" reading was an artefact of the console window owning
          the foreground; posting to Unity is what is actually ignored.
        """
        wait_for_user_idle(idle_guard_ms)
        if not self.ensure_foreground():
            print(f"[warn] 前台窗口不是游戏窗口（{user32.GetForegroundWindow()}），点击可能被丢弃", flush=True)
        geo = self.get_geometry()
        cw, ch = geo["client_size"]
        cx = int(round(nx * cw))
        cy = int(round(ny * ch))
        sx = geo["client_screen_origin"][0] + cx
        sy = geo["client_screen_origin"][1] + cy

        prev_pt = POINT()
        user32.GetCursorPos(ctypes.byref(prev_pt))
        target_hwnd, _, _ = self._resolve_target_for_client_point(cx, cy)
        if _trace:
            _trace.snap(f"fg-click-before-{label or 'x'}",
                        note=f"{label} client({cx},{cy}) screen({sx},{sy}) cursor_before=({prev_pt.x},{prev_pt.y})")
        user32.SetCursorPos(sx, sy)
        time.sleep(0.04)
        parked = POINT()
        user32.GetCursorPos(ctypes.byref(parked))
        mode = "click_fg_hardware"
        target_hwnd, _, _ = self._resolve_target_for_client_point(cx, cy)
        covered = user32.WindowFromPoint(POINT(sx, sy))
        if covered not in (self.hwnd, target_hwnd):
            print(f"[warn] ({sx},{sy}) 被其他窗口覆盖（hwnd={covered}），点击可能落到别的窗口", flush=True)
        # Hardware delivery for every surface: Unity ignores posted buttons, CEF accepts a real
        # click too, and posting fake activation messages to this client is what makes the SDK
        # dispose itself (Player.log shows SdkManager.Dispose entered from ApplicationWindowHandler
        # .WindowProc), so no synthetic window messages are sent on this path at all.
        user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(max(20, hold_ms) / 1000.0)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        res = {"mode": mode, "target_hwnd": target_hwnd, "client": [cx, cy], "local": [cx, cy]}
        time.sleep(0.12)  # let the client consume the event while the pointer is still there
        if _trace:
            _trace.event("click_fg", label=label, client=[cx, cy], wanted_screen=[sx, sy],
                         cursor_parked=[parked.x, parked.y],
                         clamped=(parked.x != sx or parked.y != sy),
                         cursor_restored=restore_cursor, receipt=res, mode=mode)
            _trace.snap(f"fg-click-after-{label or 'x'}", note=f"after {label}")
        if restore_cursor:
            user32.SetCursorPos(prev_pt.x, prev_pt.y)
        res["mode"] = mode
        res["screen"] = [sx, sy]
        return res

    def drag_bg(self, nx1: float, ny1: float, nx2: float, ny2: float, duration_ms: int = 380, steps: int = 16) -> dict:
        geo = self.get_geometry()
        cw, ch = geo["client_size"]
        x1, y1 = int(round(nx1 * cw)), int(round(ny1 * ch))
        x2, y2 = int(round(nx2 * cw)), int(round(ny2 * ch))
        target_hwnd, lx1, ly1 = self._resolve_target_for_client_point(x1, y1)
        dx_off, dy_off = lx1 - x1, ly1 - y1
        self.ensure_window_active_msg(target_hwnd)
        lp_start = make_lparam(lx1, ly1)
        user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, lp_start)
        time.sleep(0.025)
        user32.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp_start)
        time.sleep(0.06)
        step_sleep = max(0.01, (duration_ms / 1000.0) / max(1, steps))
        for i in range(1, steps + 1):
            t = i / steps
            ix = int(round(x1 + (x2 - x1) * t)) + dx_off
            iy = int(round(y1 + (y2 - y1) * t)) + dy_off
            user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, MK_LBUTTON, make_lparam(ix, iy))
            time.sleep(step_sleep)
        time.sleep(0.09)
        user32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, make_lparam(x2 + dx_off, y2 + dy_off))
        return {"mode": "bg_drag", "from": [x1, y1], "to": [x2, y2]}

    def drag_fg(self, nx1: float, ny1: float, nx2: float, ny2: float, duration_ms: int = 380, steps: int = 16,
                idle_guard_ms: int = 1800, restore_cursor: bool = True, label: str = "") -> dict:
        """Drag with the real pointer: hardware button down, pointer physically travels, button up.

        Same delivery rule as click_fg (see there): Unity listens to hardware, so the drag must be
        produced at the OS level instead of posted as messages.
        """
        wait_for_user_idle(idle_guard_ms)
        if not self.ensure_foreground():
            print(f"[warn] 前台窗口不是游戏窗口（{user32.GetForegroundWindow()}），拖拽可能被丢弃", flush=True)
        geo = self.get_geometry()
        cw, ch = geo["client_size"]
        ox, oy = geo["client_screen_origin"]
        x1, y1 = int(round(nx1 * cw)), int(round(ny1 * ch))
        x2, y2 = int(round(nx2 * cw)), int(round(ny2 * ch))

        prev_pt = POINT()
        user32.GetCursorPos(ctypes.byref(prev_pt))
        if _trace:
            _trace.snap(f"fg-drag-before-{label or 'x'}",
                        note=f"{label} path client({x1},{y1})->({x2},{y2}) duration={duration_ms}ms steps={steps}")
        user32.SetCursorPos(ox + x1, oy + y1)
        time.sleep(0.05)
        user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, 0)
        time.sleep(0.03)
        if _trace:
            _trace.event("drag_fg_start", label=label, from_client=[x1, y1], to_client=[x2, y2],
                         screen_from=[ox + x1, oy + y1], duration_ms=duration_ms, steps=steps)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.06)
        step_sleep = max(0.01, (duration_ms / 1000.0) / max(1, steps))
        for i in range(1, steps + 1):
            t = i / steps
            ix = int(round(x1 + (x2 - x1) * t))
            iy = int(round(y1 + (y2 - y1) * t))
            user32.SetCursorPos(ox + ix, oy + iy)
            user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, 0)
            if _trace:
                _trace.event("drag_fg_step", label=label, i=i, cursor=[ox + ix, oy + iy])
            time.sleep(step_sleep)
        time.sleep(0.09)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.12)
        if _trace:
            _trace.snap(f"fg-drag-after-{label or 'x'}", note=f"after {label}")
        if restore_cursor:
            user32.SetCursorPos(prev_pt.x, prev_pt.y)
        return {"mode": "drag_fg_cursor_then_post", "from": [x1, y1], "to": [x2, y2]}

    def ctrl_skip_bg(self, duration_ms: int = 600) -> dict:
        self.ensure_window_active_msg(self.hwnd)
        scan = user32.MapVirtualKeyW(VK_CONTROL, 0)
        lparam_down = 1 | (scan << 16)
        lparam_up = 1 | (scan << 16) | (1 << 30) | (1 << 31)
        user32.PostMessageW(self.hwnd, WM_KEYDOWN, VK_CONTROL, lparam_down)
        user32.PostMessageW(self.hwnd, WM_KEYDOWN, VK_LCONTROL, lparam_down)
        time.sleep(duration_ms / 1000.0)
        user32.PostMessageW(self.hwnd, WM_KEYUP, VK_LCONTROL, lparam_up)
        user32.PostMessageW(self.hwnd, WM_KEYUP, VK_CONTROL, lparam_up)
        return {"mode": "bg_ctrl", "duration_ms": duration_ms}

    def type_unicode_bg(self, text: str) -> dict:
        WM_CHAR = 0x0102
        self.ensure_window_active_msg(self.hwnd)
        for ch in text:
            user32.PostMessageW(self.hwnd, WM_CHAR, ord(ch), 1)
            time.sleep(0.02)
        return {"mode": "bg_type", "length": len(text)}

    def ctrl_skip_fg(self, duration_ms: int = 600, idle_guard_ms: int = 1800) -> dict:
        wait_for_user_idle(idle_guard_ms)
        if user32.GetForegroundWindow() != self.hwnd:
            user32.BringWindowToTop(self.hwnd)
            user32.SetForegroundWindow(self.hwnd)
            time.sleep(0.04)
        scan = user32.MapVirtualKeyW(VK_LCONTROL, 0)
        inp_down = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=VK_LCONTROL, wScan=scan, dwFlags=0, time=0, dwExtraInfo=0)))
        inp_up = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=VK_LCONTROL, wScan=scan, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)))
        user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(INPUT))
        try:
            end_t = time.monotonic() + (duration_ms / 1000.0)
            while time.monotonic() < end_t:
                if user32.GetForegroundWindow() != self.hwnd:
                    break
                time.sleep(0.05)
        finally:
            user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT))
        return {"mode": "fg_ctrl", "duration_ms": duration_ms}

    def _tap_vk(self, vk: int, hold_s: float = 0.015) -> None:
        scan = user32.MapVirtualKeyW(vk, 0)
        down = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=0, time=0, dwExtraInfo=0)))
        up = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)))
        user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
        time.sleep(hold_s)
        user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
        time.sleep(0.015)

    def clear_and_type_fg(self, nx: float, ny: float, text: str, idle_guard_ms: int = 1800, press_enter: bool = True) -> dict:
        """
        Clicks a Unity TMP_InputField at (nx, ny), thoroughly clears any existing text
        (Ctrl+A -> Backspace, plus End -> Backspace x4 + Home -> Delete x4),
        types the new text using virtual keys for ASCII digits/letters (or Unicode),
        and optionally presses Enter to commit OnEndEdit.
        """
        prev_pt = POINT()
        user32.GetCursorPos(ctypes.byref(prev_pt))
        self.click_fg(nx, ny, hold_ms=55, idle_guard_ms=idle_guard_ms, restore_cursor=False)
        self.ensure_foreground()  # only the keystrokes below need the OS foreground
        time.sleep(0.14)

        # 1. Ctrl+A + Backspace
        scan_ctrl = user32.MapVirtualKeyW(VK_LCONTROL, 0)
        ctrl_dn = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=VK_LCONTROL, wScan=scan_ctrl, dwFlags=0, time=0, dwExtraInfo=0)))
        ctrl_up = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=VK_LCONTROL, wScan=scan_ctrl, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)))
        user32.SendInput(1, ctypes.byref(ctrl_dn), ctypes.sizeof(INPUT))
        try:
            self._tap_vk(0x41)  # 'A'
        finally:
            user32.SendInput(1, ctypes.byref(ctrl_up), ctypes.sizeof(INPUT))
        time.sleep(0.03)
        self._tap_vk(0x08)  # VK_BACK

        # 2. Explicit End + Backspace x4 + Home + Delete x4 in case TMP_InputField ignores Ctrl+A
        self._tap_vk(0x23)  # VK_END
        for _ in range(4):
            self._tap_vk(0x08)  # VK_BACK
        self._tap_vk(0x24)  # VK_HOME
        for _ in range(4):
            self._tap_vk(0x2E)  # VK_DELETE
        time.sleep(0.05)

        # 3. Type characters (use native VK codes for '0'-'9' so Unity InputSystem & TMP both accept them)
        for ch in text:
            if "0" <= ch <= "9":
                self._tap_vk(ord(ch), hold_s=0.025)
            else:
                code = ord(ch)
                down = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)))
                up = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)))
                user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
                user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
                time.sleep(0.025)

        if press_enter:
            time.sleep(0.04)
            self._tap_vk(0x0D)  # VK_RETURN
        user32.SetCursorPos(prev_pt.x, prev_pt.y)  # hand the pointer back to the user
        return {"mode": "fg_clear_and_type", "nx": nx, "ny": ny, "text": text}

    def type_unicode_fg(self, text: str, idle_guard_ms: int = 1800) -> dict:
        wait_for_user_idle(idle_guard_ms)
        if user32.GetForegroundWindow() != self.hwnd:
            user32.BringWindowToTop(self.hwnd)
            user32.SetForegroundWindow(self.hwnd)
            time.sleep(0.04)
        for ch in text:
            if "0" <= ch <= "9":
                self._tap_vk(ord(ch), hold_s=0.02)
            else:
                code = ord(ch)
                down = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)))
                up = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)))
                user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
                user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
                time.sleep(0.02)
        return {"mode": "fg_type", "length": len(text)}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["launch", "capture", "ocr", "children", "click_bg", "click_fg", "drag_bg", "drag_fg", "ctrl_bg", "ctrl_fg", "mute"])
    parser.add_argument("--out", default=str(REPO_ROOT / "probe" / "latest.png"))
    parser.add_argument("--nx", type=float, default=0.5)
    parser.add_argument("--ny", type=float, default=0.5)
    parser.add_argument("--nx2", type=float, default=0.5)
    parser.add_argument("--ny2", type=float, default=0.3)
    parser.add_argument("--ms", type=int, default=500)
    args = parser.parse_args()

    drv = MuvLuvWindowDriver.attach_or_launch(launch_if_missing=(args.action == "launch"))
    try:
        if args.action in ("launch", "capture"):
            if args.action == "launch":
                # Wait a few seconds for splash/title & mute audio again once audio session initializes
                for _ in range(8):
                    time.sleep(1.0)
                    mute_process_audio_sessions(drv.pid)
            img, sha = drv.capture_client(args.out, require_fresh=True)
            print(json.dumps({
                "pid": drv.pid,
                "hwnd": drv.hwnd,
                "geometry": drv.get_geometry(),
                "image_size": img.size,
                "sha256": sha,
                "out": args.out,
            }, ensure_ascii=False))
        elif args.action == "ocr":
            img, sha = drv.capture_client(args.out, require_fresh=True)
            lines = drv.ocr(img)
            print(json.dumps({"sha256": sha, "size": img.size, "lines": lines}, ensure_ascii=False, indent=2))
        elif args.action == "children":
            print(json.dumps(list_child_windows(drv.hwnd), ensure_ascii=False, indent=2))
        elif args.action == "mute":
            ok = mute_process_audio_sessions(drv.pid)
            print(json.dumps({"pid": drv.pid, "muted": ok}))
        elif args.action == "click_bg":
            r = drv.click_bg(args.nx, args.ny)
            print(json.dumps(r))
        elif args.action == "click_fg":
            r = drv.click_fg(args.nx, args.ny)
            print(json.dumps(r))
        elif args.action == "drag_bg":
            r = drv.drag_bg(args.nx, args.ny, args.nx2, args.ny2, duration_ms=args.ms)
            print(json.dumps(r))
        elif args.action == "drag_fg":
            r = drv.drag_fg(args.nx, args.ny, args.nx2, args.ny2, duration_ms=args.ms)
            print(json.dumps(r))
        elif args.action == "ctrl_bg":
            r = drv.ctrl_skip_bg(duration_ms=args.ms)
            print(json.dumps(r))
        elif args.action == "ctrl_fg":
            r = drv.ctrl_skip_fg(duration_ms=args.ms)
            print(json.dumps(r))
    finally:
        drv.close_stream()
