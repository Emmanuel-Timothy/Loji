# Runs Heretic on Qwen/Qwen3-8B (the model behind Ollama's qwen3:8b).
# Takes hours; it checkpoints, so Ctrl+C and re-run continues.
# Usage:  .\scripts\heretic\run-heretic.ps1 [-WorkDir D:\heretic-work] [-Model Qwen/Qwen3-8B]
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\heretic-work"),
    [string]$Model = "Qwen/Qwen3-8B"
)
$ErrorActionPreference = "Stop"
$WorkDir = (Resolve-Path $WorkDir).Path
$heretic = Join-Path $WorkDir ".venv-heretic\Scripts\heretic.exe"
if (-not (Test-Path $heretic)) { throw "Run setup-heretic.ps1 first." }

# Free the GPU: Ollama keeps qwen3:8b loaded (~5.6 GB).
try { ollama stop qwen3:8b | Out-Null } catch { }

$env:HF_HOME = Join-Path $WorkDir "hf"              # model download (~16 GB) stays in WorkDir
$env:HERETIC_CONFIG_FILE = (Resolve-Path (Join-Path $PSScriptRoot "config.loji.toml")).Path
$env:PYTHONUTF8 = "1"

Push-Location $WorkDir
try {
    Write-Host "Heretic -> $Model. When it finishes, pick a trial, try 'chat', then 'save' (adapter goes to $WorkDir\adapter)." -ForegroundColor Cyan
    & $heretic --model $Model --save-directory (Join-Path $WorkDir "adapter")
} finally { Pop-Location }
