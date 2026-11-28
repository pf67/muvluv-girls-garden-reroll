import pathlib
import subprocess
import time
import muvluv_driver as m

STOP_FILE = pathlib.Path(__file__).parent / "stop_daemon.flag"
PAUSE_LAUNCH_FILE = pathlib.Path(__file__).parent / "pause_launch.flag"

if STOP_FILE.exists():
    STOP_FILE.unlink()

print("Starting MuvLuv silent game daemon...", flush=True)
while not STOP_FILE.exists():
    pid = m.MuvLuvWindowDriver.find_pid()
    if pid is None and not PAUSE_LAUNCH_FILE.exists():
        m.apply_silent_fast_registry()
        proc = subprocess.Popen([m.GAME_EXE], cwd=m.GAME_DIR)
        pid = proc.pid
        print(f"Launched muv_luv_girlsgardenx_cl.exe PID={pid}", flush=True)
    if pid is not None:
        m.mute_process_audio_sessions(pid)
    time.sleep(1.5)

print("Daemon stopping as requested.", flush=True)
