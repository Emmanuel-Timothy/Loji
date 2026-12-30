"""Looking up recent things by herself: Hermes and the model are faked."""
import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from loji.config import load_config
from loji.hermes import HermesClient
from loji.llm import OllamaClient
from loji.server import create_app
from loji.web import what_to_search, worth_checking


class Model:
    """Says what the message is about; plain replies are always the same."""
    def __init__(self, kind="news", search="Nvidia graphics cards"):
        self.answer, self.checks, self.chats = {"kind": kind, "search": search}, [], []

    def __call__(self, request):
        body = json.loads(request.content or b"{}")
        if "format" in body:
            self.checks.append(body["messages"])
            return httpx.Response(200, json={"message": {"content": json.dumps(self.answer)}})
        self.chats.append(body["messages"][-1]["content"])
        return httpx.Response(200, json={"message": {"content": "[emotion: happy]\nHm, tell me more."}})


class Hermes:
    """`tools`: what each run calls, one list per run. None = no event stream."""
    def __init__(self, *tools):
        self.tools, self.inputs = tools, []

    def __call__(self, request):
        path = request.url.path
        if request.method == "POST":
            self.inputs.append(json.loads(request.content)["input"])
            return httpx.Response(200, json={"run_id": f"r{len(self.inputs)}"})
        n = int(path.split("/")[3][1:])
        if path.endswith("/events"):
            tools = self.tools[n - 1]
            if tools is None:
                return httpx.Response(404)
            lines = "".join(f'event: tool.started\ndata: {json.dumps({"event": "tool.started", "tool": t})}\n\n' for t in tools)
            return httpx.Response(200, text=lines + ": keepalive\n\nevent: run.completed\ndata: {}\n\n")
        return httpx.Response(200, json={"status": "completed", "output": f"[emotion: excited]\nAnswer {n} from example.com."})


def core(tmp_path, model, hermes=None, **changes):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", memory_learn=False, database_url="",
                  agent_enabled=hermes is not None, **changes)
    client = hermes and HermesClient("http://h", "k", transport=httpx.MockTransport(hermes), sleep=lambda s: None)
    return TestClient(create_app(cfg, OllamaClient(cfg, httpx.MockTransport(model)), client))


NEWS = {"message": "omg Nvidia just announced new graphics cards"}


def test_news_is_searched_without_asking(tmp_path):
    hermes = Hermes(["web_search", "web_extract"])
    with core(tmp_path, Model(), hermes) as c:
        assert c.post("/chat", json=NEWS).json()["reply"] == "Answer 1 from example.com."
        assert 'web_search with "Nvidia graphics cards"' in hermes.inputs[0]
        assert c.get("/history").json()["messages"][0]["content"] == NEWS["message"]


def test_asked_once_more_when_she_did_not_search(tmp_path):
    hermes = Hermes([], [])
    with core(tmp_path, Model(), hermes) as c:
        assert c.post("/chat", json=NEWS).json()["reply"] == "Answer 2 from example.com."
        assert len(hermes.inputs) == 2 and "without searching" in hermes.inputs[1]


def test_unknown_tools_are_not_asked_again(tmp_path):
    hermes = Hermes(None)
    with core(tmp_path, Model(), hermes) as c:
        assert c.post("/chat", json=NEWS).json()["reply"] == "Answer 1 from example.com."
        assert len(hermes.inputs) == 1


def test_his_own_life_is_not_searched(tmp_path):
    hermes = Hermes([])
    with core(tmp_path, Model("about the user", "Timothy exam"), hermes) as c:
        c.post("/chat", json={"message": "my exam yesterday was hard"})
        assert "is out of date" not in hermes.inputs[0] and len(hermes.inputs) == 1


def test_without_the_web_she_says_so(tmp_path):
    model = Model()
    with core(tmp_path, model) as c:
        c.post("/chat", json=NEWS)
        assert "can't check the web right now" in model.chats[0] and "Call web_search" not in model.chats[0]
        model.checks.clear()
        for where in ({"chat_only": True}, {"public": True}):       # Discord, with the internet switch off
            asked = len(model.chats)
            reply = c.post("/chat", json={**NEWS, **where}).json()["reply"]
            assert "switched off" in reply and len(model.chats) == asked and model.checks     # said by the core


def test_switched_off_in_the_config(tmp_path):
    model, hermes = Model(), Hermes([])
    with core(tmp_path, model, hermes, agent_look_up=False) as c:
        c.post("/chat", json=NEWS)
        assert not model.checks and len(hermes.inputs) == 1


@pytest.mark.parametrize("answer", [{}, {"kind": "chat", "search": "x"}, {"kind": "news"}])
def test_unusable_answers_mean_no_search(answer):
    cfg, model = load_config(), Model()
    model.answer = answer
    past = [{"role": "user", "content": "the F1\nrace"}, {"role": "assistant", "content": "Fun!"}]
    assert what_to_search(OllamaClient(cfg, httpx.MockTransport(model)), "who won?", past, "Loji", "Timothy", "today")[1] == ""
    asked = model.checks[0][-1]["content"]
    assert "Timothy: the F1 race\nLoji: Fun!" in asked and "search in English" in asked


def test_worth_checking():
    assert worth_checking("who won?") and worth_checking("今天新闻") and not worth_checking("hi") and not worth_checking("a b " * 600)
