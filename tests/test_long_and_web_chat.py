"""Longer writing everywhere, and web search in chats without tools (Discord). Model, Hermes and the web are faked."""
import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from loji.config import load_config
from loji.hermes import HermesClient
from loji.llm import OllamaClient
from loji.persona import is_grave, must_be_written, tone, wants_long
from loji.server import create_app
from loji.switches import write_tools_switch
from loji.web import WebError, WebSearch, asks_to_search

STORY = "Once upon a time " + "there was a noisy fan that wanted to sing. " * 12
FOUND = {"results": [{"title": "Pax Silica explained", "url": "https://www.example.com/pax", "content": "Pax Silica is a chip pact.",
                      "published_date": "2026-12-20"},
                     {"title": "Bad", "url": "javascript:alert(1)", "content": "x"}]}


class Model:
    def __init__(self, *replies, kind="chat", search=""):
        self.replies, self.answer, self.chats, self.checks = list(replies) or ["Hm."], {"kind": kind, "search": search}, [], 0

    def __call__(self, request):
        body = json.loads(request.content or b"{}")
        if "format" in body:
            self.checks += 1
            return httpx.Response(200, json={"message": {"content": json.dumps(self.answer)}})
        self.chats.append(body["messages"])
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return httpx.Response(200, json={"message": {"content": f"[emotion: happy]\n{text}"}})


class Web:
    def __init__(self, status=200, data=FOUND):
        self.asked, self.status, self.data = [], status, data

    def __call__(self, request):
        self.asked.append((json.loads(request.content), request.headers))
        return httpx.Response(self.status, json=self.data)


def core(tmp_path, model, web=None, hermes=None, on=True):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", memory_learn=False, database_url="", library_enabled=False,
                  agent_enabled=hermes is not None, tavily_api_key="")
    write_tools_switch(cfg.db_path, on)
    client = hermes and HermesClient("http://h", "k", transport=httpx.MockTransport(hermes), sleep=lambda s: None)
    return TestClient(create_app(cfg, OllamaClient(cfg, httpx.MockTransport(model)), client,
                                 web=WebSearch("", httpx.MockTransport(web or Web()))))


DISCORD = [{"public": True, "guest": "Budi"}, {"public": True}, {"chat_only": True}]


# -- longer writing ----------------------------------------------------------------
@pytest.mark.parametrize("text", ["can you write me 2 paragraph story", "tell me a long story", "explain in detail how DNS works",
                                  "research it via internet, then give me the report", "how do I install python step by step",
                                  "where is the story", "continue", "make it longer", "buatkan cerita 2 paragraf", "jelasin lebih rinci dong",
                                  "lanjutin ceritanya", "写一个故事", "详细解释一下", "继续"])
def test_messages_that_need_a_long_answer(text):
    assert wants_long(text) and "in this one reply" in tone([text], "Loji", "Timothy")


@pytest.mark.parametrize("text", ["how are you?", "aku mau cerita", "that's a long story lol", "good morning", "lagi apa?", "你好吗",
                                  "I read a nice article today", "what's the time?"])
def test_small_talk_stays_short(text):
    assert not wants_long(text) and "one to three short sentences" in tone([text], "Loji", "Timothy")


def test_only_real_writing_has_to_be_there():
    assert must_be_written("can you write me 2 paragraph story") and must_be_written("where is the story")
    assert not must_be_written("explain in detail how DNS works") and not must_be_written("hi")


def test_sad_or_sincere_messages_keep_their_tone():
    assert "no jokes" in tone(["I failed my exam", "write me a story"], "Loji", "Timothy")


@pytest.mark.parametrize("where", [*DISCORD, {}])
def test_an_announced_story_is_asked_for_again(tmp_path, where):
    model = Model("Sure thing! Let me write you a little story.", STORY)
    with core(tmp_path, model) as c:
        r = c.post("/chat", json={"message": "can you write me 2 paragraph story", "use_tools": False, **where}).json()
    assert r["reply"] == STORY.strip() and len(model.chats) == 2
    assert "one to three short sentences" not in model.chats[0][-1]["content"]


def test_the_same_through_hermes(tmp_path):
    asked = []

    def hermes(request):
        if request.method == "POST":
            asked.append(json.loads(request.content)["input"])
            return httpx.Response(200, json={"run_id": f"r{len(asked)}"})
        if request.url.path.endswith("/events"):
            return httpx.Response(404)
        return httpx.Response(200, json={"status": "completed", "output": "[emotion: happy]\n" + (STORY if len(asked) > 1 else "On it!")})
    with core(tmp_path, Model(), hermes=hermes) as c:
        assert c.post("/chat", json={"message": "write me a story"}).json()["reply"] == STORY.strip()
    assert len(asked) == 2


# -- web search without tools --------------------------------------------------------
def test_asking_for_a_search():
    for text in ("research it via internet, then give me the report", "google it", "can you look it up", "search the web for Pax Silica",
                 "cari di internet dong", "coba cariin info soal gempa", "帮我上网查一下"):
        assert asks_to_search(text), text
    for text in ("the internet is slow today", "I was searching for my keys", "aku cari kunci", "how are you"):
        assert not asks_to_search(text), text


@pytest.mark.parametrize("where", DISCORD)
def test_discord_searches_when_asked(tmp_path, where):
    model, web = Model("It is a chip pact, says example.com.", search="Pax Silica"), Web()
    with core(tmp_path, model, web) as c:
        r = c.post("/chat", json={"message": "research it via internet", "use_tools": True, **where}).json()
    asked, headers = web.asked[0]
    assert asked["query"] == "Pax Silica" and headers["X-Tavily-Access-Mode"] == "keyless" and "Authorization" not in headers
    last = model.chats[0][-1]["content"]
    assert "Pax Silica is a chip pact." in last and "2026-12-20" in last
    assert r["links"] == [{"title": "example.com", "url": "https://www.example.com/pax"}] and r["used_tools"] is False


@pytest.mark.parametrize("where", DISCORD)
def test_her_own_source_list_is_replaced_by_the_links(tmp_path, where):
    """She wrote "[dig.watch](dig.watch)", which nobody can click, and the same site was linked three times."""
    said = "Pax Silica is a chip pact, says [example.com](example.com).\n\nSources:\n- [example.com](example.com)\n- [dig.watch](dig.watch)"
    page = FOUND["results"][0]
    web = Web(200, {"results": [page, {**page, "url": "https://example.com/2"}, {**page, "url": "https://dig.watch/a"}]})
    with core(tmp_path, Model(said, search="Pax Silica"), web) as c:
        r = c.post("/chat", json={"message": "google it", **where}).json()
    assert r["reply"] == "Pax Silica is a chip pact, says example.com."
    assert [p["url"] for p in r["links"]] == ["https://www.example.com/pax", "https://dig.watch/a"]


def test_news_is_searched_without_asking_and_chat_is_not(tmp_path):
    web = Web()
    with core(tmp_path, Model(kind="news", search="new cards"), web) as c:
        c.post("/chat", json={"message": "omg new graphics cards came out", **DISCORD[0]})
    assert web.asked[0][0]["topic"] == "news"
    web = Web()
    with core(tmp_path / "b", Model(), web) as c:
        assert c.post("/chat", json={"message": "how are you today?", **DISCORD[0]}).json()["links"] == []
    assert not web.asked


@pytest.mark.parametrize("where", DISCORD)
@pytest.mark.parametrize("on, web, says", [(False, Web(), "switched off"), (True, Web(429, {"detail": {"error": "slow down"}}), "too many"),
                                           (True, Web(500, {}), "can't reach"), (True, Web(200, {"results": []}), "found nothing")])
def test_a_failed_search_is_told_by_the_core_not_the_model(tmp_path, where, on, web, says):
    """qwen3:8b made up excuses here ("I'm busy fixing a bug")."""
    web.asked.clear()
    model = Model("I'm busy fixing a bug.", search="Pax Silica")
    with core(tmp_path, model, web, on=on) as c:
        r = c.post("/chat", json={"message": "google it", **where}).json()
        session = ("public:" if where.get("public") else "") + "default"
        kept = [m["content"] for m in c.app.state.store.recent_messages(session, 5)]
    assert says in r["reply"] and "Pax Silica" in r["reply"] and r["links"] == [] and bool(web.asked) is on
    assert not model.chats and len(kept) == 2 and kept[1] == r["reply"]


def test_a_failed_search_is_told_in_the_right_language(tmp_path):
    for n, (text, says) in enumerate({"cari di internet dong, kurs dolar hari ini": "terlalu banyak", "帮我上网查一下美元汇率": "搜索"}.items()):
        with core(tmp_path / str(n), Model(search="kurs"), Web(429, {})) as c:
            assert says in c.post("/chat", json={"message": text, **DISCORD[1]}).json()["reply"]


# -- nothing on the PC from Discord -----------------------------------------------------
@pytest.mark.parametrize("where", DISCORD)
@pytest.mark.parametrize("text", ["open notepad on my pc", "Loji, can you open Notepad?", "please shut down my computer", "tolong buka notepad dong",
                                  "matikan laptopku", "打开记事本", "hey loji close notepad"])
def test_she_never_claims_to_have_opened_something(tmp_path, where, text):
    """qwen3:8b said "Notepad's open!" although nothing could open it."""
    model = Model("Notepad's open!")
    with core(tmp_path, model) as c:
        r = c.post("/chat", json={"message": text, **where}).json()
    assert "open!" not in r["reply"] and not model.chats and r["used_tools"] is False


@pytest.mark.parametrize("text", ["how do I open notepad?", "I open notepad every day", "open the door in the story", "write a story about notepad",
                                  "start the story", "my laptop is slow", "close your eyes"])
def test_other_messages_still_go_to_the_model(tmp_path, text):
    model = Model(STORY)
    with core(tmp_path, model) as c:
        assert c.post("/chat", json={"message": text, **DISCORD[1]}).json()["reply"] == STORY.strip()


@pytest.mark.parametrize("text", ["did trump just attacked cuba?", "eh beneran trump nyerang kuba?", "gila gempa di Jepang", "听说那边打仗了",
                                  "how many people died in the flood"])
def test_grave_news(text):
    assert is_grave(text)


@pytest.mark.parametrize("text", ["did you hear about the new Nvidia cards?", "kurs dolar hari ini", "who won the match", "最新的手机", "any new star wars game?"])
def test_other_news_may_be_playful(text):
    assert not is_grave(text)


@pytest.mark.parametrize("where", DISCORD)
def test_no_jokes_about_grave_news(tmp_path, where):
    """She asked a friend "aren't you disappointed, or are you happy? 😏" about an attack."""
    for n, (text, grave) in enumerate({"did trump just attacked cuba?": True, "did you hear about the new cards?": False}.items()):
        model = Model("It was in the news.", kind="news", search="x")
        with core(tmp_path / str(n), model) as c:
            c.post("/chat", json={"message": text, **where})
        assert ("people may have been hurt" in model.chats[0][-1]["content"]) is grave
        assert not (grave and "a little playful" in model.chats[0][-1]["content"])


def test_search_words_never_contain_saved_facts(tmp_path):
    seen = []

    class Spy(Model):
        def __call__(self, request):
            seen.append(request.content.decode())
            return super().__call__(request)
    with core(tmp_path, Spy(search="x")) as c:
        c.post("/facts", json={"fact": "Lives in Bandung"})
        c.post("/chat", json={"message": "google it", **DISCORD[1]})
    assert "Bandung" not in " ".join(seen)


def test_a_key_is_used_when_there_is_one():
    web = Web()
    assert WebSearch("tvly-1", httpx.MockTransport(web)).search("x")[0].site == "example.com"
    assert web.asked[0][1]["Authorization"] == "Bearer tvly-1" and "X-Tavily-Access-Mode" not in web.asked[0][1]
    with pytest.raises(WebError) as e:
        WebSearch("tvly-1", httpx.MockTransport(Web(401, {"detail": {"error": "bad tvly-1"}}))).search("x")
    assert "tvly-1" not in str(e.value)
