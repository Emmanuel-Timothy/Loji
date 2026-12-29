"""Offline tests: Ollama is mocked, so these run without a GPU."""
import json
from dataclasses import replace

import httpx
from fastapi.testclient import TestClient

from loji.config import load_config
from loji.llm import OllamaClient
from loji.persona import build_system_prompt, parse_reply
from loji.server import create_app


def fake_ollama(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        body = json.loads(request.content)
        calls.append(body)
        last = body["messages"][-1]["content"]
        return httpx.Response(200, json={"message": {
            "role": "assistant",
            "content": f"[emotion: happy]\nYou said: {last}",
            "thinking": "hmm",
        }})
    return httpx.MockTransport(handler)


def make_client(tmp_path, calls):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_enabled=False)
    llm = OllamaClient(cfg, transport=fake_ollama(calls))
    return TestClient(create_app(cfg, llm))


def test_parse_reply():
    assert parse_reply("[emotion: Excited]\nHi!") == ("Hi!", "excited")
    assert parse_reply("<think>x</think>[emotion: sad] oh no") == ("oh no", "sad")
    assert parse_reply("no tag") == ("no tag", "neutral")
    assert parse_reply("[emotion: banana] hm") == ("hm", "neutral")
    assert parse_reply("[emotion: love] aw") == ("aw", "love")
    assert parse_reply("[emotion: sulking] hmph") == ("hmph", "pouty")   # alias
    assert parse_reply("[emotion: Worried]\nhm") == ("hm", "concerned")
    assert parse_reply("[emotion: flustered] eh") == ("eh", "flustered")


def test_system_prompt_rules():
    p = build_system_prompt("Loji", "Timothy", ["Likes CTFs"])
    assert "never sexual" in p and "Indonesian" in p and "Chinese" in p
    assert "Likes CTFs" in p and "[emotion: X]" in p
    assert "warm (kind, caring, affectionate)" in p
    assert "never at the user" in p and "{user}" not in p
    assert "real voice" not in p and "real voice" in build_system_prompt("Loji", "Timothy", voice=True)


def test_she_knows_when_her_reply_is_spoken(tmp_path, monkeypatch):
    calls = []
    with make_client(tmp_path, calls) as c:
        c.post("/chat", json={"message": "hi", "spoken": True})      # voice not installed: no false promise
        assert calls[-1]["messages"][-1]["content"] == "hi" and "real voice" not in calls[-1]["messages"][0]["content"]
        monkeypatch.setattr("loji.server.all_installed", lambda d: True)
        c.post("/chat", json={"message": "hi", "spoken": True})
        sent = calls[-1]["messages"]
        assert "real voice" in sent[0]["content"] and "voice message in your own voice" in sent[-1]["content"]
        assert c.get("/history").json()["messages"][-2]["content"] == "hi"
        c.post("/chat", json={"message": "Give me audio practice Chinese"})
        assert "copied exactly" in calls[-1]["messages"][-1]["content"]


def test_conversation_survives_restart(tmp_path):
    calls = []
    with make_client(tmp_path, calls) as c:
        r = c.post("/chat", json={"message": "my name is Timothy"}).json()
        assert r["emotion"] == "happy" and r["reply"] == "You said: my name is Timothy"
        assert calls[0]["think"] is False and calls[0]["options"]["num_ctx"] == 16384

    # new app + new connection = simulated server restart
    with make_client(tmp_path, calls) as c:
        hist = c.get("/history").json()["messages"]
        assert [m["role"] for m in hist] == ["user", "assistant"]
        c.post("/chat", json={"message": "what is my name?"})
        sent = calls[-1]["messages"]
        assert sent[0]["role"] == "system"
        assert sent[1] == {"role": "user", "content": "my name is Timothy"}
        assert sent[2]["content"].startswith("[emotion: happy]")
        assert sent[-1]["content"] == "what is my name?"


def test_sessions_and_facts(tmp_path):
    calls = []
    with make_client(tmp_path, calls) as c:
        c.post("/chat", json={"message": "a", "session_id": "telegram"})
        assert c.get("/history").json()["messages"] == []
        fid = c.post("/facts", json={"fact": "Timothy lives in Jakarta"}).json()["id"]
        c.post("/chat", json={"message": "what do you know about me?"})
        assert "Timothy lives in Jakarta" in calls[-1]["messages"][0]["content"]
        assert c.delete(f"/facts/{fid}").status_code == 200
        assert c.delete("/history", params={"session_id": "telegram"}).json()["deleted"] == 2


def test_ollama_down_returns_502(tmp_path):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_enabled=False)
    def boom(request):
        raise httpx.ConnectError("refused")
    with TestClient(create_app(cfg, OllamaClient(cfg, transport=httpx.MockTransport(boom)))) as c:
        r = c.post("/chat", json={"message": "hi"})
        assert r.status_code == 502
        assert c.get("/history").json()["messages"] == []
