import json
import os
import pathlib
import subprocess
import time
import traceback
import muvluv_driver as m

ROOT = pathlib.Path(__file__).parent
IPC_DIR = ROOT / "ipc"
IPC_DIR.mkdir(parents=True, exist_ok=True)
REQ_FILE = IPC_DIR / "request.json"
RESP_FILE = IPC_DIR / "response.json"
STATUS_FILE = IPC_DIR / "host_status.json"

for f in (REQ_FILE, RESP_FILE):
    if f.exists():
        f.unlink()


def kill_game() -> None:
    pid = m.MuvLuvWindowDriver.find_pid()
    if pid:
        subprocess.run(
            ["taskkill", "/F", "/PID", str(pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        time.sleep(1.0)


def launch_and_attach() -> m.MuvLuvWindowDriver:
    m.apply_silent_fast_registry()
    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=True, timeout_s=40.0)
    m.mute_process_audio_sessions(drv.pid)
    return drv


print("Session host starting game inside current desktop...", flush=True)
drv: m.MuvLuvWindowDriver | None = launch_and_attach()
last_mute = 0.0
print(f"Attached PID={drv.pid} HWND={drv.hwnd}", flush=True)

while True:
    now = time.monotonic()
    if drv is not None and now - last_mute > 2.0:
        try:
            if m.MuvLuvWindowDriver.find_pid() == drv.pid:
                m.mute_process_audio_sessions(drv.pid)
                STATUS_FILE.write_text(json.dumps({
                    "alive": True,
                    "pid": drv.pid,
                    "hwnd": drv.hwnd,
                    "ts": time.time(),
                }), encoding="utf-8")
        except Exception:
            pass
        last_mute = now

    if REQ_FILE.exists():
        try:
            raw = REQ_FILE.read_text(encoding="utf-8")
            if not raw.strip():
                time.sleep(0.05)
                continue
            req = json.loads(raw)
        except Exception:
            time.sleep(0.05)
            continue

        REQ_FILE.unlink(missing_ok=True)
        req_id = req.get("id", "")
        cmd = req.get("cmd", "")
        resp: dict = {"id": req_id, "ok": True}
        try:
            if cmd == "shutdown":
                kill_game()
                resp["msg"] = "shutting down"
                RESP_FILE.write_text(json.dumps(resp, ensure_ascii=False), encoding="utf-8")
                break
            elif cmd == "stop_game":
                kill_game()
                drv = None
                resp["msg"] = "game stopped"
            elif cmd == "start_game":
                kill_game()
                drv = launch_and_attach()
                resp["pid"] = drv.pid
                resp["hwnd"] = drv.hwnd
            else:
                if drv is None or m.MuvLuvWindowDriver.find_pid() is None:
                    drv = launch_and_attach()
                drv.refresh_hwnd()
                # Inside isolated desktop, idle_guard_ms=0 is safe because physical cursor is on Default desktop!
                if cmd == "capture":
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    resp.update({"out": out_p, "size": img.size, "sha256": sha})
                    if req.get("ocr", True):
                        resp["lines"] = drv.ocr(img)
                elif cmd == "click":
                    nx, ny = float(req["nx"]), float(req["ny"])
                    hold_ms = int(req.get("hold_ms", 60))
                    settle = float(req.get("settle", 0.9))
                    r = drv.click_bg(nx, ny, hold_ms=hold_ms)
                    time.sleep(settle)
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    resp.update({"action": r, "out": out_p, "sha256": sha})
                    if req.get("ocr", True):
                        resp["lines"] = drv.ocr(img)
                elif cmd == "drag":
                    nx1, ny1 = float(req["nx1"]), float(req["ny1"])
                    nx2, ny2 = float(req["nx2"]), float(req["ny2"])
                    ms = int(req.get("ms", 400))
                    steps = int(req.get("steps", 18))
                    settle = float(req.get("settle", 0.9))
                    r = drv.drag_bg(nx1, ny1, nx2, ny2, duration_ms=ms, steps=steps)
                    time.sleep(settle)
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    resp.update({"action": r, "out": out_p, "sha256": sha})
                    if req.get("ocr", True):
                        resp["lines"] = drv.ocr(img)
                elif cmd == "ctrl":
                    ms = int(req.get("ms", 1000))
                    settle = float(req.get("settle", 0.5))
                    r = drv.ctrl_skip_bg(duration_ms=ms)
                    time.sleep(settle)
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    resp.update({"action": r, "out": out_p, "sha256": sha})
                    if req.get("ocr", True):
                        resp["lines"] = drv.ocr(img)
                elif cmd == "type":
                    text = str(req["text"])
                    settle = float(req.get("settle", 0.5))
                    r = drv.type_unicode_bg(text)
                    time.sleep(settle)
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    resp.update({"action": r, "out": out_p, "sha256": sha})
                    if req.get("ocr", True):
                        resp["lines"] = drv.ocr(img)
                elif cmd == "eval":
                    ns = {"drv": drv, "m": m, "resp": resp, "time": time}
                    exec(str(req["code"]), ns)
                elif cmd == "vlm":
                    out_p = req.get("out") or str(ROOT / "probe" / "latest.png")
                    img, sha = drv.capture_client(out_p)
                    ans = drv.vlm_ask(img, str(req["prompt"]), max_tokens=int(req.get("max_tokens", 512)))
                    resp.update({"out": out_p, "sha256": sha, "answer": ans})
                elif cmd == "children":
                    resp["children"] = m.list_child_windows(drv.hwnd)
                else:
                    resp = {"id": req_id, "ok": False, "error": f"Unknown cmd: {cmd}"}
        except Exception as e:
            resp = {"id": req_id, "ok": False, "error": str(e), "trace": traceback.format_exc()}

        tmp_resp = IPC_DIR / "response.tmp"
        tmp_resp.write_text(json.dumps(resp, ensure_ascii=False), encoding="utf-8")
        tmp_resp.replace(RESP_FILE)

    time.sleep(0.06)
