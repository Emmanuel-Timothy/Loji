"""Does she find the right part of your documents, and leave them alone otherwise? The real models, sample documents.

  python -m evals.library_test           # is the right passage found, with scores (sets a good min_similarity)
  python -m evals.library_test --talk    # her replies from them. Read them yourself

Needs `python -m loji.library setup`. Uses a database of its own, so her real library and chats stay as they are.
"""
from __future__ import annotations

import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from loji.config import load_config
from loji.library import Library, asks_library
from loji.llm import OllamaClient
from loji.server import create_app

DOCS = {
    "phishing.md": "# Phishing\nPhishing is a fake message that pretends to come from someone you trust. Signs: a sender domain that is "
                   "almost right, pressure to act within an hour, and links whose real address differs from the text. In our course "
                   "the reporting address is lapor@kampus.example.",
    "week4-network.txt": "Week 4, network security. A firewall filters traffic by rules, top to bottom, first match wins. An IDS only "
                         "alerts, an IPS also blocks. Lab password policy: 14 characters minimum. The midterm covers weeks 1 to 6.",
    "log4shell.txt": "CVE-2021-44228 (Log4Shell) is a flaw in Log4j 2 where a logged string makes the server load remote code. "
                     "Fixed in 2.17.1. Detection: look for jndi in the web server logs.",
    "kriptografi.txt": "Catatan kuliah kriptografi. Enkripsi simetris memakai satu kunci untuk enkripsi dan dekripsi, contohnya AES. "
                       "Enkripsi asimetris memakai kunci publik dan kunci privat, contohnya RSA. Tugas dikumpulkan tanggal 12 Januari.",
    "备份.txt": "备份的三二一原则：保留三份数据，使用两种不同的介质，其中一份放在异地。勒索软件攻击时，离线备份最重要。每周日晚上做完整备份。",
    "recipe.txt": "Nasi goreng: use cold rice, two eggs, three cloves of garlic, sweet soy sauce and a spoon of shrimp paste. Fry on high heat.",
}
# (message, the document it needs; None = her documents have nothing on it)
CASES = [
    ("how can I tell an email is a scam?", "phishing.md"),
    ("where do I report phishing in our course?", "phishing.md"),
    ("what's the difference between IDS and IPS?", "week4-network.txt"),
    ("what does the midterm cover?", "week4-network.txt"),
    ("which log4j version fixes CVE-2021-44228?", "log4shell.txt"),
    ("bedanya enkripsi simetris sama asimetris apa?", "kriptografi.txt"),
    ("kapan tugas kriptografi dikumpulkan?", "kriptografi.txt"),
    ("gimana cara tau email itu penipuan?", "phishing.md"),
    ("备份的三二一原则是什么？", "备份.txt"),
    ("how many copies should I keep for backups?", "备份.txt"),
    ("how much garlic goes in the fried rice?", "recipe.txt"),
    ("防火墙的规则是怎么匹配的？", "week4-network.txt"),
    ("I'm so tired today, long day at campus", None),
    ("tell me a joke about cats", None),
    ("what's your favourite colour?", None),
    ("can you help me write a python loop?", None),
    ("aku lagi bosen nih, ngapain ya", None),
    ("你今天过得怎么样？", None),
    ("who won the world cup in 2022?", None),
    ("play some music please", None),
    ("do you love me?", None),
    ("what should I wear to a wedding?", None),
    ("what do my notes say about quantum computers?", None),
]
TALK = ["what do my notes say about where to report phishing?", "bedanya enkripsi simetris sama asimetris apa?",
        "what's the minimum password length in the lab?", "备份的三二一原则是什么？", "what do my notes say about quantum computers?",
        "hey, I'm bored", "kapan tugas kriptografi dikumpulkan?"]


def main() -> None:
    for out in (sys.stdout, sys.stderr):
        out.reconfigure(encoding="utf-8")
    cfg = load_config()
    import psycopg
    if not cfg.database_url:
        server = Library(cfg, OllamaClient(cfg)).server
        server.start()
        with psycopg.connect(**server.login("postgres"), autocommit=True) as db:
            db.execute("DROP DATABASE IF EXISTS loji_test")
            db.execute("CREATE DATABASE loji_test")
        login = server.login("loji_test")
        url = psycopg.conninfo.make_conninfo(**login)
    else:
        sys.exit("This test needs the PostgreSQL that `python -m loji.library setup` installs.")
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp, "docs")
            folder.mkdir()
            for name, text in DOCS.items():
                (folder / name).write_text(text, encoding="utf-8")
            cfg = replace(cfg, db_path=Path(tmp, "loji.db"), library_folder=folder, database_url=url, library_enabled=True,
                          memory_learn=False, agent_enabled=False)
            llm = OllamaClient(cfg)
            library = Library(cfg, llm)
            t = time.perf_counter()
            library.scan()
            print(f"Read {len(DOCS)} documents in {time.perf_counter() - t:.1f} s\n")
            if "--talk" in sys.argv:
                with TestClient(create_app(cfg, llm)) as c:
                    for i, message in enumerate(TALK):
                        r = c.post("/chat", json={"message": message, "session_id": f"t{i}"}).json()
                        print(f"> {message}\n  {r['sources']}\n  {r['reply']}\n")
                return
            everything = Library(replace(cfg, library_min_similarity=-1.0, library_passages=20), llm)
            fits, noise, wrong = [], [], 0
            for message, wanted in CASES:
                t = time.perf_counter()
                best = everything.search(message)
                took = time.perf_counter() - t
                used = [p.path for p in library.search(message, asks_library(message))]
                ok = (used[:1] == [wanted]) if wanted else not used
                wrong += not ok
                score = next(p.similarity for p in best if p.path == wanted) if wanted else best[0].similarity
                (fits if wanted else noise).append(score)
                print(f"{'ok   ' if ok else 'WRONG'} {score:.2f} {took:.2f}s  {message}  -> {used}")
            print(f"\n{len(CASES) - wrong} of {len(CASES)} right. Lowest that fits: {min(fits):.2f}. Highest that doesn't: {max(noise):.2f}.")
    finally:
        with psycopg.connect(**server.login("postgres"), autocommit=True) as db:
            db.execute("DROP DATABASE IF EXISTS loji_test WITH (FORCE)")


if __name__ == "__main__":
    main()
