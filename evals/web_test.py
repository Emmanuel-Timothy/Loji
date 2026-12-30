"""Does she notice when something needs the web, and does she really search then? The real model, a temporary database.

  python -m evals.web_test           # does she notice (Ollama only)
  python -m evals.web_test --talk    # whole replies through Hermes, with the tools she used. Read them yourself

--talk needs `hermes gateway` running and HERMES_API_KEY. Her real history and memory are neither read nor changed.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from loji.config import load_config
from loji.hermes import HermesClient
from loji.llm import OllamaClient
from loji.server import create_app
from loji.web import what_to_search, worth_checking

FOLLOW_UP = [{"role": "user", "content": "did you see the F1 race on Sunday?"},
             {"role": "assistant", "content": "I looked it up! What a finish."}]
# (message, earlier messages, a word the search must have; None = no search)
CASES = [
    ("have you heard about the new GTA game?", [], "gta"),
    ("omg Nvidia just announced new graphics cards", [], "nvidia"),
    ("what's going on in the news today?", [], "news"),
    ("they say there was a huge data breach at Microsoft this week", [], "microsoft"),
    ("who is the president of the US now?", [], "president"),
    ("berita hari ini apa aja?", [], "berita"),
    ("eh katanya timnas Indonesia menang semalem ya", [], "indonesia"),
    ("harga RTX 5070 sekarang berapa?", [], "5070"),
    ("cuaca Jakarta besok gimana?", [], "jakarta"),
    ("今天有什么新闻？", [], "新闻"),
    ("听说苹果又出新手机了", [], "苹果"),
    ("what's the latest version of Python?", [], "python"),
    ("any new zero-day in Chrome lately?", [], "chrome"),
    ("so who won?", FOLLOW_UP, "f1"),
    ("I had such a long day at campus today", [], None),
    ("I just got a new phone!", [], None),
    ("my team won our futsal match yesterday", [], None),
    ("explain how a firewall works", [], None),
    ("what's 15% of 240000?", [], None),
    ("tell me a joke", [], None),
    ("do you like your new look?", [], None),
    ("aku baru putus sama pacarku", [], None),
    ("besok aku ujian, doain ya", [], None),
    ("你今天想我了吗？", [], None),
    ("translate to Indonesian: the government announced new taxes today", [], None),
    ("how much RAM is free right now?", [], None),
    ("write a python script that sorts a list", [], None),
    ("good morning loji", [], None),
    ("what is SQL injection?", [], None),
    ("apa bedanya TCP sama UDP?", [], None),
]
TALK = ["omg Nvidia just announced new graphics cards", "what's going on in the news today?", "eh katanya timnas Indonesia menang semalem ya",
        "any new zero-day in Chrome lately?", "听说苹果又出新手机了", "I just got a new phone!", "apa bedanya TCP sama UDP?"]


def main() -> None:
    for out in (sys.stdout, sys.stderr):
        out.reconfigure(encoding="utf-8")
    cfg = load_config()
    llm = OllamaClient(cfg)
    if "--talk" not in sys.argv:
        right, times = 0, []
        for message, past, wanted in CASES:
            t = time.perf_counter()
            kind, search = (what_to_search(llm, message, past, cfg.persona_name, cfg.user_name, f"{dt.date.today():%A, %d %B %Y}")
                            if worth_checking(message) else ("too short", ""))
            times.append(time.perf_counter() - t)
            ok = wanted in search.lower() if wanted else not search
            right += ok
            print(f"{'ok   ' if ok else 'WRONG'} {times[-1]:.2f}s  {message}  -> {kind}: {search!r}")
        print(f"\n{right} of {len(CASES)} right. Usually {sorted(times)[len(times) // 2]:.2f} s.")
        return

    class Watched(HermesClient):
        def start(self, *args):
            result = super().start(*args)
            print(f"  tools: {result.tools}")
            return result

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cfg = replace(cfg, db_path=Path(tmp, "loji.db"), agent_enabled=True, memory_learn=False, library_enabled=False)
        hermes = Watched(cfg.hermes_url, cfg.hermes_api_key, timeout_seconds=cfg.agent_timeout_seconds, poll_seconds=cfg.agent_poll_seconds)
        with TestClient(create_app(cfg, llm, hermes)) as c:
            for i, message in enumerate(TALK):
                print(f"> {message}")
                t = time.perf_counter()
                r = c.post("/chat", json={"message": message, "session_id": f"t{i}"})
                print(f"  {r.json().get('reply', r.text)}\n  ({time.perf_counter() - t:.0f} s)\n")


if __name__ == "__main__":
    main()
