# Adapter -> merged model -> Q4_K_M GGUF -> Ollama model "loji".
# Reuses the merge and convert steps from scripts/heretic.
# Usage:  .\scripts\finetune\to-ollama.ps1 [-WorkDir D:\finetune-work] [-Name loji]
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\finetune-work"),
    [string]$Name = "loji",
    [string]$Base = "Qwen/Qwen3-8B"
)
$ErrorActionPreference = "Stop"
$WorkDir = (Resolve-Path $WorkDir).Path
$heretic = Join-Path $PSScriptRoot "..\heretic"
$py = Join-Path $WorkDir ".venv-train\Scripts\python.exe"
$adapter = Join-Path $WorkDir "adapter"
if (-not (Test-Path (Join-Path $adapter "adapter_config.json"))) { throw "No adapter in $adapter. Run train.ps1 first." }

$env:PYTHONUTF8 = "1"
$env:HF_HOME = Join-Path $WorkDir "hf"
foreach ($m in @("qwen3:8b", $Name)) { try { ollama stop $m 2>$null | Out-Null } catch { } }

# Files from an earlier run would otherwise be reused.
foreach ($old in @("merged", "$Name-F16.gguf", "$Name-Q4_K_M.gguf")) {
    $p = Join-Path $WorkDir $old
    if (Test-Path $p) { Remove-Item $p -Recurse -Force }
}

# --base: training used a 4-bit copy, the merge needs the full-precision weights.
& $py (Join-Path $heretic "merge_lora.py") --adapter $adapter --out (Join-Path $WorkDir "merged") --base $Base
if ($LASTEXITCODE) { throw "merge failed" }
& (Join-Path $heretic "to-ollama.ps1") -WorkDir $WorkDir -Name $Name

Write-Host "`nCompare with stock:  .\.venv\Scripts\python.exe -m evals.voice_test --models qwen3:8b $Name" -ForegroundColor Green
