$ErrorActionPreference = 'Stop'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$crateDir = Join-Path $scriptDir 'helper-rs'
$outputPath = Join-Path $scriptDir 'WgcCapture.exe'
$vsCandidates = @(
  'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat',
  'C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat'
)
$vcvars = $vsCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $vcvars) {
  throw 'Visual Studio Build Tools vcvars64.bat was not found. Install MSVC Build Tools before building WGC helper.'
}

$cmd = "call `"$vcvars`" >nul && cd /d `"$crateDir`" && set RUSTUP_SKIP_SELF_UPDATE=1 && cargo build --release"

cmd.exe /d /s /c $cmd
if ($LASTEXITCODE -ne 0) {
  throw "cargo build failed with exit code $LASTEXITCODE"
}

$built = Join-Path $crateDir 'target\release\airi_wgc_capture.exe'
if (-not (Test-Path -LiteralPath $built)) {
  throw "Expected helper exe was not produced: $built"
}

Copy-Item -LiteralPath $built -Destination $outputPath -Force
Write-Host "WGC helper built: $outputPath"
