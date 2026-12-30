"""Hermes backend tests with a fake Hermes API server (Runs API)."""
import json
from dataclasses import replace

import httpx
from fastapi.testclient import TestClient

from loji.config import load_config
from loji.hermes import HermesClient, parse_approval
from loji.llm import OllamaClient
from loji.server import create_app


class FakeHermes:
    """Run 1 answers directly; any input containing 'delete' parks for approval."""

    def __init__(self):
        self.runs, self.posts, self.n = {}, [], 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer k"
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.method == "POST" and path == "/v1/runs":
            body = json.loads(request.content)
            self.posts.append(body)
            self.n += 1
            rid = f"run_{self.n}"
            if "delete" in body["input"]:
                self.runs[rid] = {"status": "waiting_for_approval", "polls": 0, "pending_controls": [
                    {"type": "approval", "prompt_id": "p1", "execution_generation": 3,
                     "command": "rm -r C:\\temp\\old"}]}
            else:
                self.runs[rid] = {"status": "running", "polls": 0,
                                  "output": "[emotion: excited]\nIt's 31°C in Jakarta."}
            return httpx.Response(200, json={"run_id": rid, "status": "started"})
        if request.method == "POST" and path.endswith("/approval"):
            rid = path.split("/")[3]
            body = json.loads(request.content)
            assert body["request_id"] == "p1" and body["execution_generation"] == 3
            run = self.runs[rid]
            run.pop("pending_controls")
            run["status"] = "completed"
            run["output"] = ("[emotion: happy]\nDone, folder removed." if body["choice"] == "once"
                             else "[emotion: neutral]\nOkay, I left it alone.")
            return httpx.Response(200, json={"status": "ok"})
        if request.method == "GET" and path.startswith("/v1/runs/"):
            run = self.runs[path.split("/")[3]]
            run["polls"] += 1
            if run["status"] == "running" and run["polls"] >= 2:
                run["status"] = "completed"
            return httpx.Response(200, json={"run_id": path.split("/")[3], **run})
        return httpx.Response(404)


def ollama_never(request):
    if request.url.path == "/api/version":
        return httpx.Response(200, json={})
    raise AssertionError("Ollama should not be called when tools are on")


def make(tmp_path, fake, enabled=True):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_look_up=False, agent_enabled=enabled)
    llm = OllamaClient(cfg, transport=httpx.MockTransport(ollama_never))
    h = HermesClient("http://hermes", "k", transport=httpx.MockTransport(fake), sleep=lambda s: None)
    return TestClient(create_app(cfg, llm, h))


def test_tool_reply_goes_through_hermes(tmp_path):
    fake = FakeHermes()
    with make(tmp_path, fake) as c:
        c.post("/chat", json={"message": "hi"})
        r = c.post("/chat", json={"message": "weather in Jakarta?"}).json()
        assert r == {**r, "reply": "It's 31°C in Jakarta.", "emotion": "excited", "used_tools": True}
        body = fake.posts[-1]
        assert "web_search FIRST" in body["instructions"]
        assert body["input"].startswith("weather in Jakarta?") and "Reminder" in body["input"]
        assert c.get("/history").json()["messages"][2]["content"] == "weather in Jakarta?"  # reminder not stored
        assert "[emotion: X]" in body["instructions"]          # persona sent as instructions
        assert body["conversation_history"][0] == {"role": "user", "content": "hi"}
        assert "session_id" not in body
        assert c.get("/health").json()["hermes"] is True


def test_destructive_action_needs_confirm(tmp_path):
    fake = FakeHermes()
    with make(tmp_path, fake) as c:
        r = c.post("/chat", json={"message": "delete my old temp folder"}).json()
        assert r["pending_action"] == {"run_id": "run_1", "summary": "rm -r C:\\temp\\old"}
        assert r["emotion"] == "concerned" and r["message_id"] is None
        # other messages blocked until answered
        assert c.post("/chat", json={"message": "hello?"}).status_code == 409

    with make(tmp_path, fake) as c:  # survives a restart
        assert c.get("/pending").json()["pending"][0]["run_id"] == "run_1"
        r = c.post("/chat/confirm", json={"run_id": "run_1", "approve": False}).json()
        assert r["reply"] == "Okay, I left it alone." and r["pending_action"] is None
        assert c.get("/pending").json()["pending"] == []
        roles = [m["role"] for m in c.get("/history").json()["messages"]]
        assert roles == ["user", "assistant"]
        assert c.post("/chat/confirm", json={"run_id": "run_1", "approve": True}).status_code == 404


def test_approve_runs_action(tmp_path):
    fake = FakeHermes()
    with make(tmp_path, fake) as c:
        c.post("/chat", json={"message": "delete it"})
        r = c.post("/chat/confirm", json={"run_id": "run_1", "approve": True}).json()
        assert r["reply"] == "Done, folder removed." and r["emotion"] == "happy"


def test_use_tools_false_uses_ollama(tmp_path):
    calls = []
    def ollama(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={})
        calls.append(1)
        return httpx.Response(200, json={"message": {"content": "[emotion: happy]\nhey"}})
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_look_up=False, agent_enabled=True)
    h = HermesClient("http://hermes", "k", transport=httpx.MockTransport(FakeHermes()), sleep=lambda s: None)
    with TestClient(create_app(cfg, OllamaClient(cfg, transport=httpx.MockTransport(ollama)), h)) as c:
        r = c.post("/chat", json={"message": "hi", "use_tools": False}).json()
        assert r["reply"] == "hey" and r["used_tools"] is False and calls


def test_hermes_down_falls_back_to_plain_chat(tmp_path):
    prompts = []
    def ollama(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={})
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": "[emotion: happy]\nhey"}})
    def down(request):
        raise httpx.ConnectError("refused", request=request)
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_look_up=False, agent_enabled=True)
    h = HermesClient("http://hermes", "k", transport=httpx.MockTransport(down), sleep=lambda s: None)
    with TestClient(create_app(cfg, OllamaClient(cfg, transport=httpx.MockTransport(ollama)), h)) as c:
        r = c.post("/chat", json={"message": "hi"}).json()
        assert r["reply"] == "hey" and r["used_tools"] is False
        assert "web_search" not in prompts[0]                  # doesn't claim tools it lacks
        assert len(c.get("/history").json()["messages"]) == 2


def test_parse_approval_real_hermes_1_1_shape():
    # gateway/session_pending_controls.py in Hermes 1.1.0
    run = {"pending_controls": [{"kind": "approval", "prompt_id": "p9", "execution_generation": 2,
                                 "command": "rm -r x", "description": "recursive delete",
                                 "choices": ["once", "deny"]}]}
    assert parse_approval(run) == {"request_id": "p9", "execution_generation": 2, "summary": "rm -r x"}


def test_tools_on_without_key_is_503(tmp_path):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_look_up=False, agent_enabled=True, hermes_api_key="")
    with TestClient(create_app(cfg, OllamaClient(cfg, transport=httpx.MockTransport(ollama_never)))) as c:
        assert c.post("/chat", json={"message": "hi"}).status_code == 503


def test_parse_approval_shapes():
    assert parse_approval({"pending_controls": [{"request_id": "a", "description": "x"}]})["request_id"] == "a"
    assert parse_approval({"pending_controls": [{"type": "clarify", "prompt_id": "c"}]}) is None
    assert parse_approval({}) is None
