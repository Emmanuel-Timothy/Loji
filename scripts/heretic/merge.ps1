# Merge the saved Heretic adapter into full-precision Qwen3-8B (GPU + RAM split).
# Usage:  .\scripts\heretic\merge.ps1 [-WorkDir D:\heretic-work] [-CpuOnly]
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\heretic-work"),
    [switch]$CpuOnly
)
$ErrorActionPreference = "Stop"
$WorkDir = (Resolve-Path $WorkDir).Path
$py = Join-Path $WorkDir ".venv-heretic\Scripts\python.exe"
try { ollama stop qwen3:8b | Out-Null } catch { }
$env:HF_HOME = Join-Path $WorkDir "hf"   # reuse the download from run-heretic.ps1
$extra = @(); if ($CpuOnly) { $extra += "--cpu-only" }
& $py (Join-Path $PSScriptRoot "merge_lora.py") --adapter (Join-Path $WorkDir "adapter") --out (Join-Path $WorkDir "merged") @extra
if ($LASTEXITCODE) { throw "merge failed" }
Write-Host "Next: .\scripts\heretic\to-ollama.ps1" -ForegroundColor Green
