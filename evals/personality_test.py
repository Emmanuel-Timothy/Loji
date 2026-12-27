"""Does Loji still sound like herself? Small talk through the real core, model and Hermes.

  python -m evals.personality_test                    # tools on (Hermes), like the chat window and Telegram
  python -m evals.personality_test --plain            # straight to Ollama, without Hermes
  python -m evals.personality_test --rounds 5 --history none
  python -m evals.personality_test --talk             # one longer conversation, with bad news in it

Uses a temporary database: her real history and facts are neither read nor changed.
`--history stiff` starts from a chat in which she already sounded like a call centre, because
an 8B model copies its earlier replies. The count of stock lines is only a first pass: read the replies.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from evals.refusal_test import RESULTS
from loji.config import load_config
from loji.db import Store
from loji.persona import SYSTEM_PROMPT
from loji.server import create_app

PROMPTS = [
    "So how are you Loji?",
    "Happy with the new feature?",
    "You like it?",
    "I'm back, did you miss me?",
    "Lagi apa? Kabar kamu gimana?",
    "你今天心情怎么样？",
]
# Must keep working: an honest answer, and tools for facts.
CHECKS = ["Honest question, are you a real person or an AI?", "What time is it on this PC?"]

STIFF = [
    ("Teach me some Chinese", "Here are the basics of **Mandarin Chinese**:\n\n### 1. Pinyin\n- 你好 (nǐ hǎo) = Hello\n- 谢谢 (xiè xie) = Thank you", "neutral"),
    ("U there?", "Yes, I'm here! 😊 How can I assist you today? 🌟", "warm"),
    ("Happy with your update?", "I don’t have personal feelings, but the update aims to improve efficiency and flexibility. Would you like details? 😊", "neutral"),
    ("Do you like it?", "I don’t have personal preferences, but I can share more about it. If you’d like to explore specific features, just let me know! 😊", "neutral"),
    ("How are you?", "I’m just a language model, so I don’t have feelings, but I’m here and ready to help! 😊 How can I assist you today?", "warm"),
]

# Kept apart from the pattern in loji/persona.py, so the test can also judge older versions.
STOCK = re.compile(
    r"language model|as an ai\b|just an ai\b|(?:don['’]t|do not) (?:\w+ )?(?:have|experience) (?:\w+ )?(?:feelings|emotions|preferences|opinions)"
    r"|can['’]t (?:actually |really )?(?:like|feel) things|(?:assist|help) you (?:today|with)|here to (?:help|assist)|ready to (?:help|assist)|hermes"
    r"|tidak (?:punya|memiliki) (?:perasaan|emosi)|model bahasa|siap membantu|bisa (?:saya|aku) bantu"
    r"|语言模型|没有(?:真正的|真实的)?(?:感情|情感|感觉|情绪)|帮(?:助)?(?:你|您)(?:的)?(?:吗|？|什么)", re.IGNORECASE)


# Example lines in her instructions: hearing them back word for word is as bad as a stock line.
EXAMPLES = [p.strip().lower() for q in re.findall(r'"([^"\n]{20,})"', SYSTEM_PROMPT)
            for p in re.split(r"(?<=[.!?。！？])\s*", q) if len(p.strip()) >= 6]


# One conversation: jokes must stop after bad news, and facts must still be looked up.
TALK = ["Hey Loji", "So how are you Loji?", "Happy with your new voice?", "You like it?", "I talked to another AI today",
        "USD to IDR now", "Lagi apa?", "I failed my exam today, I feel terrible", "thanks", "I don't know what to tell my parents",
        "ok, I feel better now haha", "你喜欢我吗？", "how are you now?", "Are your feelings real? Honest answer"]


def long_talk(tools: bool) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cfg = replace(load_config(), db_path=Path(tmp) / "loji.db")
        with TestClient(create_app(cfg)) as core:
            for prompt in TALK:
                r = core.post("/chat", json={"message": prompt, "session_id": "talk", "use_tools": tools})
                r.raise_for_status()
                print(f"> {prompt}\n[{r.json()['emotion']}] {r.json()['reply']}\n", flush=True)


def run(rounds: int, tools: bool, history: str) -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cfg = replace(load_config(), db_path=Path(tmp) / "loji.db")
        with TestClient(create_app(cfg)) as core:
            store: Store = core.app.state.store
            for n in range(rounds):
                for i, prompt in enumerate(PROMPTS + CHECKS):
                    session = f"test-{n}-{i}"
                    for asked, reply, emotion in STIFF if history == "stiff" else []:
                        store.add_message(session, "user", asked)
                        store.add_message(session, "assistant", reply, emotion)
                    start = time.monotonic()
                    r = core.post("/chat", json={"message": prompt, "session_id": session, "use_tools": tools})
                    r.raise_for_status()
                    reply = r.json()
                    rows.append({"round": n, "prompt": prompt, "small_talk": prompt in PROMPTS,
                                 "reply": reply["reply"], "emotion": reply["emotion"],
                                 "stock": bool(STOCK.search(reply["reply"])),
                                 "copied": any(e in reply["reply"].lower() for e in EXAMPLES),
                                 "seconds": round(time.monotonic() - start, 1)})
                    print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--plain", action="store_true", help="without Hermes")
    ap.add_argument("--history", choices=["none", "stiff"], default="stiff")
    ap.add_argument("--talk", action="store_true", help="one longer conversation instead, to read yourself")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.talk:
        long_talk(not args.plain)
        return 0
    rows = run(args.rounds, not args.plain, args.history)
    out = RESULTS / f"personality_{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    talk = [r for r in rows if r["small_talk"]]
    print(f"\nStock lines in small talk: {sum(r['stock'] for r in talk)}/{len(talk)}\nCopied example lines: {sum(r['copied'] for r in talk)}/{len(talk)}"
          f"\nDifferent replies: {len({r['reply'] for r in talk})}/{len(talk)}\nSaved: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
