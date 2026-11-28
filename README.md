# 《Muv-Luv 少女庭园》(Muv-Luv Girls Garden X) 全自动刷初始脚本

基于 **Windows Graphics Capture (WGC) 实时抓帧 + RapidOCR 识别 + OpenCV 几何视觉状态机 + OpenAI 兼容 VLM 兜底** 的《Muv-Luv 少女庭园》桌面端无人值守全自动刷初始工具。本仓库独立运行，已内置原生 WGC 截图助手（`native/wgc-capture/WgcCapture.exe`），不依赖外部宿主工程。

---

## 核心能力

- **实时双通道截图与拟人输入**：默认优先 `WgcCapture.exe` 持久化流式抓取 DWM 合成画面（包含内嵌 WebView 弹窗），失败自动回退 `PrintWindow`；支持拟人滑块轨迹与后台/前台精准点击、拖拽。
- **自动拼图滑块求解 (`captcha_slider.py`)**：边缘残差线性拟合定位缺口，结合粉色【登入】按钮底色完成态校验，支持失败自动刷新重解。
- **序章难点全自动攻坚 (`run_reroll.py`)**：
  - 按配置自动清空并覆写指挥官生日并二次校验提交；
  - 序章 `0-1 ~ 0-8` 自动展开菜单开启 `Ctrl` 快进与 `SKIP`，自动应对选项分支与实战托管；
  - 针对 `0-5` 编队界面自动规避 `★EVENT` 角标，闭环执行 `480ms` 长按 + 相对位移拖拽前后卫换位；
  - 青色高饱和连通域秒识别三选一招募档案夹；
  - 自动处理登录奖励、5 页活动轮播、Tweety 弹窗及 40 抽《心愿单》解锁强制引导。
- **礼盒全领与余钻榨干**：先领「礼物」再切「全服共享礼物」双页签全领；常驻池自动循环十连，不足十连时自动切换单抽把余钻榨干。
- **Fail-Closed 双证据 SSR 核验 (`target_matcher.py`)**：返回大厅进入 `< 学员列表`（确保 `好感度 OFF`）并逐一点进 `< 学员详情` 核对 `SSR` 稀有度铭牌与角色全名，防混淆误判；未达标自动离线清理访客登录态重开下一轮，达标后自动备份存档凭据与证据截图并安全停机保号。

---

## 环境依赖

- **系统**：Windows 10 / 11（需支持 Windows Graphics Capture）
- **Python**：3.10+
  ```powershell
  pip install pillow numpy opencv-python
  ```
- **视觉服务**：
  - **OCR 服务**：默认 `http://127.0.0.1:18082`（RapidOCR HTTP 接口，需返回 `/health` 与 `/ocr`）
  - **VLM 服务**（可选但推荐，用于长尾未知弹窗兜底）：任意 OpenAI 兼容 `/v1/chat/completions` 多模态服务（默认 `http://127.0.0.1:18080/v1`，支持 `vlm.model: "auto"` 自动发现模型并自适应移除不兼容的扩展参数）
- **原生截图助手（已内置）**：`native/wgc-capture/WgcCapture.exe`（Rust 源码位于 `native/wgc-capture/helper-rs`，如需重编译可执行 `native/wgc-capture/build-wgc-capture.ps1`）。

---

## 配置与启动

### 1. 修改配置文件 `reroll-config.json`

```json
{
  "game": {
    "exePath": "D:\\软件\\游戏相关\\1124_0_1_MuvLuvGirlsGardenX\\muv_luv_girlsgardenx_cl.exe"
  },
  "ocr": {
    "baseUrl": "http://127.0.0.1:18082"
  },
  "vlm": {
    "baseUrl": "http://127.0.0.1:18080/v1",
    "model": "local",
    "apiKey": ""
  },
  "birthday": {
    "month": 6,
    "day": 7
  },
  "gacha": {
    "requiredTargetCount": 2,
    "targetCharacters": [
      "尤莉亚·巴恩斯",
      "榊野希罗",
      "多萝西娅·柯克兰",
      "埃维·莱纳哈特",
      "蕾拉·詹金斯",
      "菲·德雷泽",
      "莉迪亚·埃尔德里奇"
    ]
  },
  "runner": {
    "maxRounds": 50,
    "idleGuardMs": 1800
  }
}
```

- `targetCharacters` 支持直接写角色全名，也支持 `"主名称|别名1|别名2"` 语法。
- `requiredTargetCount` 控制一轮内至少命中几名**不同**目标 SSR 后停机保号（须介于 `1` 与目标角色数之间）。

### 2. 通过 PowerShell 启动

```powershell
# 方式 1：读取 reroll-config.json 直接启动
.\Start-MuvLuvReroll.ps1

# 方式 2：启动时临时覆盖游戏路径、生日与目标角色/数量
.\Start-MuvLuvReroll.ps1 -GameExe "E:\Games\MuvLuv\muv_luv_girlsgardenx_cl.exe" -Birthday "8月15日" -TargetCharacters "鸣泷七彩","菲·德雷泽" -RequiredTargetCount 1

# 方式 3：接续当前已开启窗口并指定外部 VLM/OCR 地址
.\Start-MuvLuvReroll.ps1 -KeepCurrentFirst -OcrUrl "http://127.0.0.1:18082" -VlmUrl "http://127.0.0.1:18080/v1" -VlmModel "auto"
```

---

## 目录结构

| 路径 | 用途 |
| --- | --- |
| `Start-MuvLuvReroll.ps1` | Windows 一键启动包装脚本（透传参数覆盖 JSON 配置） |
| `reroll-config.json` | 默认运行时配置文件（游戏路径 / OCR / VLM / 生日 / 目标名单与数量） |
| `run_reroll.py` | 主状态机与多轮闭环调度入口 |
| `muvluv_driver.py` | 窗口附着、WGC 流抓帧、OCR/VLM 客户端、注册表与静音初始化 |
| `captcha_slider.py` | 滑动拼图缺口识别与拖动求解模块 |
| `target_matcher.py` | 目标角色别名表、文本匹配与双证据毕业判定引擎 |
| `native/wgc-capture/` | Windows Graphics Capture 原生抓取助手源码及预编译二进制 |
| `captcha_lab/` | 滑块算法离线基准测试、稳定性压测与复验文档 |
| `test_target_matcher.py` | 配置解析、URL 归一化与目标角色匹配单元测试 |

---

## 运行单元测试

```powershell
python -X utf8 -m unittest test_target_matcher.py
python -X utf8 run_reroll.py --help
```
