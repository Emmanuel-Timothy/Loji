# Merged safetensors -> F16 GGUF -> Q4_K_M GGUF -> Ollama model "loji-heretic".
# Usage:  .\scripts\heretic\to-ollama.ps1 [-WorkDir D:\heretic-work] [-Name loji-heretic] [-Quant Q4_K_M]
param(
    [string]$WorkDir = (Join-Path $PSScriptRoot "..\..\heretic-work"),
    [string]$Name = "loji-heretic",
    [string]$Quant = "Q4_K_M",
    [string]$TemplateFrom = "qwen3:8b"     # copy chat template/params from this Ollama model
)
$ErrorActionPreference = "Stop"
$WorkDir = (Resolve-Path $WorkDir).Path
$merged = Join-Path $WorkDir "merged"
if (-not (Test-Path (Join-Path $merged "config.json"))) { throw "No merged model at $merged. Run merge_lora.py first." }

# 1) llama.cpp converter (source) in its own venv, so it can't disturb Heretic's torch.
$lcpp = Join-Path $WorkDir "llama.cpp"
if (-not (Test-Path $lcpp)) { git clone --depth 1 https://github.com/ggml-org/llama.cpp $lcpp }
$cvenv = Join-Path $WorkDir ".venv-convert"
if (-not (Test-Path $cvenv)) {
    py -3.12 -m venv $cvenv; if ($LASTEXITCODE) { python -m venv $cvenv }
    & (Join-Path $cvenv "Scripts\python.exe") -m pip install -U pip
    & (Join-Path $cvenv "Scripts\python.exe") -m pip install -r (Join-Path $lcpp "requirements\requirements-convert_hf_to_gguf.txt")
}

# 2) llama-quantize.exe from the latest llama.cpp Windows CPU release.
$bin = Join-Path $WorkDir "llama-bin"
$quantExe = Get-ChildItem $bin -Recurse -Filter llama-quantize.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $quantExe) {
    $rel = Invoke-RestMethod https://api.github.com/repos/ggml-org/llama.cpp/releases/latest
    $asset = $rel.assets | Where-Object { $_.name -match "bin-win-cpu-x64\.zip$" } | Select-Object -First 1
    if (-not $asset) { throw "No Windows CPU build in release $($rel.tag_name); download llama-quantize.exe manually into $bin." }
    $zip = Join-Path $WorkDir $asset.name
    Invoke-WebRequest $asset.browser_download_url -OutFile $zip
    Expand-Archive $zip -DestinationPath $bin -Force
    $quantExe = Get-ChildItem $bin -Recurse -Filter llama-quantize.exe | Select-Object -First 1
}

# 3) Convert and quantize.
$f16 = Join-Path $WorkDir "$Name-F16.gguf"
$q = Join-Path $WorkDir "$Name-$Quant.gguf"
if (-not (Test-Path $f16)) {
    & (Join-Path $cvenv "Scripts\python.exe") (Join-Path $lcpp "convert_hf_to_gguf.py") $merged --outtype f16 --outfile $f16
    if ($LASTEXITCODE) { throw "convert_hf_to_gguf failed" }
}
& $quantExe.FullName $f16 $q $Quant
if ($LASTEXITCODE) { throw "llama-quantize failed" }

# 4) Modelfile: same template/parameters as stock qwen3:8b (tools + thinking keep working).
$mf = Join-Path $WorkDir "Modelfile.$Name"
$lines = ollama show $TemplateFrom --modelfile | Where-Object { $_ -notmatch '^FROM ' }
[IO.File]::WriteAllLines($mf, [string[]](@("FROM $q") + $lines))   # UTF-8, no BOM
ollama create $Name -f $mf
if ($LASTEXITCODE) { throw "ollama create failed" }

Write-Host "`nCreated Ollama model '$Name' from $q" -ForegroundColor Green
Write-Host "Test it:  python -m evals.refusal_test --model $Name"
Write-Host "Delete $f16 and $merged when happy (~33 GB)."
