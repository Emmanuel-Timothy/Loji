# One-time setup: a separate venv for Heretic (heavy deps, AGPL tool; kept out of Loji's venv).
# Usage (from the repo root):  .\scripts\heretic\setup-heretic.ps1 [-WorkDir D:\heretic-work] [-TorchIndex cu128]
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\heretic-work"),
    # CUDA build of PyTorch. Check https://pytorch.org/get-started/locally/ for the current one.
    [string]$TorchIndex = "cu128"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$WorkDir = (Resolve-Path $WorkDir).Path
$venv = Join-Path $WorkDir ".venv-heretic"

if (-not (Test-Path $venv)) { py -3.12 -m venv $venv; if ($LASTEXITCODE) { python -m venv $venv } }
$py = Join-Path $venv "Scripts\python.exe"

& $py -m pip install -U pip
& $py -m pip install torch torchvision --index-url "https://download.pytorch.org/whl/$TorchIndex"
& $py -m pip install -U heretic-llm
& $py -c "import torch, importlib.metadata as m; assert torch.cuda.is_available(), 'CUDA not available: wrong torch build'; p=torch.cuda.get_device_properties(0); print('torch', torch.__version__, '|', p.name, round(p.total_memory/2**30,1), 'GB | heretic', m.version('heretic-llm'))"
if ($LASTEXITCODE) { throw "PyTorch cannot see the GPU. Re-run with another -TorchIndex (e.g. cu126 or cu130)." }
Write-Host "`nReady. Next: .\scripts\heretic\run-heretic.ps1" -ForegroundColor Green
