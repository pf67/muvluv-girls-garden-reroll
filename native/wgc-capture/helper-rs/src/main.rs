use std::{
  io::{BufRead, Read, Write},
  thread::sleep,
  time::{Duration, SystemTime, UNIX_EPOCH},
};

use anyhow::{Context, Result, anyhow, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD as BASE64_STANDARD};
use image::{
  ColorType, DynamicImage, ImageBuffer, ImageEncoder, Rgba,
  codecs::{jpeg::JpegEncoder, png::PngEncoder},
  imageops::FilterType,
};
use serde::{Deserialize, Serialize};
use windows::{
  Foundation::TypedEventHandler,
  Graphics::{
    Capture::{Direct3D11CaptureFrame, Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession},
    DirectX::Direct3D11::{IDirect3DDevice, IDirect3DSurface},
    DirectX::DirectXPixelFormat,
  },
  Win32::{
    Foundation::{HMODULE, HWND, RECT},
    Graphics::{
      Direct3D::{D3D_DRIVER_TYPE_HARDWARE, D3D_FEATURE_LEVEL_11_0},
      Direct3D11::{
        D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAP_READ,
        D3D11_MAPPED_SUBRESOURCE, D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
        D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D,
      },
      Dwm::{DWMWA_CLOAKED, DwmGetWindowAttribute},
      Dxgi::{
        Common::{DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_SAMPLE_DESC},
        IDXGIDevice,
      },
    },
    System::{
      Com::{COINIT_MULTITHREADED, CoInitializeEx, CoUninitialize},
      Performance::{QueryPerformanceCounter, QueryPerformanceFrequency},
      WinRT::{
        Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess},
        Graphics::Capture::IGraphicsCaptureItemInterop,
      },
    },
    UI::WindowsAndMessaging::{
      GetForegroundWindow, GetWindowRect, IsIconic, IsWindow, IsWindowVisible,
    },
  },
  core::{Interface, factory},
};

mod frame_time;
mod window_capture;

const WGC_WINDOW_BACKEND: &str = "wgc-window";
const WGC_WINDOW_STREAM_BACKEND: &str = "wgc-window-stream";
const WGC_INITIAL_FRAME_TIMEOUT_MS: u64 = 3000;
const WGC_CACHED_FRAME_TIMEOUT_MS: u64 = 120;
// NOTICE: This is an event wait budget, not a playback delay. A strict capture
// must observe a compositor frame created after its request, including after
// transport holds; a frame merely left in the pool is not a fresh observation.
const WGC_REQUIRED_FRESH_FRAME_TIMEOUT_MS: u64 = 750;

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct CaptureWindowRequest {
  window_id: String,
  width: i32,
  height: i32,
  #[serde(default)]
  max_width: Option<f64>,
  #[serde(default)]
  max_height: Option<f64>,
  #[serde(default = "default_format")]
  format: String,
  #[serde(default = "default_quality")]
  quality: u8,
  #[serde(default)]
  reset_stream: bool,
  #[serde(default)]
  require_fresh_frame: bool,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct HelperResponse {
  ok: bool,
  #[serde(skip_serializing_if = "Option::is_none")]
  source_id: Option<String>,
  #[serde(skip_serializing_if = "Option::is_none")]
  image_base64: Option<String>,
  #[serde(skip_serializing_if = "Option::is_none")]
  width: Option<u32>,
  #[serde(skip_serializing_if = "Option::is_none")]
  height: Option<u32>,
  #[serde(skip_serializing_if = "Option::is_none")]
  frame_freshness: Option<String>,
  #[serde(skip_serializing_if = "Option::is_none")]
  captured_at: Option<u64>,
  #[serde(skip_serializing_if = "Option::is_none")]
  stream_epoch: Option<u64>,
  #[serde(skip_serializing_if = "Option::is_none")]
  frame_sequence: Option<u64>,
  #[serde(skip_serializing_if = "Option::is_none")]
  window_state: Option<CaptureWindowState>,
  #[serde(skip_serializing_if = "Option::is_none")]
  message: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct CaptureWindowState {
  window_id: String,
  checked_at: u64,
  is_window: bool,
  is_foreground: bool,
  is_visible: bool,
  is_minimized: bool,
  is_cloaked: bool,
  cloak_flags: u32,
  bounds: CaptureWindowBounds,
}

#[derive(Debug, Clone, Copy, Serialize)]
struct CaptureWindowBounds {
  x: i32,
  y: i32,
  width: i32,
  height: i32,
}

struct ComApartment;

impl ComApartment {
  fn init() -> Result<Self> {
    unsafe {
      CoInitializeEx(None, COINIT_MULTITHREADED)
        .ok()
        .context("CoInitializeEx failed")?;
    }
    Ok(Self)
  }
}

impl Drop for ComApartment {
  fn drop(&mut self) {
    unsafe {
      CoUninitialize();
    }
  }
}

fn default_format() -> String {
  "jpeg".to_string()
}

fn default_quality() -> u8 {
  85
}

fn main() {
  if let Err(error) = run() {
    let response = HelperResponse::error(format!("{error:#}"));
    let _ = write_response(&mut std::io::stdout(), &response);
  }
}

impl HelperResponse {
  fn error(message: impl Into<String>) -> Self {
    Self {
      ok: false,
      source_id: None,
      image_base64: None,
      width: None,
      height: None,
      frame_freshness: None,
      captured_at: None,
      stream_epoch: None,
      frame_sequence: None,
      window_state: None,
      message: Some(message.into()),
    }
  }
}

fn run() -> Result<()> {
  let mut args = std::env::args().skip(1);
  let command = args.next().unwrap_or_default();

  match command.as_str() {
    "capture-window" => {
      let response = run_capture_window(args)?;
      write_response(&mut std::io::stdout(), &response)?;
      Ok(())
    },
    "stream-window" => run_stream_window(args),
    _ => bail!("unsupported command: {command}"),
  }
}

fn run_capture_window(mut args: impl Iterator<Item = String>) -> Result<HelperResponse> {
  let input_mode = args.next().unwrap_or_default();
  if input_mode != "--stdin" {
    bail!("capture-window requires --stdin");
  }
  let mut stdin = String::new();
  std::io::stdin()
    .read_to_string(&mut stdin)
    .context("failed to read stdin")?;
  let request: CaptureWindowRequest =
    serde_json::from_str(&stdin).context("failed to parse capture-window request JSON")?;

  capture_window(&request)
}

fn capture_window(request: &CaptureWindowRequest) -> Result<HelperResponse> {
  let _com = ComApartment::init()?;
  let d3d = create_d3d_device()?;
  let direct3d = create_direct3d_device(&d3d.device)?;
  let mut stream = WgcWindowStream::new(&direct3d, &request.window_id, 1)?;
  stream.capture(&d3d, request, WGC_WINDOW_BACKEND)
}

fn run_stream_window(mut args: impl Iterator<Item = String>) -> Result<()> {
  let input_mode = args.next().unwrap_or_default();
  if input_mode != "--stdin" {
    bail!("stream-window requires --stdin");
  }

  let _com = ComApartment::init()?;
  let d3d = create_d3d_device()?;
  let direct3d = create_direct3d_device(&d3d.device)?;
  let stdin = std::io::stdin();
  let mut stdout = std::io::stdout();
  let mut stream: Option<WgcWindowStream> = None;
  let mut next_stream_epoch = 0u64;

  for line in stdin.lock().lines() {
    let line = match line {
      Ok(line) => line,
      Err(error) => {
        write_response(
          &mut stdout,
          &HelperResponse::error(format!("failed to read stream request: {error}")),
        )?;
        continue;
      },
    };

    let trimmed = line.trim();
    if trimmed.is_empty() {
      continue;
    }

    let request: CaptureWindowRequest = match serde_json::from_str(trimmed) {
      Ok(request) => request,
      Err(error) => {
        write_response(
          &mut stdout,
          &HelperResponse::error(format!("failed to parse stream request JSON: {error}")),
        )?;
        continue;
      },
    };

    let should_create_stream = request.reset_stream
      || stream
        .as_ref()
        .is_none_or(|current| current.window_id != request.window_id);
    if should_create_stream {
      next_stream_epoch = next_stream_epoch.saturating_add(1);
      stream = match WgcWindowStream::new(&direct3d, &request.window_id, next_stream_epoch) {
        Ok(next_stream) => Some(next_stream),
        Err(error) => {
          write_response(&mut stdout, &HelperResponse::error(format!("{error:#}")))?;
          None
        },
      };
    }

    let Some(current_stream) = stream.as_mut() else {
      continue;
    };

    match current_stream.capture(&d3d, &request, WGC_WINDOW_STREAM_BACKEND) {
      Ok(response) => write_response(&mut stdout, &response)?,
      Err(error) => {
        write_response(&mut stdout, &HelperResponse::error(format!("{error:#}")))?;
        stream = None;
      },
    }
  }

  Ok(())
}

fn write_response(
  output: &mut impl Write,
  response: &HelperResponse,
) -> Result<()> {
  serde_json::to_writer(&mut *output, response).context("failed to write helper response")?;
  output
    .write_all(b"\n")
    .context("failed to terminate helper response")?;
  output
    .flush()
    .context("failed to flush helper response")
}

struct WgcWindowStream {
  window_id: String,
  stream_epoch: u64,
  next_frame_sequence: u64,
  pool: Direct3D11CaptureFramePool,
  session: GraphicsCaptureSession,
  frame_ready: std::sync::Arc<std::sync::atomic::AtomicBool>,
  last_frame: Option<RetainedFrame>,
  _frame_arrived_token: i64,
}

#[derive(Clone)]
struct RetainedFrame {
  image: RgbaFrame,
  captured_at: u64,
  stream_epoch: u64,
  frame_sequence: u64,
}

/// Returning a frame to the pool is explicit even on conversion errors or when
/// skipping an older buffered frame; no D3D surface may outlive this lease.
struct WgcFrameLease {
  frame: Direct3D11CaptureFrame,
}

impl Drop for WgcFrameLease {
  fn drop(&mut self) {
    self.frame.Close().ok();
  }
}

impl WgcWindowStream {
  fn new(
    direct3d: &IDirect3DDevice,
    window_id: &str,
    stream_epoch: u64,
  ) -> Result<Self> {
    let hwnd = validate_window_is_capturable(window_id)?;

    let item = create_capture_item_for_window(hwnd)?;
    let size = item
      .Size()
      .context("failed to read capture item size")?;
    if size.Width <= 0 || size.Height <= 0 {
      bail!("capture item size is empty");
    }

    let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
      direct3d,
      DirectXPixelFormat::B8G8R8A8UIntNormalized,
      2,
      size,
    )
    .context("failed to create WGC frame pool")?;
    let session = pool
      .CreateCaptureSession(&item)
      .context("failed to create WGC capture session")?;
    disable_cursor_capture_if_supported(&session);

    let frame_ready = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let frame_ready_for_event = frame_ready.clone();
    let frame_arrived_token = pool
      .FrameArrived(&TypedEventHandler::<
        Direct3D11CaptureFramePool,
        windows::core::IInspectable,
      >::new(move |_, _| {
        frame_ready_for_event.store(true, std::sync::atomic::Ordering::SeqCst);
        Ok(())
      }))
      .context("failed to register WGC frame event")?;

    session
      .StartCapture()
      .context("failed to start WGC session")?;

    Ok(Self {
      window_id: window_id.to_string(),
      stream_epoch,
      next_frame_sequence: 0,
      pool,
      session,
      frame_ready,
      last_frame: None,
      _frame_arrived_token: frame_arrived_token,
    })
  }

  fn capture(
    &mut self,
    d3d: &D3dState,
    request: &CaptureWindowRequest,
    backend: &str,
  ) -> Result<HelperResponse> {
    // A previously valid stream can become cloaked while its HWND stays visible.
    // Reject the original target before consuming even a newly queued WGC frame.
    let window_state = capture_window_state_for_request(&self.window_id, request, backend)?;
    let not_before_qpc_100ns = if request.require_fresh_frame {
      Some(read_qpc_100ns()?)
    } else {
      None
    };
    let wait_timeout_ms = if self.last_frame.is_none() {
      WGC_INITIAL_FRAME_TIMEOUT_MS
    } else if request.require_fresh_frame {
      WGC_REQUIRED_FRESH_FRAME_TIMEOUT_MS
    } else {
      WGC_CACHED_FRAME_TIMEOUT_MS
    };
    let lease = match wait_for_frame(&self.pool, &self.frame_ready, wait_timeout_ms, not_before_qpc_100ns) {
      Ok(frame) => frame,
      Err(error) => {
        if is_wgc_frame_timeout(&error) {
          if let Some(last_frame) = self.last_frame.clone() {
            let window_state = capture_window_state_for_request(&self.window_id, request, backend)?;
            if request.require_fresh_frame {
              return Err(error).context(
                "the caller required a WGC frame newer than the retained stream frame",
              );
            }
            return encode_wgc_response(
              last_frame.image,
              last_frame.captured_at,
              last_frame.stream_epoch,
              last_frame.frame_sequence,
              request,
              backend,
              window_state,
              "reused",
              Some(
                "reused last WGC frame after no new frame arrived within the stream wait budget",
              ),
            );
          }
        }

        return Err(error).context("failed to receive WGC frame");
      },
    };
    let frame = &lease.frame;
    // SystemRelativeTime is the QPC instant at which DWM rendered this frame,
    // not when we dequeued or encoded it. See Microsoft documentation:
    // https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture.direct3d11captureframe.systemrelativetime
    let frame_qpc_100ns = frame.SystemRelativeTime()?.Duration;
    let sampled_qpc_100ns = read_qpc_100ns()?;
    let captured_at = frame_time::frame_unix_ms(frame_qpc_100ns, sampled_qpc_100ns, now_unix_ms());
    let content_size = frame
      .ContentSize()
      .context("failed to read WGC frame content size")?;
    if content_size.Width <= 0 || content_size.Height <= 0 {
      bail!("WGC frame content size is empty");
    }

    let rgba = {
      let surface = frame
        .Surface()
        .context("failed to read WGC frame surface")?;
      let texture = get_texture_from_surface(&surface)?;
      copy_texture_to_rgba(d3d, &texture)?
    };
    drop(lease);
    self.next_frame_sequence = self.next_frame_sequence.saturating_add(1);
    let frame_sequence = self.next_frame_sequence;
    self.last_frame = Some(RetainedFrame {
      image: rgba.clone(),
      captured_at,
      stream_epoch: self.stream_epoch,
      frame_sequence,
    });
    encode_wgc_response(
      rgba,
      captured_at,
      self.stream_epoch,
      frame_sequence,
      request,
      backend,
      window_state,
      "fresh",
      None,
    )
  }
}

impl Drop for WgcWindowStream {
  fn drop(&mut self) {
    let _ = self
      .pool
      .RemoveFrameArrived(self._frame_arrived_token);
    self.session.Close().ok();
    self.pool.Close().ok();
  }
}

struct D3dState {
  device: ID3D11Device,
  context: ID3D11DeviceContext,
}

fn create_d3d_device() -> Result<D3dState> {
  let mut device = None;
  let mut context = None;
  let mut feature_level = D3D_FEATURE_LEVEL_11_0;
  unsafe {
    D3D11CreateDevice(
      None,
      D3D_DRIVER_TYPE_HARDWARE,
      HMODULE::default(),
      D3D11_CREATE_DEVICE_BGRA_SUPPORT,
      Some(&[D3D_FEATURE_LEVEL_11_0]),
      D3D11_SDK_VERSION,
      Some(&mut device),
      Some(&mut feature_level),
      Some(&mut context),
    )
    .context("D3D11CreateDevice failed")?;
  }

  Ok(D3dState {
    device: device.ok_or_else(|| anyhow!("D3D11CreateDevice returned no device"))?,
    context: context.ok_or_else(|| anyhow!("D3D11CreateDevice returned no context"))?,
  })
}

fn create_direct3d_device(device: &ID3D11Device) -> Result<IDirect3DDevice> {
  let dxgi_device: IDXGIDevice = device
    .cast()
    .context("failed to cast D3D device to IDXGIDevice")?;
  let inspectable = unsafe {
    CreateDirect3D11DeviceFromDXGIDevice(&dxgi_device)
      .context("CreateDirect3D11DeviceFromDXGIDevice failed")?
  };
  inspectable
    .cast()
    .context("failed to cast WinRT D3D device")
}

fn create_capture_item_for_window(hwnd: HWND) -> Result<GraphicsCaptureItem> {
  let interop: IGraphicsCaptureItemInterop =
    factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()
      .context("failed to get GraphicsCaptureItem interop factory")?;
  unsafe {
    interop
      .CreateForWindow(hwnd)
      .context("CreateForWindow failed")
  }
}

fn disable_cursor_capture_if_supported(session: &GraphicsCaptureSession) {
  let _ = session.SetIsCursorCaptureEnabled(false);
}

fn validate_window_is_capturable(window_id: &str) -> Result<HWND> {
  let hwnd = parse_hwnd(window_id)?;

  if unsafe { !IsWindow(Some(hwnd)).as_bool() } {
    bail!("window handle is not valid: {}", window_id);
  }
  if unsafe { !IsWindowVisible(hwnd).as_bool() } {
    bail!("window is not visible: {}", window_id);
  }

  let mut cloaked_flags = 0u32;
  unsafe {
    DwmGetWindowAttribute(
      hwnd,
      DWMWA_CLOAKED,
      std::ptr::from_mut(&mut cloaked_flags).cast(),
      std::mem::size_of::<u32>() as u32,
    )
    .with_context(|| format!("cannot verify window capturability (DWMWA_CLOAKED): {window_id}"))?;
  }
  window_capture::validate_window_not_cloaked(window_id, cloaked_flags)?;

  Ok(hwnd)
}

/// Opted-in stream requests replace the host's per-frame state query with the
/// same exact-HWND health and outer bounds read inside the persistent helper.
fn capture_window_state_for_request(
  window_id: &str,
  request: &CaptureWindowRequest,
  backend: &str,
) -> Result<Option<CaptureWindowState>> {
  if backend != WGC_WINDOW_STREAM_BACKEND
    || request.max_width.is_none()
    || request.max_height.is_none()
  {
    validate_window_is_capturable(window_id)?;
    return Ok(None);
  }

  let state = read_capture_window_state(window_id)?;
  resolve_capture_dimensions(
    &state.bounds,
    request.max_width.unwrap(),
    request.max_height.unwrap(),
  )?;
  Ok(Some(state))
}

fn read_capture_window_state(window_id: &str) -> Result<CaptureWindowState> {
  let hwnd = parse_hwnd(window_id)?;
  if unsafe { !IsWindow(Some(hwnd)).as_bool() } {
    bail!("window handle is not valid: {window_id}");
  }

  let is_visible = unsafe { IsWindowVisible(hwnd).as_bool() };
  let is_minimized = unsafe { IsIconic(hwnd).as_bool() };
  let mut cloak_flags = 0u32;
  let mut rect = RECT::default();
  unsafe {
    DwmGetWindowAttribute(
      hwnd,
      DWMWA_CLOAKED,
      std::ptr::from_mut(&mut cloak_flags).cast(),
      std::mem::size_of::<u32>() as u32,
    )
    .with_context(|| format!("cannot verify window capturability (DWMWA_CLOAKED): {window_id}"))?;
    GetWindowRect(hwnd, &mut rect)
      .with_context(|| format!("cannot verify window capture bounds (GetWindowRect): {window_id}"))?;
  }

  let state = CaptureWindowState {
    window_id: window_id.to_string(),
    checked_at: now_unix_ms(),
    is_window: true,
    is_foreground: unsafe { GetForegroundWindow() == hwnd },
    is_visible,
    is_minimized,
    is_cloaked: cloak_flags != 0,
    cloak_flags,
    bounds: CaptureWindowBounds {
      x: rect.left,
      y: rect.top,
      width: rect.right.checked_sub(rect.left)
        .context("window capture width overflowed")?,
      height: rect.bottom.checked_sub(rect.top)
        .context("window capture height overflowed")?,
    },
  };
  validate_capture_window_state(&state)?;
  Ok(state)
}

/// Reject an unhealthy snapshot before accepting a frame, including retained
/// EOF frames whose compositor timestamp remains independent of this check.
fn validate_capture_window_state(state: &CaptureWindowState) -> Result<()> {
  if !state.is_window {
    bail!("window handle is not valid: {}", state.window_id);
  }
  if !state.is_visible {
    bail!("window is not visible: {}", state.window_id);
  }
  if state.is_minimized {
    bail!("window is minimized: {}", state.window_id);
  }
  window_capture::validate_window_not_cloaked(&state.window_id, state.cloak_flags)?;
  if state.bounds.width <= 0 || state.bounds.height <= 0 {
    bail!("window capture bounds are empty: {}", state.window_id);
  }
  Ok(())
}

/// Match the host's positive finite -> round -> scale dimension policy using
/// freshly queried outer bounds, before the encoder preserves frame aspect.
fn resolve_capture_dimensions(
  bounds: &CaptureWindowBounds,
  max_width: f64,
  max_height: f64,
) -> Result<(i32, i32)> {
  if bounds.width <= 0 || bounds.height <= 0 {
    bail!("window capture bounds are empty");
  }
  if !max_width.is_finite() || !max_height.is_finite()
    || max_width <= 0.0 || max_height <= 0.0
  {
    bail!("window capture dimension limits must be positive and finite");
  }

  let width = f64::from(bounds.width);
  let height = f64::from(bounds.height);
  let scale = (max_width.round() / width)
    .min(max_height.round() / height)
    .min(1.0);
  Ok((
    (width * scale).round().max(1.0) as i32,
    (height * scale).round().max(1.0) as i32,
  ))
}

fn wait_for_frame(
  pool: &Direct3D11CaptureFramePool,
  frame_ready: &std::sync::atomic::AtomicBool,
  timeout_ms: u64,
  not_before_qpc_100ns: Option<i64>,
) -> Result<WgcFrameLease> {
  let deadline = std::time::Instant::now() + Duration::from_millis(timeout_ms);
  loop {
    if let Some(frame) = take_latest_frame(pool, not_before_qpc_100ns)? {
      return Ok(frame);
    }

    if std::time::Instant::now() >= deadline {
      bail!("timed out waiting for WGC frame");
    }

    if frame_ready.swap(false, std::sync::atomic::Ordering::SeqCst) {
      if let Some(frame) = take_latest_frame(pool, not_before_qpc_100ns)? {
        return Ok(frame);
      }
    }

    sleep(Duration::from_millis(10));
  }
}

fn take_latest_frame(
  pool: &Direct3D11CaptureFramePool,
  not_before_qpc_100ns: Option<i64>,
) -> Result<Option<WgcFrameLease>> {
  let mut latest = None;
  while let Ok(frame) = pool.TryGetNextFrame() {
    let lease = WgcFrameLease { frame };
    if !frame_time::frame_is_fresh_for_request(lease.frame.SystemRelativeTime()?.Duration, not_before_qpc_100ns) {
      continue;
    }
    latest = Some(lease);
  }
  Ok(latest)
}

fn read_qpc_100ns() -> Result<i64> {
  let mut counter = 0;
  let mut frequency = 0;
  unsafe {
    QueryPerformanceCounter(&mut counter).context("failed to sample QPC")?;
    QueryPerformanceFrequency(&mut frequency).context("failed to read QPC frequency")?;
  }
  if frequency <= 0 {
    bail!("QPC frequency must be positive");
  }
  Ok(frame_time::qpc_to_100ns(counter, frequency))
}

fn is_wgc_frame_timeout(error: &anyhow::Error) -> bool {
  format!("{error:#}").contains("timed out waiting for WGC frame")
}

fn get_texture_from_surface(surface: &IDirect3DSurface) -> Result<ID3D11Texture2D> {
  let access: IDirect3DDxgiInterfaceAccess = surface
    .cast()
    .context("failed to cast IDirect3DSurface to IDirect3DDxgiInterfaceAccess")?;
  unsafe {
    access
      .GetInterface()
      .context("failed to get ID3D11Texture2D from IDirect3DSurface")
  }
}

#[derive(Clone)]
struct RgbaFrame {
  width: u32,
  height: u32,
  pixels: Vec<u8>,
}

fn encode_wgc_response(
  frame: RgbaFrame,
  captured_at: u64,
  stream_epoch: u64,
  frame_sequence: u64,
  request: &CaptureWindowRequest,
  backend: &str,
  window_state: Option<CaptureWindowState>,
  frame_freshness: &str,
  message: Option<&str>,
) -> Result<HelperResponse> {
  let (width, height) = match &window_state {
    Some(state) => resolve_capture_dimensions(
      &state.bounds,
      request.max_width.unwrap(),
      request.max_height.unwrap(),
    )?,
    None => (request.width, request.height),
  };
  let encoded = encode_image(
    frame,
    width,
    height,
    &request.format,
    request.quality,
  )?;

  Ok(HelperResponse {
    ok: true,
    source_id: Some(format!("{backend}:{}", request.window_id)),
    image_base64: Some(BASE64_STANDARD.encode(&encoded.bytes)),
    width: Some(encoded.width),
    height: Some(encoded.height),
    frame_freshness: Some(frame_freshness.to_string()),
    captured_at: Some(captured_at),
    stream_epoch: Some(stream_epoch),
    frame_sequence: Some(frame_sequence),
    window_state,
    message: message.map(str::to_string),
  })
}

fn copy_texture_to_rgba(
  d3d: &D3dState,
  texture: &ID3D11Texture2D,
) -> Result<RgbaFrame> {
  let mut desc = D3D11_TEXTURE2D_DESC::default();
  unsafe {
    texture.GetDesc(&mut desc);
  }

  if desc.Width == 0 || desc.Height == 0 {
    bail!("captured texture is empty");
  }

  if desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM {
    bail!("unsupported WGC texture format: {:?}", desc.Format);
  }

  let staging_desc = D3D11_TEXTURE2D_DESC {
    Width: desc.Width,
    Height: desc.Height,
    MipLevels: 1,
    ArraySize: 1,
    Format: desc.Format,
    SampleDesc: DXGI_SAMPLE_DESC {
      Count: 1,
      Quality: 0,
    },
    Usage: D3D11_USAGE_STAGING,
    BindFlags: 0,
    CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
    MiscFlags: 0,
  };

  let mut staging = None;
  unsafe {
    d3d.device
      .CreateTexture2D(&staging_desc, None, Some(&mut staging))
      .map_err(|error| {
        anyhow!(
          "failed to create staging texture: {error}; source width={} height={} format={:?} sample={} quality={} mip={} array={} misc={} bind={} cpu={}",
          desc.Width,
          desc.Height,
          desc.Format,
          desc.SampleDesc.Count,
          desc.SampleDesc.Quality,
          desc.MipLevels,
          desc.ArraySize,
          desc.MiscFlags,
          desc.BindFlags,
          desc.CPUAccessFlags,
        )
      })?;
  }
  let staging = staging.ok_or_else(|| anyhow!("CreateTexture2D returned no staging texture"))?;

  unsafe {
    d3d.context.CopyResource(&staging, texture);
  }

  let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
  unsafe {
    d3d
      .context
      .Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
      .context("failed to map staging texture")?;
  }

  let result = copy_mapped_bgra_to_rgba(&mapped, desc.Width, desc.Height);

  unsafe {
    d3d.context.Unmap(&staging, 0);
  }

  result
}

fn copy_mapped_bgra_to_rgba(
  mapped: &D3D11_MAPPED_SUBRESOURCE,
  width: u32,
  height: u32,
) -> Result<RgbaFrame> {
  if mapped.pData.is_null() {
    bail!("mapped texture pointer is null");
  }

  let source_stride = mapped.RowPitch as usize;
  let target_stride = width as usize * 4;
  if source_stride < target_stride {
    bail!("mapped texture row pitch is smaller than expected");
  }

  let source = unsafe {
    std::slice::from_raw_parts(mapped.pData as *const u8, source_stride * height as usize)
  };
  let mut pixels = vec![0u8; target_stride * height as usize];

  for y in 0..height as usize {
    let source_row = &source[y * source_stride..y * source_stride + target_stride];
    let target_row = &mut pixels[y * target_stride..(y + 1) * target_stride];
    for (source_px, target_px) in source_row
      .chunks_exact(4)
      .zip(target_row.chunks_exact_mut(4))
    {
      target_px[0] = source_px[2];
      target_px[1] = source_px[1];
      target_px[2] = source_px[0];
      target_px[3] = source_px[3];
    }
  }

  Ok(RgbaFrame {
    width,
    height,
    pixels,
  })
}

struct EncodedImage {
  bytes: Vec<u8>,
  width: u32,
  height: u32,
}

fn encode_image(
  frame: RgbaFrame,
  requested_width: i32,
  requested_height: i32,
  format: &str,
  quality: u8,
) -> Result<EncodedImage> {
  let target = resize_rgba_frame(frame, requested_width, requested_height)?;
  let format = format.to_ascii_lowercase();
  let mut bytes = Vec::new();

  match format.as_str() {
    "png" => {
      PngEncoder::new(&mut bytes)
        .write_image(
          &target.pixels,
          target.width,
          target.height,
          ColorType::Rgba8.into(),
        )
        .context("failed to encode PNG")?;
    },
    "jpeg" | "jpg" => {
      let mut rgb = Vec::with_capacity(target.width as usize * target.height as usize * 3);
      for px in target.pixels.chunks_exact(4) {
        rgb.extend_from_slice(&px[..3]);
      }
      JpegEncoder::new_with_quality(&mut bytes, quality.clamp(1, 100))
        .encode(&rgb, target.width, target.height, ColorType::Rgb8.into())
        .context("failed to encode JPEG")?;
    },
    _ => bail!("unsupported format: {format}"),
  }

  Ok(EncodedImage {
    bytes,
    width: target.width,
    height: target.height,
  })
}

fn resize_rgba_frame(
  frame: RgbaFrame,
  requested_width: i32,
  requested_height: i32,
) -> Result<RgbaFrame> {
  let max_width = requested_width.max(1) as u32;
  let max_height = requested_height.max(1) as u32;
  let scale = (max_width as f32 / frame.width as f32)
    .min(max_height as f32 / frame.height as f32)
    .min(1.0);
  let width = (frame.width as f32 * scale).round().max(1.0) as u32;
  let height = (frame.height as f32 * scale).round().max(1.0) as u32;

  if width == frame.width && height == frame.height {
    return Ok(frame);
  }

  let image = ImageBuffer::<Rgba<u8>, Vec<u8>>::from_raw(frame.width, frame.height, frame.pixels)
    .ok_or_else(|| anyhow!("failed to construct RGBA image buffer"))?;
  let resized = DynamicImage::ImageRgba8(image)
    .resize_exact(width, height, FilterType::Triangle)
    .to_rgba8();

  Ok(RgbaFrame {
    width,
    height,
    pixels: resized.into_raw(),
  })
}

fn parse_hwnd(window_id: &str) -> Result<HWND> {
  let trimmed = window_id.trim();
  let value = if let Some(hex) = trimmed.strip_prefix("0x") {
    isize::from_str_radix(hex, 16).context("failed to parse hex HWND")?
  } else {
    trimmed
      .parse::<isize>()
      .context("failed to parse HWND")?
  };
  Ok(HWND(value as *mut std::ffi::c_void))
}

fn now_unix_ms() -> u64 {
  SystemTime::now()
    .duration_since(UNIX_EPOCH)
    .unwrap_or_default()
    .as_millis() as u64
}

#[cfg(test)]
mod tests {
  use super::{
    CaptureWindowBounds, CaptureWindowRequest, CaptureWindowState, RgbaFrame,
    WGC_WINDOW_STREAM_BACKEND, encode_wgc_response, resolve_capture_dimensions,
    validate_capture_window_state,
  };

  fn healthy_state() -> CaptureWindowState {
    CaptureWindowState {
      window_id: "396236".to_string(),
      checked_at: 1000,
      is_window: true,
      is_foreground: false,
      is_visible: true,
      is_minimized: false,
      is_cloaked: false,
      cloak_flags: 0,
      bounds: CaptureWindowBounds { x: -1920, y: 0, width: 1920, height: 1080 },
    }
  }

  #[test]
  fn current_outer_bounds_determine_the_host_equivalent_capture_limit() {
    let mut state = healthy_state();
    assert_eq!(resolve_capture_dimensions(&state.bounds, 1280.0, 720.0).unwrap(), (1280, 720));
    state.bounds.width = 1280;
    state.bounds.height = 960;
    assert_eq!(resolve_capture_dimensions(&state.bounds, 1280.0, 720.0).unwrap(), (960, 720));
    assert_eq!(resolve_capture_dimensions(&state.bounds, 2000.0, 2000.0).unwrap(), (1280, 960));
  }

  #[test]
  fn capture_limits_are_rounded_before_scaling_and_outputs_stay_positive() {
    let state = healthy_state();
    assert_eq!(resolve_capture_dimensions(&state.bounds, 1279.6, 719.6).unwrap(), (1280, 720));
    assert_eq!(resolve_capture_dimensions(&state.bounds, 0.1, 0.1).unwrap(), (1, 1));
    for limit in [0.0, -1.0, f64::NAN, f64::INFINITY] {
      assert!(resolve_capture_dimensions(&state.bounds, limit, 720.0).is_err());
      assert!(resolve_capture_dimensions(&state.bounds, 1280.0, limit).is_err());
    }
  }

  #[test]
  fn unhealthy_or_empty_windows_cannot_authorize_a_capture() {
    let mut state = healthy_state();
    assert!(validate_capture_window_state(&state).is_ok());
    state.is_window = false;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window handle is not valid: 396236",
    );
    state.is_window = true;
    state.is_visible = false;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window is not visible: 396236",
    );
    state.is_visible = true;
    state.is_minimized = true;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window is minimized: 396236",
    );
    state.is_minimized = false;
    state.is_cloaked = true;
    state.cloak_flags = 2;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window is not capturable: DWM cloaked (flags=2): 396236",
    );
    state.is_cloaked = false;
    state.cloak_flags = 0;
    state.bounds.width = 0;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window capture bounds are empty: 396236",
    );
    assert!(resolve_capture_dimensions(&state.bounds, 1280.0, 720.0).is_err());
    state.bounds.width = 1920;
    state.bounds.height = -1;
    assert_eq!(
      validate_capture_window_state(&state).unwrap_err().to_string(),
      "window capture bounds are empty: 396236",
    );
    assert!(resolve_capture_dimensions(&state.bounds, 1280.0, 720.0).is_err());
  }

  #[test]
  fn reused_frame_keeps_its_timestamp_and_identity_with_a_current_window_snapshot() {
    let request: CaptureWindowRequest = serde_json::from_str(r#"{
      "windowId":"396236", "width":1, "height":1,
      "maxWidth":64, "maxHeight":64, "format":"png"
    }"#).unwrap();
    let mut state = healthy_state();
    state.bounds.width = 128;
    state.bounds.height = 128;
    let response = encode_wgc_response(
      RgbaFrame { width: 128, height: 64, pixels: vec![0; 128 * 64 * 4] },
      123,
      2,
      4,
      &request,
      WGC_WINDOW_STREAM_BACKEND,
      Some(state),
      "reused",
      None,
    ).unwrap();
    assert_eq!(response.captured_at, Some(123));
    assert_eq!(response.stream_epoch, Some(2));
    assert_eq!(response.frame_sequence, Some(4));
    assert_eq!(response.source_id.as_deref(), Some("wgc-window-stream:396236"));
    assert_eq!((response.width, response.height), (Some(64), Some(32)));
    let json = serde_json::to_value(&response).unwrap();
    assert_eq!(json["windowState"]["checkedAt"], 1000);
    assert_eq!(json["windowState"]["isWindow"], true);
    assert_eq!(json["windowState"]["bounds"]["width"], 128);
    assert_eq!(json["windowState"]["bounds"]["height"], 128);
    assert_eq!(json["frameFreshness"], "reused");
  }

  #[test]
  fn legacy_request_retains_sizing_and_omits_the_opt_in_window_snapshot() {
    let request: CaptureWindowRequest = serde_json::from_str(r#"{
      "windowId":"396236", "width":32, "height":32, "format":"png"
    }"#).unwrap();
    assert!(request.max_width.is_none());
    assert!(request.max_height.is_none());
    let response = encode_wgc_response(
      RgbaFrame { width: 128, height: 64, pixels: vec![0; 128 * 64 * 4] },
      123,
      2,
      4,
      &request,
      WGC_WINDOW_STREAM_BACKEND,
      None,
      "fresh",
      None,
    ).unwrap();
    assert_eq!((response.width, response.height), (Some(32), Some(16)));
    assert!(serde_json::to_value(&response).unwrap().get("windowState").is_none());
  }
}
