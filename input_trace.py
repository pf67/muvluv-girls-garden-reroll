"""Frame + input-trajectory recorder, shared by the driver and the captcha solver.

Every action that touches the client records:
  * a frame immediately BEFORE the action,
  * the exact parameters that were delivered (client point, screen point, target HWND,
    posted lParam, cursor position, per-step mouse offsets),
  * a frame immediately AFTER the action.

Usage:
    import input_trace as T
    T.enable(r"runs\trace-xxx", capture=drv.capture_client)
    ...
    T.snap("before-click", note="登入")
    T.event("click", mode="park_then_post", client=[cx, cy], screen=[sx, sy], hwnd=h, lparam=l)
    ...
    T.close()

`T.snap` dedupes identical frames by SHA-1 and returns the path of the first occurrence, so a
polling loop can snapshot every 300 ms without filling the disk.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import time
from typing import Any, Callable

_TRACE: "Trace | None" = None


class Trace:
    def __init__(self, root: str | pathlib.Path, capture: Callable[..., Any] | None = None) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.capture = capture
        self.index = 0
        self.t0 = time.monotonic()
        self._last_sha: dict[str, str] = {}
        self.jsonl = self.root / "trace.jsonl"
        self.jsonl.write_text("", encoding="utf-8")

    # -- helpers -----------------------------------------------------------
    def _emit(self, payload: dict) -> None:
        payload.setdefault("t", round(time.monotonic() - self.t0, 3))
        payload.setdefault("ts", time.strftime("%H:%M:%S"))
        with self.jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def snap(self, tag: str, capture: Callable[..., Any] | None = None, note: str = "") -> str | None:
        cap = capture or self.capture
        if cap is None:
            return None
        try:
            img = cap()
            if isinstance(img, tuple):
                img = img[0]
            data = img.convert("RGB").tobytes()
            sha = hashlib.sha1(data).hexdigest()
        except Exception as exc:  # never break the run because evidence failed
            self._emit({"kind": "snap_error", "tag": tag, "error": str(exc)})
            return None
        if sha in self._last_sha:
            path = self._last_sha[sha]
            self._emit({"kind": "frame", "tag": tag, "note": note, "path": path, "duplicate": True})
            return path
        self.index += 1
        path = self.root / f"{self.index:03d}-{tag}.png"
        try:
            img.save(path)
        except Exception as exc:
            self._emit({"kind": "snap_error", "tag": tag, "error": str(exc)})
            return None
        self._last_sha[sha] = str(path)
        self._emit({"kind": "frame", "tag": tag, "note": note, "path": str(path), "sha": sha[:12]})
        return str(path)

    def event(self, kind: str, **payload: Any) -> None:
        self._emit({"kind": kind, **payload})

    def image(self, tag: str) -> str | None:
        """Convenience: snapshot a frame produced elsewhere (e.g. an already-captured img)."""
        return self.snap(tag)


def enable(root: str | pathlib.Path, capture: Callable[..., Any] | None = None) -> Trace:
    global _TRACE
    _TRACE = Trace(root, capture)
    _TRACE.event("trace_start", root=str(root))
    return _TRACE


def current() -> "Trace | None":
    return _TRACE


def snap(tag: str, capture: Callable[..., Any] | None = None, note: str = "") -> str | None:
    return _TRACE.snap(tag, capture=capture, note=note) if _TRACE else None


def event(kind: str, **payload: Any) -> None:
    if _TRACE:
        _TRACE.event(kind, **payload)


def save_image(img, tag: str, note: str = "") -> str | None:
    """Save an image that the caller already captured (keeps one capture per step)."""
    if _TRACE is None or img is None:
        return None
    return _TRACE.snap(tag, capture=lambda: img, note=note)


def close() -> None:
    global _TRACE
    if _TRACE:
        _TRACE.event("trace_end", frames=_TRACE.index)
        _TRACE = None
