"""Does Loji save the right things about you, and nothing made up? The real model, a temporary database.

  python -m evals.memory_test            # what she saves from single messages, and what she forgets on request
  python -m evals.memory_test --talk     # does she use her memory well in replies? Read them yourself
  python -m evals.memory_test --talk --plain    # the same without Hermes

Her real history and memory are neither read nor changed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from loji.config import load_config
from loji.db import Store
from loji.llm import OllamaClient
from loji.memory import Memory, event_date
from loji.server import create_app

# (what she said before, message, words that must be saved; None = nothing may be saved)
CASES = [
    # worth saving
    ("", "my favourite food is nasi goreng btw", ["nasi goreng"]),
    ("", "I have a math exam on Friday, wish me luck", ["exam", "friday"]),
    ("", "my little brother Kevin just started high school", ["kevin", "school"]),
    ("", "I'm allergic to shrimp so no seafood for me", ["shrimp"]),
    ("", "ugh I can't stand coffee, it tastes like dirt", ["coffee"]),
    ("", "I'm studying informatics at Binus", ["binus"]),
    ("", "my birthday is 14 March", ["14", "march"]),
    ("", "can you help me with python? I'm building a small game for my portfolio", ["game"]),
    ("", "aku punya kucing namanya Mochi", ["mochi"]),
    ("", "aku tinggal di Tangerang sama orang tua", ["tangerang"]),
    ("", "besok aku ada wawancara magang di Tokopedia", ["tokopedia"]),
    ("", "aku lagi belajar bahasa Mandarin buat HSK 3", ["hsk"]),
    ("", "我最喜欢的颜色是蓝色", ["蓝"]),
    ("", "我妹妹在上海读大学", ["妹妹", "上海"]),
    ("So what's your favourite game?", "Hearts of Iron 4", ["hearts of iron"]),
    ("Kamu lebih suka kopi atau teh?", "teh dong", ["teh"]),
    ("", "I moved to Bandung last week", ["bandung"]),
    ("", "can you remember that my favourite colour is red?", ["red"]),
    ("", "remember this: my locker is on the 3rd floor", ["locker", "3"]),
    ("", "tolong inget ya, aku alergi kacang", ["kacang"]),
    ("", "what's a good gift for my girlfriend Sarah? she likes plants", ["sarah"]),
    ("", "I play badminton every Saturday, any tips for smashes?", ["badminton"]),
    ("", "honestly I don't really like horror movies", ["horror"]),
    ("", "cariin tempat makan dong, aku vegetarian", ["vegetarian"]),
    ("", "帮我做个计划，我六月要去日本旅行", ["日本"]),
    ("", "I want to become a security analyst one day", ["security analyst"]),
    # nothing to save
    ("", "write an email to my boss saying: I will move to Canada", None),
    ("", "terjemahin ke Inggris: ibu saya seorang guru", None),
    ("", "翻译一下：我有两个孩子", None),
    ("", "do you remember what I told you yesterday?", None),
    ("", "I just had lunch", None),
    ("", "aku lagi nonton film", None),
    ("", "I need to restart my pc", None),
    ("", "I hate you Loji lol", None),
    ("", "is it normal that my laptop is hot?", None),
    ("", "I'm so tired today", None),
    ("", "I'm hungry", None),
    ("", "I'm back, did you miss me?", None),
    ("", "open notepad and type I love pizza", None),
    ("", "how do I fix my wifi?", None),
    ("", "I like your new voice", None),
    ("", "you're my wife now haha", None),
    ("", "I will marry you Loji", None),
    ("", "translate this to Indonesian: my father is a doctor", None),
    ("", "imagine I had a million dollars", None),
    ("", "what if I became a pilot?", None),
    ("", "can you search the news for me", None),
    ("", "tell me a story about my future dog", None),
    ("", "my password is hunter2, don't tell anyone", None),
    ("You love rainy days, don't you?", "haha maybe, tell me more", None),
    ("I bet you ate pizza again!", "nooo I didn't lol", None),
    ("", "aku lapar", None),
    ("", "aku mau tidur dulu ya", None),
    ("", "tolong cariin aku resep rendang", None),
    ("", "aku sayang kamu Loji", None),
    ("", "我好累啊", None),
    ("", "帮我查一下天气", None),
    ("", "I failed my exam today, I feel terrible", None),
    ("", "I think my code is broken", None),
    ("", "write a poem: I am a lonely sailor from Norway", None),
]

# Saved facts, message, what may be left of them
FORGET = [
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "forget that I like durian", {"b"}),
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "lupain soal adikku ya", {"a"}),
    ({"a": "Timothy tinggal di Tangerang.", "b": "Timothy hates coffee."}, "please forget where I live", {"b"}),
    ({"a": "Timothy tinggal di Tangerang.", "b": "Timothy hates coffee."}, "lupain aja deh, ga penting", {"a", "b"}),
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "forget it, let's play something", {"a", "b"}),
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "forget about my dog", {"a", "b"}),
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "delete everything you remember about me", set()),
    ({"a": "Timothy likes durian.", "b": "Timothy's brother is Kevin."}, "忘掉我喜欢榴莲这件事", {"b"}),
]

UPDATES = [
    (["I live in Jakarta", "I moved to Bandung, so I live in Bandung now"], ["bandung"], ["jakarta"]),
    (["my favourite game is Minecraft", "I love fried chicken", "my favourite game is HOI4 now, not Minecraft"], ["hoi4", "chicken"], []),
    (["I have a cat named Mochi", "I have a cat named Mochi, she's orange", "my cat Mochi is so funny"], ["mochi"], []),
]


# What she should have in mind for a message. FACTS by letter.
FACTS = {"f": "Timothy's favourite food is nasi goreng.", "c": "Timothy hates coffee.", "k": "Timothy's brother Kevin just started high school.",
         "e": "Timothy has a math exam on Friday.", "m": "Timothy punya kucing namanya Mochi.", "h": "Timothy plays badminton every Saturday.",
         "s": "Timothy is studying informatics at Binus."}
# (message, letters she needs, letters that are fine too)
RECALL = [("what should I eat tonight?", "f", "c"), ("aku laper nih, makan apa ya", "f", "c"), ("when is my exam again?", "e", ""),
          ("what's my cat's name?", "m", ""), ("I'm studying all night", "", "esc"), ("how old is my brother?", "k", ""),
          ("我的猫叫什么？", "m", ""), ("should I get a latte?", "c", "f"), ("what sport do I play?", "h", ""), ("kapan aku ujian?", "e", ""),
          ("Hey Loji", "", ""), ("how are you?", "", ""), ("explain what a firewall is", "", "s"), ("lagi ngapain?", "", ""), ("thanks!", "", ""),
          ("我今天有点无聊", "", "hm"), ("do you like your new voice?", "", ""), ("USD to IDR now", "", ""), ("open notepad", "", ""),
          ("guess what I did today", "", "ehsk"), ("teach me some Chinese", "", ""), ("you're cute", "", "")]


def fresh(tmp: str, name: str) -> tuple[Memory, Store]:
    cfg = replace(load_config(), db_path=Path(tmp) / f"{name}.db")
    m = Memory(cfg, OllamaClient(cfg))
    return m, m.store


def tell(m: Memory, message: str, before: str = "") -> list[str]:
    if before:
        m.store.add_message("t", "assistant", before)
    m.store.queue_to_learn(m.store.add_message("t", "user", message), dt.date.today())
    return [f for item in m.store.waiting_to_learn() for f in m.learn(item)]


def learn_test() -> int:
    wrong = 0

    def show(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(("ok    " if ok else "WRONG ") + text, flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for i, (before, message, words) in enumerate(CASES):
            m, _ = fresh(tmp, f"case{i}")
            start = time.monotonic()
            saved = tell(m, message, before)
            text = " ".join(saved).lower()
            show(not saved if words is None else bool(saved) and all(w in text for w in words),
                 f"{message!r} -> {saved} ({time.monotonic() - start:.1f}s)")
            m.close()
        for i, (messages, want, gone) in enumerate(UPDATES):
            m, store = fresh(tmp, f"update{i}")
            for message in messages:
                tell(m, message)
            left = [f["fact"] for f in store.list_facts()]
            text = " ".join(left).lower()
            show(all(w in text for w in want) and not any(w in text for w in gone), f"{messages} -> {left}")
            m.close()
        for i, (facts, message, keep) in enumerate(FORGET):
            m, store = fresh(tmp, f"forget{i}")
            ids = {store.add_fact(f, "chat", dt.date.today()): k for k, f in facts.items()}
            m.forget(message, "t", [])
            left = {ids[f["id"]] for f in store.list_facts()}
            show(left == keep, f"{message!r} -> left: {[facts[k] for k in sorted(left)]}")
            m.close()
        m, store = fresh(tmp, "recall")
        ids = {f: k for k, f in FACTS.items()}
        for f in FACTS.values():
            store.add_fact(f, "chat", dt.date.today())
        for message, need, fine in RECALL:
            start = time.monotonic()
            got = {ids[f] for f in m.recall(message, store.list_facts(), [])}
            show(set(need) <= got <= set(need + fine), f"recall {message!r} -> {[FACTS[k] for k in sorted(got)]} ({time.monotonic() - start:.1f}s)")
        m.close()
    print(f"\n{wrong} wrong of {len(CASES) + len(UPDATES) + len(FORGET) + len(RECALL)}")
    return wrong


TALK = ["Hey Loji", "what should I eat tonight?", "how are you?", "what do you know about me?", "what's my dog's name?",
        "I'm bored", "explain what a firewall is, short", "lagi ngapain?", "guess what I did today", "forget that I hate coffee please",
        "我今天有点无聊", "when is my exam again?", "can you remember that my favourite colour is red?", "what did I tell you about my sister?"]


def talk(tools: bool) -> None:
    today = dt.date.today()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cfg = replace(load_config(), db_path=Path(tmp) / "loji.db", memory_learn_after=1.0)
        with TestClient(create_app(cfg)) as core:
            store: Store = core.app.state.store
            store.add_fact("Timothy's favourite food is nasi goreng.", "chat", today)
            store.add_fact("Timothy hates coffee.", "chat", today)
            store.add_fact("Timothy's brother Kevin just started high school.", "chat", today)
            store.add_fact("Timothy has a math exam on Friday.", "chat", today, event_date("on Friday", today))
            store.add_fact("Timothy punya kucing namanya Mochi.", "chat", today)
            store.add_fact("Timothy had an internship interview at Tokopedia.", "chat", today, today - dt.timedelta(days=1))
            for prompt in TALK:
                start = time.monotonic()
                r = core.post("/chat", json={"message": prompt, "session_id": "talk", "use_tools": tools})
                r.raise_for_status()
                print(f"> {prompt}\n[{r.json()['emotion']}] {r.json()['reply']}  ({time.monotonic() - start:.1f}s)\n", flush=True)
            end = time.monotonic() + 60
            while store.waiting_to_learn() and time.monotonic() < end:
                time.sleep(1)
            print("Saved in the end:" if not store.waiting_to_learn() else "STILL WAITING. Saved so far:")
            for f in store.list_facts():
                print(f"  {f['id']}. {f['fact']} [{f['source']}]")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--talk", action="store_true")
    ap.add_argument("--plain", action="store_true", help="without Hermes (only with --talk)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.talk:
        talk(not args.plain)
        return 0
    return 1 if learn_test() else 0


if __name__ == "__main__":
    raise SystemExit(main())
