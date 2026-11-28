import json
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).parent
IPC_DIR = ROOT / "ipc"
REQ_FILE = IPC_DIR / "request.json"
RESP_FILE = IPC_DIR / "response.json"


def send_cmd(payload: dict, timeout_s: float = 75.0) -> dict:
    req_id = str(uuid.uuid4())
    payload = {"id": req_id, **payload}
    if RESP_FILE.exists():
        RESP_FILE.unlink(missing_ok=True)
    tmp_req = IPC_DIR / "request.tmp"
    tmp_req.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_req.replace(REQ_FILE)

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if RESP_FILE.exists():
            try:
                data = json.loads(RESP_FILE.read_text(encoding="utf-8"))
                if data.get("id") == req_id:
                    RESP_FILE.unlink(missing_ok=True)
                    return data
            except Exception:
                pass
        time.sleep(0.08)
    raise TimeoutError(f"Timed out waiting for session_host response to {payload.get('cmd')}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raw_arg = sys.argv[1]
    req = json.loads(raw_arg)
    res = send_cmd(req)
    print(json.dumps(res, ensure_ascii=False, indent=2))
