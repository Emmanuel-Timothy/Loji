"""Merge Heretic's LoRA adapter into Qwen3-8B on a 12 GB GPU + 16 GB RAM PC.

Heretic's built-in merge (after a bnb_4bit run) loads the whole bf16 model
into system RAM, which needs ~24 GB. Here the bf16 model is split across
GPU and RAM instead (~10 GB VRAM + ~7 GB RAM), merged layer by layer, and
saved as normal safetensors for llama.cpp.

  python merge_lora.py --adapter heretic-work\\adapter --out heretic-work\\merged

Run with the Heretic venv's python (it has torch/transformers/peft).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", required=True, help="folder Heretic saved (adapter_config.json inside)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", help="base model id/path (default: from adapter_config.json)")
    ap.add_argument("--gpu-mem", default="10GiB", help="VRAM budget for the base model")
    ap.add_argument("--cpu-mem", default="12GiB", help="system RAM budget for the base model")
    ap.add_argument("--cpu-only", action="store_true", help="all in RAM (needs a big pagefile)")
    args = ap.parse_args()

    adapter = Path(args.adapter)
    cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    base = args.base or cfg["base_model_name_or_path"]
    print(f"base: {base}\nadapter: {adapter}")

    if args.cpu_only or not torch.cuda.is_available():
        device_map, max_memory = "cpu", None
    else:
        device_map, max_memory = "auto", {0: args.gpu_mem, "cpu": args.cpu_mem}

    model = AutoModelForCausalLM.from_pretrained(
        base, dtype=torch.bfloat16, device_map=device_map, max_memory=max_memory,
        low_cpu_mem_usage=True,
    )
    offloaded = [n for n, d in getattr(model, "hf_device_map", {}).items() if d == "disk"]
    if offloaded:
        raise SystemExit(f"{len(offloaded)} modules spilled to disk; raise --cpu-mem or --gpu-mem.")

    model = PeftModel.from_pretrained(model, adapter)
    print("merging...")
    model = model.merge_and_unload()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f"saving to {out} ...")
    model.save_pretrained(out, max_shard_size="5GB", safe_serialization=True)
    AutoTokenizer.from_pretrained(base).save_pretrained(out)
    print("done")


if __name__ == "__main__":
    main()
