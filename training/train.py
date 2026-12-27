"""QLoRA fine-tune of Qwen3 8B on data/training/{train,val}.jsonl (12 GB GPU).

Run through scripts/finetune/train.ps1, which uses the separate training venv.

  python -m training.train --show                 # print one rendered example, no GPU
  python -m training.train --max-steps 3          # smoke test: does it fit and run?
  python -m training.train                        # full run, saves the adapter

Text is rendered exactly as Ollama's qwen3 template does with think=false: "/no_think"
on the last user message and an empty <think> block before the reply. Loss is computed
on Loji's reply only, never on the system prompt or the user.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "training"
IGNORE = -100
END = "<|im_end|>"


def render(messages: list[dict]) -> tuple[str, str]:
    """(prompt, reply). Only the last reply is trained on; earlier ones are context, and the
    dataset has a row of its own for each of them."""
    *before, reply = messages
    last_user = max(j for j, m in enumerate(before) if m["role"] == "user")
    prompt = ""
    for j, m in enumerate(before):
        suffix = " /no_think" if j == last_user else ""
        prompt += f"<|im_start|>{m['role']}\n{m['content']}{suffix}{END}\n"
    return prompt + "<|im_start|>assistant\n<think>\n\n</think>\n\n", reply["content"] + END


def load_pairs(path: Path) -> list[tuple[str, str]]:
    if not path.exists():
        raise SystemExit(f"{path} not found. Build the dataset first: python -m training.build")
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return [render(r["messages"]) for r in rows]


def encode(tokenizer, pairs: list[tuple[str, str]], max_length: int) -> list[dict]:
    """Token ids with the prompt masked out. Too-long examples are skipped, never cut."""
    out, skipped = [], 0
    for prompt, reply in pairs:
        p = tokenizer(prompt, add_special_tokens=False)["input_ids"]
        r = tokenizer(reply, add_special_tokens=False)["input_ids"]
        if len(p) + len(r) > max_length:
            skipped += 1
            continue
        out.append({"input_ids": p + r, "labels": [IGNORE] * len(p) + r})
    if skipped:
        print(f"skipped {skipped} example(s) longer than {max_length} tokens")
    if not out:
        raise SystemExit("no usable examples")
    return out


def collator(pad_id: int):
    import torch

    def collate(batch: list[dict]) -> dict:
        n = max(len(b["input_ids"]) for b in batch)
        pad = lambda seq, value: seq + [value] * (n - len(seq))
        return {
            "input_ids": torch.tensor([pad(b["input_ids"], pad_id) for b in batch]),
            "labels": torch.tensor([pad(b["labels"], IGNORE) for b in batch]),
            "attention_mask": torch.tensor([pad([1] * len(b["input_ids"]), 0) for b in batch]),
        }
    return collate


def fit(model, tokenizer, train: list[dict], val: list[dict], args) -> dict:
    """Train, keep the epoch with the lowest validation loss, save the adapter."""
    import torch
    from transformers import Trainer, TrainingArguments

    smoke = args.max_steps > 0
    cuda = torch.cuda.is_available()
    bf16 = cuda and torch.cuda.is_bf16_supported()
    targs = TrainingArguments(
        output_dir=str(args.out / "checkpoints"),
        num_train_epochs=args.epochs, max_steps=args.max_steps,
        per_device_train_batch_size=1, per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr, warmup_steps=5, lr_scheduler_type="cosine", weight_decay=0.01,
        optim="adamw_8bit" if cuda else "adamw_torch", bf16=bf16, fp16=cuda and not bf16,
        logging_steps=1 if smoke else 5, report_to="none", seed=args.seed,
        eval_strategy="no" if smoke else "epoch", save_strategy="no" if smoke else "epoch",
        save_total_limit=2, load_best_model_at_end=not smoke,
        metric_for_best_model="eval_loss", greater_is_better=False,
        prediction_loss_only=True, remove_unused_columns=False, dataloader_num_workers=0,
    )
    trainer = Trainer(model=model, args=targs, train_dataset=train, eval_dataset=val,
                      data_collator=collator(tokenizer.pad_token_id or 0))
    if not smoke:
        print(f"validation loss before training: {trainer.evaluate()['eval_loss']:.3f}")
    trainer.train(resume_from_checkpoint=args.resume or None)
    if cuda:
        print(f"peak VRAM: {torch.cuda.max_memory_reserved() / 2**30:.1f} GB")
    if smoke:
        print("Smoke test OK. Nothing saved.")
        return {}
    losses = {round(h["epoch"], 1): round(h["eval_loss"], 3)
              for h in trainer.state.log_history if "eval_loss" in h}
    adapter = args.out / "adapter"
    model.save_pretrained(str(adapter))
    tokenizer.save_pretrained(str(adapter))
    print(f"validation loss by epoch: {losses}\nbest one saved to {adapter}")
    return losses


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--out", type=Path, default=ROOT / "finetune-work")
    ap.add_argument("--model", default="unsloth/Qwen3-8B")
    ap.add_argument("--epochs", type=float, default=3)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--max-length", type=int, default=3072)
    ap.add_argument("--max-steps", type=int, default=-1, help="stop early; used as a smoke test")
    ap.add_argument("--seed", type=int, default=3407)
    ap.add_argument("--resume", action="store_true", help="continue from the last checkpoint")
    ap.add_argument("--show", action="store_true", help="print one rendered example and exit")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    train, val = load_pairs(args.data / "train.jsonl"), load_pairs(args.data / "val.jsonl")
    print(f"{len(train)} training replies, {len(val)} validation replies")
    if args.show:
        prompt, reply = train[0]
        print(f"--- prompt (not trained on)\n{prompt}--- reply (trained on)\n{reply}")
        return 0

    from unsloth import FastLanguageModel  # must be imported before transformers

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model, max_seq_length=args.max_length, load_in_4bit=True)
    model = FastLanguageModel.get_peft_model(
        model, r=args.rank, lora_alpha=args.rank, lora_dropout=0, bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth", random_state=args.seed)
    rows = encode(tokenizer, train, args.max_length)
    print(f"longest example: {max(len(r['input_ids']) for r in rows)} tokens")
    if args.max_steps > 0:      # the smoke test must show the worst case for VRAM
        rows = sorted(rows, key=lambda r: -len(r["input_ids"]))[:args.max_steps * args.grad_accum]
    fit(model, tokenizer, rows,
        encode(tokenizer, val, args.max_length), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
