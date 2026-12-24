# Checks and builds the dataset, then trains the LoRA adapter.
# Usage:  .\scripts\finetune\train.ps1 -Smoke     # 3 steps, to see that it fits
#         .\scripts\finetune\train.ps1            # full run
#         .\scripts\finetune\train.ps1 -Resume    # continue after an interruption
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\finetune-work"),
    [double]$Epochs = 3,
    [int]$MaxLength = 2048,     # longer examples are skipped
    [switch]$Smoke,
    [switch]$Resume
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$WorkDir = (Resolve-Path $WorkDir).Path
$py = Join-Path $WorkDir ".venv-train\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run setup.ps1 first." }
$env:PYTHONUTF8 = "1"
$env:HF_HOME = Join-Path $WorkDir "hf"

Push-Location $root
try {
    # Rebuild so the training text always has the current persona prompt.
    & .\.venv\Scripts\python.exe -m training.build
    if ($LASTEXITCODE) { throw "dataset check failed" }

    # Free the GPU: Ollama keeps the model loaded.
    try { ollama stop qwen3:8b | Out-Null } catch { }

    $extra = @("--out", $WorkDir, "--epochs", $Epochs.ToString([Globalization.CultureInfo]::InvariantCulture),
               "--max-length", $MaxLength)
    if ($Smoke) { $extra += @("--max-steps", "3") }
    if ($Resume) { $extra += "--resume" }
    & $py -m training.train @extra
    if ($LASTEXITCODE) { throw "training failed" }
} finally { Pop-Location }
if (-not $Smoke) { Write-Host "`nNext: .\scripts\finetune\to-ollama.ps1" -ForegroundColor Green }
