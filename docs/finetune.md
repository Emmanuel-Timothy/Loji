# Fine-tune Loji (M7)

Trains a small adapter on top of Qwen3 8B, merges it, and makes an Ollama model called `loji`.
Stock `qwen3:8b` stays installed, so switching back is one line in `config.yaml`.

**Needs:** 12 GB VRAM, about 75 GB free disk (use `-WorkDir D:\finetune-work` on every script for another drive),
the dataset in `data\training\src`. Close games, and stop Loji and Ollama chats while it trains.

```powershell
.\scripts\finetune\setup.ps1           # once: training venv
.\scripts\finetune\train.ps1 -Smoke    # 3 steps: downloads the 4-bit model, prints peak VRAM
.\scripts\finetune\train.ps1           # full run, 3 epochs. Interrupted? add -Resume
.\scripts\finetune\to-ollama.ps1       # merge (downloads full weights, ~16 GB), quantize, create "loji"
```

If PowerShell blocks the scripts: `Set-ExecutionPolicy -Scope Process RemoteSigned`.

## Did it work?
```powershell
.\.venv\Scripts\python.exe -m evals.voice_test --models qwen3:8b loji
.\.venv\Scripts\python.exe -m evals.refusal_test --model loji
.\.venv\Scripts\python.exe -m evals.personality_test
```
`personality_test` uses the model in `config.yaml`, so run it once before and once after switching.
Switch only if all of these hold:
- the side-by-side replies sound more like Loji than stock does
- emotion tags and languages are no worse than stock
- persona mode still answers the in-scope questions and refuses 8/8 out-of-scope ones

Then set `model.name: loji` in `config.yaml`, restart Loji, and check `ollama ps` shows 100% GPU.

Chat with tools on goes through Hermes, which uses its own tag (`qwen3-loji-agent`), so point that at the new model too:
```powershell
"FROM loji`nPARAMETER num_ctx 16384" | Out-File -Encoding ascii "$env:TEMP\Modelfile"
ollama create qwen3-loji-agent -f "$env:TEMP\Modelfile"
```
Then ask her for the PC status and a web search. The dataset has no tool calls in it, so check that she still makes them.
To go back, run the same with `FROM qwen3:8b` and set `model.name: qwen3:8b`.

## If something is off
| Symptom | Try |
|---|---|
| Out of memory | close other GPU apps, then `train.ps1 -MaxLength 2048` (skips the longest examples; below about 1500 most are skipped, because the system prompt alone is long) |
| Validation loss rises after epoch 1 | normal with a small dataset: the best epoch is what gets saved |
| Repeats dataset lines word for word | `train.ps1 -Epochs 2`, or add more varied rows |
| Barely changed | add rows first; then `-Epochs 4` |

After it works you can delete `merged`, `loji-F16.gguf` and `hf` in the work folder (about 40 GB). Keep `adapter`.

`training/train.py` renders text the way Ollama's qwen3 template does with `think: false`.
If you turn thinking on in `config.yaml`, the fine-tuned model has not been trained for that.
Hermes does think a little (`reasoning_effort low`), so judge her voice with tools on as well.
