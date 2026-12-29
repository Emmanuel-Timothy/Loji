"""Long-term memory tests: the model is faked, the checks on its answers are real."""
import datetime as dt
import json
import re
import sqlite3
import time
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from loji import memory as M
from loji.config import load_config
from loji.db import Store
from loji.llm import OllamaClient
from loji.server import create_app

SUNDAY = dt.date(2026, 12, 27)


def check(message, quote, fact, before=""):
    return M.check({"quote": quote, "fact": fact}, message, before, "Loji", "Timothy")


def test_only_what_was_said_is_saved():
    assert check("my cat Mochi is orange", "my cat Mochi is orange", "Timothy's cat Mochi is orange.") == "Timothy's cat Mochi is orange."
    assert check("I'm so tired", "my sister Dewi just started college", "Timothy's sister Dewi goes to college.") is None  # made up
    # the model adds something: his own words are saved instead
    assert check("I'm allergic to shrimp", "I'm allergic to shrimp", "Timothy is allergic to shrimp and peanuts.") == \
        'Timothy said: "I\'m allergic to shrimp"'
    assert check("I have 2 cats", "I have 2 cats", "Timothy has 3 cats.") == 'Timothy said: "I have 2 cats"'
    assert "said" in check("I don't like coffee", "I don't like coffee", "Timothy likes coffee.")
    assert "said" in check("aku nggak suka durian", "aku nggak suka durian", "Timothy suka durian.")
    assert check("我最喜欢蓝色", "我最喜欢蓝色", "Timothy最喜欢蓝色。") == "Timothy最喜欢蓝色。"
    assert check("ugh I can't stand coffee, it's dirt", "can't stand coffee", "Timothy dislikes coffee.") == \
        'Timothy said: "ugh I can\'t stand coffee, it\'s dirt"'
    assert "said" in check("我喜欢蓝色", "我喜欢蓝色", "Timothy喜欢蓝色和红色的汽车。")


def test_an_empty_remark_is_not_a_fact():
    assert check("nooo I didn't lol", "nooo I didn't lol", "Timothy didn't eat pizza.", "I bet you ate pizza!") is None


def test_text_to_work_on_is_not_about_him():
    for message, quote in (("translate this to Indonesian: my father is a doctor", "my father is a doctor"),
                           ("write an email saying: I will move to Canada", "I will move to Canada"),
                           ("open notepad and type I love pizza", "I love pizza"), ("翻译一下：我有两个孩子", "翻译一下：我有两个孩子"), ("翻译一下：我有两个孩子", "我有两个孩子")):
        assert check(message, quote, "Timothy " + quote) is None, message
    assert check("help me write this, my father is a doctor", "my father is a doctor", "Timothy's father is a doctor.")


def test_asked_to_remember():
    for message in ("can you remember that my favourite colour is red?", "remember: my favourite colour is red?"):
        assert check(message, "my favourite colour is red?", "Timothy's favourite colour is red.") == "Timothy's favourite colour is red."
    assert check("is my favourite colour red?", "my favourite colour red?", "Timothy's favourite colour is red.") is None


def test_short_answers_keep_their_question():
    asked = "Nice! What's your favourite game?"
    assert check("Hearts of Iron", "Hearts of Iron", "Timothy's favourite game is Hearts of Iron.", asked) == \
        "Timothy's favourite game is Hearts of Iron."
    assert check("tea", "tea", "Timothy adores tea ceremonies.", "Coffee or tea?") == 'Loji asked "Coffee or tea?" and Timothy said: "tea"'
    assert check("lol tea", "tea", "Timothy adores tea ceremonies.") is None


def test_secrets_and_bad_news_are_never_saved():
    assert check("my password is hunter2", "my password is hunter2", "Timothy's password is hunter2.") is None
    assert check("my card is 4111 1111 1111 1111", "my card is 4111 1111 1111 1111", "x") is None
    assert check("I failed my exam", "I failed my exam", "Timothy failed an exam.") is None
    assert not M.worth_reading("my password is hunter2", "")


def test_worth_reading():
    for text in ("my dog is old", "aku suka teh", "namaku Tim", "我喜欢你", "I've moved"):
        assert M.worth_reading(text, "")
    for text in ("open notepad", "what time is it?", "haha", "🙂", "i " * 1000):
        assert not M.worth_reading(text, "")
    assert M.worth_reading("nasi goreng", "Makanan favoritmu apa?") and not M.worth_reading("nasi goreng", "Oke.")


@pytest.mark.parametrize("text, day", [
    ("exam tomorrow", 28), ("besok aku ujian", 28), ("我明天考试", 28), ("lusa ada rapat", 29), ("exam on Friday", 32),
    ("ujian hari Jumat", 32), ("我周五考试", 32), ("party tonight", 27), ("in 3 days", 30), ("2 minggu lagi", 41),
    ("next Friday", None), ("every Friday", None), ("Friday next week", None), ("hari Jumat depan", None), ("下周五", None),
    ("I had an exam on Friday", None), ("minggu ini", None), ("on Fridays", None), ("my exam", None)])
def test_event_date(text, day):
    assert M.event_date(text, SUNDAY) == (day and SUNDAY.replace(day=1) + dt.timedelta(days=day - 1))


def test_facts_read_with_real_dates():
    f = {"id": 1, "fact": "Timothy has an exam on Friday.", "event_date": "2027-01-01", "said_on": "2026-12-27", "source": "chat"}
    assert M.with_date(f, SUNDAY).endswith("(this is in 5 days, Friday 1 January 2027)")
    assert "yesterday" in M.with_date(f, dt.date(2027, 1, 2))
    born = {**f, "fact": "Today is Timothy's birthday.", "event_date": "2026-12-27"}
    assert M.with_date(born, dt.date(2027, 6, 1)).endswith("(that is 27 December)")
    assert "told you on Sunday 27 December" in M.with_date({**f, "fact": "Timothy moves next month.", "event_date": None}, SUNDAY)


def test_many_facts_only_the_fitting_ones():
    facts = [{"id": i, "fact": f"Timothy likes thing{i}.", "source": "chat"} for i in range(1, 60)]
    facts[2]["fact"] = "Timothy's cat is Mochi."
    out = M.pick(facts, "how is my cat mochi?", 10, SUNDAY)
    assert len(out) == 10 and "Timothy's cat is Mochi." in out and out[-1] == "Timothy likes thing59."


def test_asks_to_forget():
    for text in ("forget that I like durian", "lupain soal adikku", "delete what you remember about me", "忘掉我喜欢榴莲", "don't remember this"):
        assert M.asks_to_forget(text), text
    for text in ("don't forget my exam", "jangan lupakan aku", "别忘了", "delete the file on my desktop", "I forget things", "我忘了带伞", "hapus file itu"):
        assert not M.asks_to_forget(text), text


def test_old_database_gets_the_new_columns(tmp_path):
    db = sqlite3.connect(tmp_path / "loji.db")
    db.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, fact TEXT NOT NULL UNIQUE, "
               "created_at TEXT NOT NULL DEFAULT (datetime('now')))")
    db.execute("INSERT INTO facts (fact) VALUES ('Timothy lives in Jakarta')")
    db.commit()
    db.close()
    for _ in range(2):
        s = Store(tmp_path / "loji.db")
        assert s.list_facts()[0]["source"] == "you"
        s.close()


# -- through the core -----------------------------------------------------------------------
class Model:
    """Chat answers, and JSON answers taken from `answers` by a word in the newest message."""

    def __init__(self, answers=None, broken=False):
        self.answers, self.broken, self.chats, self.jobs = answers or {}, broken, [], []
        self.recall = True

    def __call__(self, request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        if "format" not in body:
            self.chats.append(body["messages"])
            return httpx.Response(200, json={"message": {"content": "[emotion: happy]\nOkay!"}})
        self.jobs.append(body)
        if self.broken:
            return httpx.Response(200, json={"message": {"content": "not json {"}})
        newest = body["messages"][-1]["content"].rsplit("Newest message", 1)[1]
        if "use" in body["format"]["properties"]:       # recall: everything fits, unless said otherwise
            ids = [int(n) for n in re.findall(r"^(\d+)\. ", body["messages"][-1]["content"], re.M)]
            return httpx.Response(200, json={"message": {"content": json.dumps({"use": ids if self.recall else []})}})
        out = next((a for word, a in self.answers.items() if word in newest), {"facts": [], "delete": []})
        return httpx.Response(200, json={"message": {"content": json.dumps(out)}})


def core(tmp_path, model, **changes):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_look_up=False, agent_enabled=False, memory_learn_after=0.05, user_name="Timothy", **changes)
    return TestClient(create_app(cfg, OllamaClient(cfg, transport=httpx.MockTransport(model))))


def settle(c):
    end = time.monotonic() + 10
    while c.app.state.store.waiting_to_learn():
        assert time.monotonic() < end, "still waiting"
        time.sleep(0.02)
    return [f["fact"] for f in c.get("/facts").json()["facts"]]


def fact(quote, text, replaces=0):
    return {"facts": [{"quote": quote, "fact": text, "replaces": replaces}]}


def test_learns_by_herself_and_uses_it_in_every_session(tmp_path):
    model = Model({"cat": fact("my cat is Mochi", "Timothy's cat is Mochi.")})
    with core(tmp_path, model) as c:
        c.post("/chat", json={"message": "my cat is Mochi"})
        assert settle(c) == ["Timothy's cat is Mochi."]
        assert model.jobs[0]["options"]["num_ctx"] == 16384
        c.post("/chat", json={"message": "hi", "session_id": "telegram"})
        assert "Timothy's cat is Mochi." in model.chats[-1][0]["content"]
        c.post("/chat", json={"message": "my cat is Mochi"})        # told twice, saved once
        assert len(settle(c)) == 1


def test_only_fitting_facts_reach_her_prompt(tmp_path):
    model = Model()
    model.recall = False
    with core(tmp_path, model) as c:
        c.post("/facts", json={"fact": "Timothy likes nasi goreng."})
        c.post("/chat", json={"message": "how are you?"})
        assert "nasi goreng" not in model.chats[-1][0]["content"] and "nothing that fits" in model.chats[-1][0]["content"]
        for text in ("what do you know about me?", "kamu tau apa aja tentang aku?", "你记得我什么？"):
            c.post("/chat", json={"message": text})
            assert "nasi goreng" in model.chats[-1][0]["content"], text


def test_first_message_after_a_while_brings_up_what_just_happened(tmp_path):
    model = Model()
    model.recall = False
    with core(tmp_path, model) as c:
        today = dt.date.today()
        c.app.state.store.add_fact("Timothy has an exam tomorrow.", "chat", today - dt.timedelta(days=2), today - dt.timedelta(days=1))
        c.app.state.store.add_fact("Timothy has a trip on Friday.", "chat", today, today + dt.timedelta(days=5))
        c.post("/chat", json={"message": "hey"})
        assert "exam tomorrow. (this was yesterday" in model.chats[-1][0]["content"] and "trip" not in model.chats[-1][0]["content"]
        c.post("/chat", json={"message": "hey again"})
        assert "exam" not in model.chats[-1][0]["content"]


def test_updates_a_fact_but_not_one_about_something_else(tmp_path):
    model = Model({"Jakarta": fact("I live in Jakarta", "Timothy lives in Jakarta."),
                   "durian": fact("I like durian", "Timothy likes durian.", replaces=1),
                   "Bandung": fact("I live in Bandung now", "Timothy lives in Bandung now.", replaces=1)})
    with core(tmp_path, model) as c:
        for text in ("I live in Jakarta", "I like durian"):
            c.post("/chat", json={"message": text})
            settle(c)
        assert settle(c) == ["Timothy lives in Jakarta.", "Timothy likes durian."]
        c.post("/chat", json={"message": "I live in Bandung now"})
        assert settle(c) == ["Timothy lives in Bandung now.", "Timothy likes durian."]


def test_facts_added_by_hand_are_never_overwritten(tmp_path):
    model = Model({"Bandung": fact("I live in Bandung", "Timothy lives in Bandung.", replaces=1)})
    with core(tmp_path, model) as c:
        c.post("/facts", json={"fact": "Timothy lives in Jakarta."})
        c.post("/chat", json={"message": "I live in Bandung"})
        assert settle(c) == ["Timothy lives in Jakarta.", "Timothy lives in Bandung."]


def test_unusable_answers_and_switched_off(tmp_path):
    with core(tmp_path, Model(broken=True)) as c:
        c.post("/chat", json={"message": "my cat is Mochi"})
        assert settle(c) == []
    model = Model({"cat": fact("my cat is Mochi", "Timothy's cat is Mochi.")})
    with core(tmp_path, model, memory_learn=False) as c:
        c.post("/chat", json={"message": "my cat is Mochi"})
        assert not c.app.state.store.waiting_to_learn() and not model.jobs


def test_waiting_messages_survive_a_restart_and_cleared_ones_do_not(tmp_path):
    model = Model({"cat": fact("my cat is Mochi", "Timothy's cat is Mochi.")})
    with core(tmp_path, model) as c:
        c.app.state.memory.cfg = replace(c.app.state.memory.cfg, memory_learn_after=99)
        c.post("/chat", json={"message": "my cat is Mochi"})
        c.post("/chat", json={"message": "my cat is Mochi", "session_id": "b"})
        c.delete("/history", params={"session_id": "b"})
        assert len(c.app.state.store.waiting_to_learn()) == 1
    with core(tmp_path, model) as c:
        c.post("/chat", json={"message": "hi"})
        assert settle(c) == ["Timothy's cat is Mochi."]


def test_forget_on_request(tmp_path):
    model = Model({"forget": {"delete": [2]}, "everything": {"delete": [1, 3, 4, 5]}, "lupain": {"delete": [1, 3, 4, 5]}})
    with core(tmp_path, model) as c:
        for n in range(1, 6):
            c.post("/facts", json={"fact": f"Timothy has fact {n}"})
        c.post("/chat", json={"message": "forget fact two"})
        assert "you just deleted" in model.chats[-1][-1]["content"] and "Timothy has fact 2" in model.chats[-1][-1]["content"]
        assert len(settle(c)) == 4
        c.post("/chat", json={"message": "lupain itu"})          # one vague message never wipes a lot
        assert "nothing was deleted" in model.chats[-1][-1]["content"] and len(settle(c)) == 4
        c.post("/chat", json={"message": "delete everything you remember"})
        assert settle(c) == []
        assert c.get("/history").json()["messages"][0]["content"] == "forget fact two"


def test_forget_covers_what_was_just_said(tmp_path):
    model = Model({"cat": fact("my cat is Mochi", "Timothy's cat is Mochi."), "forget": {"delete": [1]}})
    with core(tmp_path, model) as c:
        c.app.state.memory.cfg = replace(c.app.state.memory.cfg, memory_learn_after=99)
        c.post("/chat", json={"message": "my cat is Mochi"})
        c.post("/chat", json={"message": "forget that"})
        assert settle(c) == []


def test_public_chats_and_checked_messages_are_never_learned(tmp_path):
    model = Model({"cat": fact("my cat is Mochi", "Timothy's cat is Mochi."), "bank": fact("my bank is BCA", "Timothy's bank is BCA.")})
    with core(tmp_path, model) as c:
        c.post("/facts", json={"fact": "Timothy likes nasi goreng."})
        for extra in ({"public": True}, {"public": True, "guest": "Budi"}):
            c.post("/chat", json={"message": "my cat is Mochi, what do you know about me?", "session_id": "s", **extra})
            assert "nasi goreng" not in json.dumps(model.chats[-1])
        c.post("/chat", json={"message": "is this link safe? http://bca-login.example.xyz my bank is BCA"})
        assert settle(c) == ["Timothy likes nasi goreng."] and not model.jobs[1:]
        c.post("/chat", json={"message": "my cat is Mochi", "session_id": "discord", "chat_only": True})
        assert "Timothy's cat is Mochi." in settle(c)
