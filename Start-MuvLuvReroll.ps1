<#
.SYNOPSIS
  《Muv-Luv 少女庭园》自动刷初始启动脚本（支持通过 reroll-config.json 或命令行参数自定义配置）。

.DESCRIPTION
  默认自动读取同目录下的 reroll-config.json 中的：
    - game.exePath            游戏主程序 exe 路径
    - ocr.baseUrl             OCR 服务地址
    - vlm.baseUrl / model / apiKey  VLM OpenAI 兼容端点、模型名与密钥
    - birthday.month / day    固定填写的指挥官生日
    - gacha.targetCharacters  需要识别并保留的目标 SSR 角色名列表
    - gacha.requiredTargetCount  一轮内需命中的不同目标角色最少个数
    - runner.maxRounds / idleGuardMs  最大轮数与键鼠避让等待时间

.EXAMPLE
  # 方式 1：直接修改 reroll-config.json 后无参启动
  .\Start-MuvLuvReroll.ps1

.EXAMPLE
  # 方式 2：启动时临时覆盖生日、目标角色与数量
  .\Start-MuvLuvReroll.ps1 -Birthday "8月15日" -TargetCharacters "鸣泷七彩","菲·德雷泽" -RequiredTargetCount 1

.EXAMPLE
  # 方式 3：接续当前已开启窗口并指定外部 VLM/OCR 地址
  .\Start-MuvLuvReroll.ps1 -KeepCurrentFirst -OcrUrl "http://127.0.0.1:18082" -VlmUrl "http://127.0.0.1:18080/v1" -VlmModel "auto"
#>
param(
  [string] $ConfigPath,
  [string] $GameExe,
  [string] $OcrUrl,
  [string] $VlmUrl,
  [string] $VlmModel,
  [string] $VlmApiKey,
  [string] $Birthday,
  [int] $BirthdayMonth,
  [int] $BirthdayDay,
  [string[]] $TargetCharacters,
  [Alias('TargetCount')]
  [int] $RequiredTargetCount,
  [int] $MaxRounds,
  [int] $IdleGuardMs,
  [switch] $KeepCurrentFirst,
  [switch] $ForceResetFirst
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$runnerPath = Join-Path $scriptDir 'run_reroll.py'
$defaultConfigPath = Join-Path $scriptDir 'reroll-config.json'

$pyArgs = @(
  '-X', 'utf8',
  $runnerPath
)

if ($PSBoundParameters.ContainsKey('ConfigPath')) {
  $pyArgs += @('--config', $ConfigPath)
} elseif (Test-Path $defaultConfigPath) {
  $pyArgs += @('--config', $defaultConfigPath)
}

if ($PSBoundParameters.ContainsKey('GameExe')) {
  $pyArgs += @('--game-exe', $GameExe)
}
if ($PSBoundParameters.ContainsKey('OcrUrl')) {
  $pyArgs += @('--ocr-url', $OcrUrl)
}
if ($PSBoundParameters.ContainsKey('VlmUrl')) {
  $pyArgs += @('--vlm-url', $VlmUrl)
}
if ($PSBoundParameters.ContainsKey('VlmModel')) {
  $pyArgs += @('--vlm-model', $VlmModel)
}
if ($PSBoundParameters.ContainsKey('VlmApiKey')) {
  $pyArgs += @('--vlm-api-key', $VlmApiKey)
}
if ($PSBoundParameters.ContainsKey('Birthday')) {
  $pyArgs += @('--birthday', $Birthday)
}
if ($PSBoundParameters.ContainsKey('BirthdayMonth')) {
  $pyArgs += @('--birthday-month', "$BirthdayMonth")
}
if ($PSBoundParameters.ContainsKey('BirthdayDay')) {
  $pyArgs += @('--birthday-day', "$BirthdayDay")
}
if ($PSBoundParameters.ContainsKey('TargetCharacters') -and $TargetCharacters.Count -gt 0) {
  $pyArgs += '--target-characters'
  $pyArgs += $TargetCharacters
}
if ($PSBoundParameters.ContainsKey('RequiredTargetCount')) {
  $pyArgs += @('--required-target-count', "$RequiredTargetCount")
}
if ($PSBoundParameters.ContainsKey('MaxRounds')) {
  $pyArgs += @('--max-rounds', "$MaxRounds")
}
if ($PSBoundParameters.ContainsKey('IdleGuardMs')) {
  $pyArgs += @('--idle-guard-ms', "$IdleGuardMs")
}
if ($KeepCurrentFirst) {
  $pyArgs += '--keep-current-first'
}
if ($ForceResetFirst) {
  $pyArgs += '--force-reset-first'
}

Write-Host "Starting Muv-Luv Girls Garden automated reroll (reroll-config.json + CLI overrides)..." -ForegroundColor Cyan
& python @pyArgs
