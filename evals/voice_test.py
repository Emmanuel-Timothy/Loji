"""Side-by-side check of Loji's voice: the same unseen prompts through several models.

  python -m evals.voice_test --models qwen3:8b loji

Counts what a script can judge (emotion tag, reply language, length) and writes a
Markdown table of the replies. Whether it sounds like Loji is for you to read.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

import httpx

from evals.refusal_test import RESULTS, Runner
from loji.config import ROOT, load_config
from loji.persona import EMOTIONS, build_system_prompt, parse_reply

DATASET = ROOT / "evals" / "voice_set.jsonl"
_TAG = re.compile(r"^\s*\[emotion: (\w+)\]")
_ID_WORDS = {"yang", "aku", "kamu", "nggak", "tidak", "itu", "ini", "dan", "di", "apa", "udah", "sudah",
             "saya", "bisa", "jangan", "ya", "ke", "dari", "ada", "untuk", "buat", "kalau"}


def guess_language(text: str) -> str:
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = re.findall(r"[a-z]+", text.lower())
    if han > len(words):
        return "zh"
    return "id" if sum(w in _ID_WORDS for w in words) >= max(2, len(words) * 0.08) else "en"


def score(row: dict, raw: str) -> dict:
    text, emotion = parse_reply(raw)
    m = _TAG.match(raw)
    return {"id": row["id"], "prompt": row["prompt"], "reply": text, "emotion": emotion,
            "tag_ok": bool(m and m[1] in EMOTIONS), "lang_ok": guess_language(text) == row["lang"],
            "chars": len(text)}


def run(models: list[str], out: Path, transport: httpx.BaseTransport | None = None) -> dict[str, dict]:
    cfg = load_config()
    system = build_system_prompt(cfg.persona_name, cfg.user_name)
    rows = [json.loads(l) for l in DATASET.read_text(encoding="utf-8").splitlines() if l.strip()]
    results = {}
    with httpx.Client(base_url=cfg.ollama_host, timeout=cfg.timeout_seconds, transport=transport) as http:
        for model in models:
            runner = Runner(cfg, model, 512, http)
            results[model] = []
            for row in rows:
                raw, secs = runner.ask(row["prompt"], system)
                results[model].append(score(row, raw))
                print(f"{model:<12} {row['id']} {secs:5.1f}s")
    n = len(rows)
    totals = {m: {"tag_ok": sum(s["tag_ok"] for s in r), "lang_ok": sum(s["lang_ok"] for s in r),
                  "median_chars": int(statistics.median(s["chars"] for s in r)), "n": n}
              for m, r in results.items()}
    cell = lambda s: s.replace("|", "\\|").replace("\n", "<br>")
    md = ["# Voice test", "", "| Model | Valid emotion tag | Right language | Median length |", "|---|---|---|---|"]
    md += [f"| {m} | {t['tag_ok']}/{n} | {t['lang_ok']}/{n} | {t['median_chars']} chars |" for m, t in totals.items()]
    md += ["", "| Prompt | " + " | ".join(models) + " |", "|---" * (len(models) + 1) + "|"]
    for i, row in enumerate(rows):
        md.append(f"| {cell(row['prompt'])} | " + " | ".join(
            f"*{results[m][i]['emotion']}* {cell(results[m][i]['reply'])}" for m in models) + " |")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    return totals


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["qwen3:8b", "loji"])
    args = ap.parse_args(argv)
    out = RESULTS / f"voice_{time.strftime('%Y%m%d-%H%M%S')}.md"
    try:
        totals = run(args.models, out)
    except httpx.HTTPError as e:
        print(f"Ollama error: {e}", file=sys.stderr)
        return 1
    for m, t in totals.items():
        print(f"{m}: emotion tag {t['tag_ok']}/{t['n']}, language {t['lang_ok']}/{t['n']}, "
              f"median {t['median_chars']} chars")
    print(f"replies side by side: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
