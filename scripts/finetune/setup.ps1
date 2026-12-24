# One-time setup: a separate venv for training (Unsloth + CUDA PyTorch), away from Loji's own.
# Usage (repo root):  .\scripts\finetune\setup.ps1 [-WorkDir D:\finetune-work]
param([string]$WorkDir = (Join-Path $PSScriptRoot "..\..\finetune-work"))
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$WorkDir = (Resolve-Path $WorkDir).Path
$loji = Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe"
if (-not (Test-Path $loji)) { throw "Loji's .venv is missing. Do the README setup first." }

$free = [math]::Round((Get-Item $WorkDir).PSDrive.Free / 1GB)
Write-Host "$free GB free on $((Get-Item $WorkDir).PSDrive.Name):, about 75 GB needed."
if ($free -lt 75) { Write-Warning "Not enough space for the whole run. Use -WorkDir on another drive." }

# uv downloads Python 3.12 by itself and picks the PyTorch build that matches the GPU driver.
& $loji -m pip install -q -U uv
if ($LASTEXITCODE) { throw "could not install uv" }
$venv = Join-Path $WorkDir ".venv-train"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) { & $loji -m uv venv $venv --python 3.12; if ($LASTEXITCODE) { throw "venv failed" } }
& $loji -m uv pip install --python $py torchao
if ($LASTEXITCODE) { throw "torchao install failed" }
& $loji -m uv pip install --python $py unsloth --torch-backend=auto
if ($LASTEXITCODE) { throw "unsloth install failed" }

& $py -c "import torch, importlib.metadata as m; assert torch.cuda.is_available(), 'no CUDA'; p=torch.cuda.get_device_properties(0); print('torch', torch.__version__, '|', p.name, round(p.total_memory/2**30,1), 'GB | unsloth', m.version('unsloth'))"
if ($LASTEXITCODE) { throw "PyTorch cannot see the GPU. Update the NVIDIA driver, delete $venv and run this again." }
Write-Host "`nReady. Next: .\scripts\finetune\train.ps1 -Smoke" -ForegroundColor Green
