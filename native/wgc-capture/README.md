# WGC Capture Helper

Windows Graphics Capture helper executable used for DWM-composited window capture (including WebView overlays).

## Runtime contract

Default executable path (bundled in this repository):

```text
native/wgc-capture/WgcCapture.exe
```

Override path via environment variable:

```text
MUVLUV_WGC_HELPER=C:\path\to\WgcCapture.exe
```

## Build

Windows requirements:

- Visual Studio Build Tools with MSVC x64 tools.
- Rust MSVC toolchain.

Build from repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File native/wgc-capture/build-wgc-capture.ps1
```

The script builds `helper-rs` and copies the release binary to `native/wgc-capture/WgcCapture.exe`.

## Commands

- One-shot capture: `WgcCapture.exe capture-window --stdin`
- Persistent stream capture: `WgcCapture.exe stream-window --stdin`

Both read UTF-8 JSON requests (`windowId`, `width`, `height`, `format`, `quality`, `requireFreshFrame`) and emit UTF-8 JSON with `ok`, `imageBase64`, `width`, `height`, `frameFreshness`, and `capturedAt`.
