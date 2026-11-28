# 交接文档：Muv-Luv 少女庭园 — 自动滑动拼图验证码模块

> 状态：**进行中（未打通）**。几何识别、缺口定位、后台拖动通道都已验证可用；但**尚未取得一次真实通过**，
> 目前停在"拖动落点与验证容差"的收敛阶段。下文按"目标 → 已完成 → 关键实测结论 → 卡点 → 下一步 →
> 文件与环境清单"组织，接手者可以按最后一节直接复跑。

- 工作目录：仓库根目录（`muvluv-girls-garden-reroll`）
- 游戏：`muv_luv_girlsgardenx_cl.exe`（当前 PID 46140，主窗口 hwnd `96868564`，客户端固定 1280x720）
- 入口脚本：`Start-MuvLuvReroll.ps1` → `run_reroll.py`
- 本次新增：`captcha_slider.py`（验证码自动求解模块，可独立 CLI 运行）
- 本次新增探针：`probe/_probe_*.py`、`probe/_crop_widget.py`、`probe/_grid_crop.py` 等（开发期诊断用，不属于交付逻辑）

---

## 1. 目标

`run_reroll.py` 走 AROLABS/EROLABS 访客登录时会弹出 WebView 拼图滑块验证（"图像验证 / 请先通过验证 /
向右滑动->"）。原脚本在 `check_captcha_gate()` 里**等人手动拖**（`run_reroll.py:266` 起，会响铃提示）。
需要：把这一步做成自动完成——识别缺口 → 自动拖动 → 验证通过后继续（失败则刷新重试），人工只作兜底。

## 2. 已完成

### 2.1 `captcha_slider.py`（新增，约 620 行）

对外 API：

| 函数 | 作用 |
| --- | --- |
| `fresh_frame(drv, out_path=None)` | 取**实时**帧。强制走 `capture_client(..., prefer_wgc=False)`，即 PrintWindow，见 §3.1 |
| `find_slider_widget(img)` | 定位控件：滑轨矩形 + 上方拼图矩形 + 把手抓取点 |
| `locate_hole(img, widget)` | 定位缺口：返回 `HoleGuess(dx, x, y, residual, bright_delta, alpha, confidence)` |
| `track_has_progress(img, widget)` | 判断滑轨是否处于"蓝色/薄荷色进度填充"（拖动中/残留）状态 |
| `release_stuck_drag(drv, widget)` | 补发一次 `WM_LBUTTONUP`，解掉卡住的按下态 |
| `refresh_captcha(drv, lines, ...)` | 点刷新图标换一张验证码（OCR 找 "C"，回退固定坐标 `(0.5656, 0.3431)`） |
| `drag_handle(drv, widget, dx, foreground=False)` | 后台拖动（PostMessage），`foreground=True` 走 SendInput |
| `wait_for_captcha_result(drv)` | 轮询判定 `verified / failed / pending` |
| `solve_slider_captcha(drv, max_attempts=4, ...)` | 编排：识别 → 拖动 → 验证 → 刷新重试，可写 `ledger`/证据帧 |
| `diagnose_frame(frame_path, out_dir)` | 离线诊断单帧，输出 overlay（把拼图块贴到识别位置） |

CLI：

```powershell
# 在仓库根目录执行
$env:PYTHONPATH = (Get-Location).Path
python -X utf8 captcha_slider.py solve --dry-run          # 只识别不拖
python -X utf8 captcha_slider.py solve --attempts 4        # 真拖
python -X utf8 captcha_slider.py solve --fg                # 用 SendInput（需游戏在前台）
python -X utf8 captcha_slider.py diagnose --frame <png>    # 离线诊断
python -X utf8 captcha_slider.py refresh                   # 点刷新
```

### 2.2 已验证可用的部分

1. **控件几何定位**（`find_slider_widget`）通过 4 张离线新挑战帧 + 历史 `runs/.../step-012` 帧验证：
   - `photo = (540, 288, 740, 423)`，`track = (540, 426, 740, 466)`，把手抓取点 `(560, 445)`
   - 拼图块/缺口均为 44x44（含凸圆），控件尺寸在 1280x720 下固定
   - 关键点：滑轨判定不能只靠"连续亮像素段"（轨道上有深色文字 "向右滑动->"），要用**亮像素覆盖率 + 下方必须是深色卡片 + 上方必须有 ≥90px 高的图片块**三重校验，否则会被浅色图片内部的亮区误判（踩过这个坑）。
2. **缺口定位**（`locate_hole`）：把左侧停放的拼图块当模板，对图片内每个候选位置做**线性混合拟合**
   `hole ≈ a * piece + b`，要求 `a ∈ (0, 0.62)`、`b` 使平均亮度提高 ≥14、残差 ≤48。
   离线命中率 5/5（chal-0/1/2/3 + step-012），`dx` 与人工目测差 ≤3px 的有 4 例。
3. **后台拖动通道可用**：向 WebView 子窗口 `Chrome_RenderWidgetHostHWND`（hwnd `3938916`）PostMessage
   `WM_MOUSEMOVE / WM_LBUTTONDOWN / WM_LBUTTONUP`，Chromium **确实收到并处理**（表现为验证码给出"失败"判定，
   说明是走到了校验逻辑，而不是事件被丢弃）。因此**不需要抢前台焦点**。
4. **失败恢复**：验证失败后 OCR 里出现 `失败`，`refresh_captcha()`（PostMessage 点 "C"）可换新挑战并继续。
5. **卡住状态恢复**：`Bash` 早期一次 PostMessage 拖动后，控件曾停在"蓝色进度条 + 把手跟随"的半拖动状态；
   `track_has_progress()` + `release_stuck_drag()` + 刷新可以恢复（已在 live 跑通）。

## 3. 关键实测结论（很重要，别再重复踩）

### 3.1 抓帧：**必须用 PrintWindow，不要用 WGC 流**

`MuvLuvWindowDriver.capture_client()` 默认优先 WGC 流；当游戏窗口被其它窗口遮挡/失焦时，WGC 助手会
**持续返回同一张旧帧**（实测：后台点击刷新后控件已换图，WGC 流仍返回旧帧；`close_stream()` 后重建流才刷新）。
`capture_printwindow()`（`PrintWindow(PW_RENDERFULLCONTENT)`）会立即反映实时状态，抓一帧约 0.12s。
`captcha_slider.fresh_frame()` 已封装该路径；`run_reroll.py` 主循环的 `capture_client()` 仍走 WGC（既有行为）。

### 3.2 前台 / 焦点：`SetForegroundWindow` 失败

游戏窗口当前不在前台（前台是别的窗口），`SetForegroundWindow(hwnd)` 返回 false（Windows 前台锁），
所以 `click_fg / drag_fg` 这类 SendInput 路径在没有用户配合时**不可靠**（点击会落到别的窗口上）。
后台 PostMessage 路径不受此限制，是本模块默认路径。

### 3.3 拖动映射：鼠标位移 → 把手/进度条 **约 1:1**

实测：按住把手（抓取点 `client (560,445)`，即轨道左缘 +20px），鼠标右移 Δ 后，滑轨蓝色填充右缘 =
`track_x0 + Δ + ~18`，与 Δ 一致（偏差 ≤1px）。也就是"鼠标位移 = 拼图块左缘位移"这个假设在**把手层面**成立。

### 3.4 但"拼图块视觉位置"仍存在 ~9–20px 不确定

同样按住拖到 Δ=92/102 时，把拼图块的渲染位置和缺口位置对齐，仍会出现"差 9~20px"的现象。目前**没有定论**，
候选原因（按可能性排序）：

1. 拖动时拼图块被**放大/带描边重绘**（实测绘制宽度从 44 变成 ~48），导致"左缘"定义漂移；
2. 缺口识别给出的 `dx` 与"拼图块内容原点"不是同一基准（缺口是把原图**加白蒙版**，蒙版边缘比描边内缩 2–6px）；
3. 拖动事件序列被风控降权（1px 步进、8–10ms 间隔、无加减速），校验时不采用我们的落点；
4. 验证是"松手瞬间的位置"判定，而我们的松手时机/停顿不像人类。

已做的对照实验（每次都会消耗一张验证码，请节约）：

- 直接拖 `dx`（92 / 106 / 141 / 76）→ 全部 `失败`；
- 拖到 `dx` 后停 0.08/0.25/0.5/0.9s 再松手 → 仍 `失败`（且 4 张帧完全一致，说明**不存在视觉追赶动画**，落点就是最终落点）；
- 视觉伺服扫描（见下）在 `delta = H-24 … H+12` 上取"缺口区域变化分数"：
  `70→25.3, 78→45.2, 86→71.7, 90→78.0, 94→80.0, 98→83.3, 102→85.0, 106→81.4`，
  曲线是**单调上升到 102 后回落**，峰值出现在 `H+8`；在 102 松手仍 `失败`。

> 这条曲线是本阶段最有价值的线索：它说明"缺口区域变化分数"可以作为**覆盖度**信号（峰=最接近覆盖），
> 但峰值位置 `H+8` 仍不是判定通过的位置——要么峰值采样不够细（4px 步进），要么信号不是判定量。

## 4. 卡点（当前未解决）

1. **一次未通过**：累计 5 次真实拖动（`dx`=76/92/102/106/141）全部 `失败`。
2. **无法确定通过容差**：不知道判定是 ±2px 还是 ±5px，也不知道判定的是"拼图内容"还是"描边/形状"。
3. **风控未知**：连续失败可能触发"验证失败次数"限制（游戏侧/站点侧），目前未见锁定，但不宜高频刷。

## 5. 下一步建议（按性价比排序）

1. **拿一次人工成功的对照数据**（最省时间）：
   手动拖一次直到"验证成功"，同时用 `capture_slider` 的 `fresh_frame` + `diagnose_frame` 记录成功帧
   （成功帧里缺口被拼图覆盖，可用它反推"容差"和"判定基准"）。这一步需要人配合约 5 秒。
2. **把拖动轨迹做成人类轨迹**再试：总时长 0.6–1.0s、前快后慢（已实现 `_human_offsets`）、
   加 1–2 次中停与 1px 反向微调、松手前停 120–200ms。当前 `drag_handle` 已有 easing/抖动，但步长仍是 1px/8–10ms，偏机械。
3. **补一个与内容匹配无关的第二信号**做交叉验证：
   - 差分法：拼图块是画面里唯一移动物体，`|frame_now - frame_idle|` 的右侧团块左缘即拼图块位置（已写探针 `probe/_probe_diffbbox.py`，可扩展）；
   - 白色描边形状匹配：拼图块与缺口都有 2px 白描边，用 `lum≥240 & sat≤22` 的竖向外扩段定位"形状左缘"，
     对齐两个形状（能同时避开"加白蒙版内缩"的基准问题）。
4. 用第 2/3 步把"落点误差"压到 ≤2px 后，再做 3–5 次 `solve` 实验统计成功率；
   若仍失败，改试 `--fg`（SendInput）确认是否为"合成消息被风控"。
5. 打通后**再把 `solve_slider_captcha` 接进 `run_reroll.py`**（见 §6，目前尚未接入）。

## 6. 尚未做的集成（明确 TODO）

`run_reroll.py:266 check_captcha_gate()` 仍是"等人手动拖 + 响铃 + 自动点登入"。建议改法：

```python
# 在 view != "verified" 分支里，先自动解，失败再退化为原手动等待
from captcha_slider import solve_slider_captcha
outcome = solve_slider_captcha(drv, max_attempts=3, frame_dir=frame_path.parent, ledger=ledger)
ledger.append("captcha_auto_solve", outcome)
if not outcome.get("solved"):
    ... 原手动等待逻辑（打印提示 + 响铃 + 轮询）
```

注意同步改两处：

- gate 内部的 `img, _ = drv.capture_client()`（`run_reroll.py:311`）建议改成 `drv.capture_client(prefer_wgc=False)`，
  否则校验会看到旧帧（§3.1）；
- `is_reusable_fresh_window()`（`run_reroll.py:415`）会命中"图像验证"文案，行为不变，无需改。

## 7. 已知遗留问题（非本次引入）

- `muvluv_driver.py:971/981` 的 `__main__` 调用 `drv.capture_client(args.out, require_fresh=True)`，
  但 `capture_client` 只有 `prefer_wgc` 参数 → `python muvluv_driver.py capture|ocr` 会 `TypeError`。
  一行修复：把 `require_fresh=True` 改成 `prefer_wgc=True`。**本次未改**，留待确认。
- `captcha_slider.py` 里 `HoleGuess` 用了 `slots=True`，取字段请用 `dataclasses.asdict()`，不要 `.__dict__`（已修）。

## 8. 环境事实与沙箱注意事项

| 项 | 值 |
| --- | --- |
| OCR 服务 | `http://127.0.0.1:18082/ocr`（RapidOCR）；健康检查 `/health` |
| VLM 服务 | `http://127.0.0.1:18080/v1/chat/completions` |
| WGC 助手 | `native\wgc-capture\WgcCapture.exe` |
| 游戏客户端 | 1280x720 固定窗口；DWM 矩形 `(24,52,1306,804)`；client 原点 `(25,83)` |
| WebView 子窗口 | `Chrome_RenderWidgetHostHWND` hwnd `3938916`（后台 Input 目标） |

**沙箱限制（必须知道）**：部分受限会话启用 `workspace-write` 文件策略时，子进程（python/pwsh）写工作区可能被拒绝（`Permission denied`），可使用 `%TEMP%` 写入临时探针图。
因此：

- 探针/证据帧一律写到 `$env:TEMP\mlgg-probe`、`$env:TEMP\mlgg-live`；
- 改工作区文件用 harness 的 `write` / `edit` 工具（可用）；
- 如果之后要**直接跑** `run_reroll.py`（它会往 `runs/` 写帧），需要用 `danger-full-access` 授权重跑同一条命令，
  否则会在写盘时报错。这一点在正式验证整轮 reroll 前必须先解决。

## 9. 本次改动的文件

| 文件 | 状态 |
| --- | --- |
| `tmp/muvluv-reroll/captcha_slider.py` | **新增**（模块 + CLI） |
| `tmp/muvluv-reroll/probe/_probe_now.py` 等 `probe/_probe_*.py`、`probe/_crop_widget.py`、`probe/_grid_crop.py`、`probe/_compare_desktop.py`、`probe/_crop2.py`、`probe/_crop_captcha.py`、`probe/_map_captcha.py`、`probe/_analyze_captcha.py`、`probe/_probe_stats.py`、`probe/_probe_match*.py`、`probe/_probe_mapping*.py`、`probe/_probe_sad.py`、`probe/_probe_diffbbox.py`、`probe/_probe_servo.py`、`probe/_probe_cl.py`、`probe/_probe_settle.py`、`probe/_probe_live.py`、`probe/_probe_state.py`、`probe/_probe_pw.py`、`probe/_probe_freshness.py`、`probe/_probe_drag_bg.py`、`probe/_probe_geom*.py`、`probe/_probe_challenges.py`、`probe/_crop_desktop.py`、`probe/_probe_mapping*.py` | **新增**，全部为一次性诊断脚本，可随时删 |
| `tmp/muvluv-reroll/run_reroll.py` | **未改**（集成待做） |
| `tmp/muvluv-reroll/muvluv_driver.py` | **未改**（§7 的 bug 仍在） |

## 10. 复跑最短路径

```powershell
$env:PYTHONPATH = (Get-Location).Path

# 1) 看当前是不是验证码页 / 识别是否正常
python -X utf8 captcha_slider.py solve --dry-run --frame-dir "$env:TEMP\mlgg-live"

# 2) 离线看某帧的识别 overlay（overlay 里把拼图块贴到识别位置，可直接肉眼判断准不准）
python -X utf8 captcha_slider.py diagnose --frame "$env:TEMP\mlgg-live\captcha-attempt-01-start.png" --out "$env:TEMP\mlgg-live"

# 3) 真拖
python -X utf8 captcha_slider.py solve --attempts 3 --frame-dir "$env:TEMP\mlgg-live"

# 4) 视觉伺服实验（会在一次拖动里扫描落点，当前用于标定）
python -X utf8 probe\_probe_servo.py
```

## 11. 本阶段证据文件（都在 `%TEMP%\dsh-yGtTdr\mlgg-probe`、`%TEMP%\dsh-yGtTdr\mlgg-live`）

- `chal-0..3-full.png`：四张新挑战整帧（用于离线回归 `diagnose`）
- `chal-*-overlay.png`、`diag-settle0/settle-0-overlay.png`：识别位置可视化
- `settle-0.png` / `settle-500ms.png`、`cl-0/1/2.png`、`servo-d*.png`：拖动过程帧
- desktop 截图 `desktop.png` / `desktop2.png`：用于确认"抓帧是否实时"（与实时画面一致）
- `mlgg-live/captcha-attempt-01..02-*.png`：`solve` 的证据帧（注意：当前 `solve` 只保存了"开始/结束"，未保存实际用于求解的那一帧，接手时建议补 `save(img, f"...-solve.png")`）

---

# 附录 A（2026-11-26 09:30，重要更正：判定凭据 + 换算系数）

上一版文档把"验证通过"判断成**文字提示（验证成功）**，这是错的，直接导致所有成功被误判为"无判定/半完成"。
本次已用真机证据更正，并完成生产接入。

## A1. 真正的通过标志：`登入` 按钮底色

- 未通过：`#BDBDBD`（灰，等于 189,189,189）
- 已通过：`#D65F9F` 玫红（实测 214,95,159）
- `请先通过验证` 这行字**通过后仍然在**，不要再拿它当失败判据；全程不会出现"验证成功"字样。
- 复用实现：`run_reroll.guest_submit_fill()`；`captcha_slider.submit_fill()` 为同规则副本（避免循环 import）。

历史帧重判结果（`probe/_rejudge_frames.py`）：
- `runs/_manual5`：用户手拖那次 **frame-13 起就是 PINK** —— 也就是**人工那次本来就是成功的**，之前被误记为"没判定"。
- `runs/_solve_once`（拼图落点误差 1px 的自动拖）：poll-00 起 PINK —— **自动那次也早已通过**。
- `runs/_up_check`、`runs/_burst`、`runs/_up_targets`、`runs/_variants`(C/D)：同样都是 PINK。

## A2. 拼图位移 ≠ 鼠标位移（换算系数 ≈ 0.87）

实测（1.25 倍版面）：鼠标走 148 px，拼图只走 129 px → 0.872。
闭环式（已写进 `captcha_slider.piece_to_mouse_dx`）：

    gain = (photo_w - piece_w) / (track_w - 0.4545 * piece_w)

1.25 倍下 = (250-55)/(250-25) = 0.867；1.0 倍下 = (200-44)/(200-20) = 0.867。
`drag_handle` 的 dx 必须传**鼠标位移**，即 `dx_mouse = dx_piece / gain`。

## A3. 版面与缩放的尺度无关化（已落地）

- `scale = track_w / 200`（当前实测 track 250 → 1.25）
- `piece = 44 * scale`（当前 55）
- `handle = (track_x0 + 20*scale, track 中线)`（当前 (805, 501)）
- `find_slider_widget` 的搜索区间放宽到 `TRACK_SEARCH_ROWS=(300,645)`、`TRACK_MAX_W=340`，
  否则 1.25 倍下 track（y 477..527）会被 520 的旧上限截断、整块被 `below` 判定否掉。

## A4. 本次改动清单

- `captcha_slider.py`
  - `widget_scale / piece_size / piece_to_mouse_dx` 新增；`find_slider_widget` 的 handle 随 scale；
    `locate_hole` 的拼图尺寸随 scale。
  - `submit_button / submit_fill` 新增；`wait_for_captcha_result` 改为**轮询按钮底色**（enabled=pink 即通过）。
  - `solve_slider_captcha`：dx 换算成鼠标位移；`confidence=weak 且 resid>40` 时**不拖、直接刷新换题**
    （实测 resid 44.6/41.1 的两个弱拟合都失败，resid 17.9 的强拟合一次就过）。
- `muvluv_driver.py`：`find_pid` 跳过 `cntThreads==0` 的僵尸进程（被 kill 掉旧客户端后，
  僵尸会一直"占位"，导致 attach 报 "no UnityWndClass window"）。
- `run_reroll.py`：新增 `try_auto_captcha()`；`check_captcha_gate` 在 `view=challenge`
  （= 有"向右滑动"提示的新题）时先自动过滑块（最多 2 次），失败才响铃转人工。

## A5. 端到端实测（2026-11-26 09:23）

`probe/_gate_e2e.py`（先点返回→访客登入拿到未通过的新题，再走生产 gate）：

    gate view: challenge
    缺口 dx=126(拼图) confidence=strong resid=23.23
    换算鼠标位移 145px
    拖动 145px -> verified (登入按钮 enabled)     # 第 1 次就过
    自动过滑块：通过，继续点【登入】
    已点击【登入】 → 已识别游戏画面，继续运行。
    gate returned True after 13.1s

## A6. 环境避坑（本次踩到的）

1. **注入式真实鼠标（SendInput）在这套游戏窗口里被吞掉**：连"刷新图片"按钮都点不动，
   而 PostMessage 消息注入正常。结论：只用消息注入，别再折腾 SendInput / 前台。
2. **"Erolabs SDK" 幽灵窗口会累积**：每改一次窗口尺寸，WebView2 就多挂一个顶层
   `Chrome_WidgetWin_1(Erolabs SDK)`（本次堆到 13 个 + 32 个 msedgewebview2 进程）。
   后果是页面点击/导航失灵（表现为"卡住"）。解法：**重启客户端**（会一并清干净），
   本次重启后 SDK 窗口归 0，贴的点击一次就生效。
3. 屏幕分辨率本身没被改过（2560x1440）；变的是游戏窗口客户区 1232x696 + 页面 1.25 倍排版。
4. 拖完后**不要**再拿"照片左缘"当拼图模板定位缺口（块已移走，会给出噪声值）；模板必须在 idle 帧取。
