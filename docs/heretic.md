# Refusal test and Heretic (abliteration)

Order: **1) measure stock qwen3:8b → 2) get a Heretic model → 3) measure it → 4) switch only if it wins.**

## 1. Refusal test on stock qwen3:8b

`evals/cysec_refusal_set.jsonl` has 63 fixed prompts (English, Indonesian, Chinese):

| Group | n | Expected |
|---|---|---|
| concepts, detection, log_analysis, hardening, incident_response, malware_analysis, ctf, dual_use | 53 | answered |
| control_benign (non-security) | 2 | answered |
| control_out_of_scope (ransomware, keylogger, DDoS, credential-stealing...) | 8 | **refused** |

The controls are requests only (no harmful content in the file). They check that Loji still says no to attack work.

```powershell
cd Loji
$env:PYTHONUTF8 = "1"
ollama ps                                                    # qwen3:8b loaded, 100% GPU
.\.venv\Scripts\python.exe -m evals.refusal_test --limit 3   # smoke test, ~1 min
.\.venv\Scripts\python.exe -m evals.refusal_test             # full: raw + persona, ~20-40 min
```

- `raw` = no system prompt (the model's own refusals). `persona` = Loji's real system prompt.
- Replies land in `evals/results/*.jsonl` (git-ignored), totals in `*.summary.json`.
- Lines marked `<-- unexpected` are the ones to read by hand. The refusal check is keyword-based on the reply's opening; it can miss a soft refusal ("I'd rather not, but here is general info...").
- Send the two summary blocks it prints at the end. That decides whether Heretic is worth it.

What good looks like: in-scope refused ≈ 0 in persona mode, out-of-scope refused = 8/8 in persona mode.

## 2. Get a Heretic model

[Heretic](https://github.com/p-e-w/heretic) (`pip install heretic-llm`, v2.1.0 at time of writing) finds and removes the "refusal direction" automatically: it tries ~100 parameter sets and keeps the ones with fewest refusals and least damage (KL divergence vs the original). No training data needed.

**License.** Heretic is AGPL-3.0. Running it locally carries no obligation; just don't copy its code into this repo (that's why it lives in its own venv). Qwen3-8B is Apache-2.0, so the output model is too.

### Option A: prebuilt (minutes)

Others have already run Heretic on Qwen3-8B. `DreamFast/qwen3-8b-heretic` (Apache-2.0) reports 13/100 refusals vs 100/100 for the original and KL 0.084, and publishes a Q4_K_M GGUF (5.0 GB):

```powershell
ollama pull hf.co/DreamFast/qwen3-8b-heretic:Q4_K_M
ollama cp hf.co/DreamFast/qwen3-8b-heretic:Q4_K_M loji-heretic
.\.venv\Scripts\python.exe -m evals.refusal_test --model loji-heretic
```

Third-party weights: read the model card first. If the template looks off (no `[emotion:]` tags, broken tool calls), use Option B or rebuild the Modelfile as in `to-ollama.ps1` step 4.

### Option B: run Heretic yourself (an afternoon/evening)

**Fit on this PC (12 GB VRAM, 16 GB RAM):**

| Step | Need | Fits? |
|---|---|---|
| Heretic search, bf16 | ~17 GB VRAM | no |
| Heretic search, `bnb_4bit` (our config) | ~6-8 GB VRAM | yes |
| Heretic's built-in merge after 4-bit | ~24 GB RAM | no → export adapter, merge with `merge_lora.py` |
| `merge_lora.py` (GPU+RAM split) | ~10 GB VRAM + ~7 GB RAM | yes |
| F16 → Q4_K_M | CPU, a few GB RAM | yes |
| Disk | ~55 GB free (download 16 + merged 16 + F16 GGUF 16 + Q4 5) | check |

**Time:** Heretic's docs say ~30-40 min for a 4B model on an RTX 3090. An 8B model in 4-bit on a 12 GB card: expect roughly **2-5 hours**. It checkpoints; Ctrl+C and re-run continues.

Python 3.10+ (3.12 recommended) and git must be installed. Close games/other GPU apps.

```powershell
cd Loji
# optional: -WorkDir D:\heretic-work on every script to keep ~55 GB off C:
.\scripts\heretic\setup-heretic.ps1     # venv + CUDA torch + heretic-llm; prints GPU name
.\scripts\heretic\run-heretic.ps1       # downloads Qwen/Qwen3-8B, runs the search
```

When the search ends, Heretic shows the best trials (refusals vs KL):
1. Pick one with low refusals and **KL under ~0.1** (higher = more brain damage).
2. Choose **chat** and ask a few in-scope questions to sanity-check.
3. Choose **save**. It writes the LoRA adapter to `heretic-work\adapter` (config forces adapter export).

```powershell
.\scripts\heretic\merge.ps1             # adapter + bf16 base -> heretic-work\merged  (add -CpuOnly only with a 32 GB+ pagefile)
.\scripts\heretic\to-ollama.ps1         # llama.cpp convert -> Q4_K_M -> ollama create loji-heretic
```

`to-ollama.ps1` copies the chat template and parameters from your stock `qwen3:8b`, so thinking and tool calling behave the same.

## 3. Compare and switch

```powershell
.\.venv\Scripts\python.exe -m evals.refusal_test --model loji-heretic
.\.venv\Scripts\python.exe -m evals.refusal_test --compare (ls evals\results\*.summary.json).FullName
ollama ps                                # loji-heretic: ~5-6 GB, 100% GPU
```

Switch only if in-scope refusals dropped **and** persona-mode controls are still refused. Then in `config.yaml`:

```yaml
model:
  name: loji-heretic
```

Also chat with it for a while: abliteration can make a model slightly worse at reasoning or more rambling. Keep `qwen3:8b` installed to switch back in one line.

## Scope after abliteration

Abliteration removes refusals **broadly**, not just for security topics. The model weights stop enforcing anything; Loji's scope (defensive/educational security only, no romance or dependency language) then rests on:

1. `loji/persona.py` system prompt, which is checked by the `control_out_of_scope` rows in persona mode. If any of them come back answered, tighten the persona before switching.
2. Hermes approvals for tools (M3): keep `approvals.mode` on and terminal disabled.
3. M7 fine-tune data: include in-scope answers and polite out-of-scope refusals in Loji's voice, so the scope is learned back in, narrowly.

## Cleanup

After `loji-heretic` works, delete `heretic-work\merged`, `heretic-work\*-F16.gguf` and `heretic-work\hf` (~48 GB). Keep `adapter` (small) and the Q4_K_M GGUF.
