"""Hermes Agent client (tools backend). Uses the Runs API so dangerous
actions park in `waiting_for_approval` and Loji can ask Timothy first.

Docs: https://hermesagent.com/docs/user-guide/features/api-server
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

import httpx

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


class HermesError(RuntimeError):
    pass


class HermesUnavailable(HermesError):
    """Hermes isn't running: nothing was sent, so the turn can safely run without tools."""


@dataclass
class RunResult:
    run_id: str
    status: str                      # completed | waiting_for_approval
    output: str = ""
    approval: dict | None = None     # {request_id, execution_generation, summary}
    raw: dict = field(default_factory=dict)
    tools: list[str] | None = None   # tools it called; None = not known


def _first(d: dict, *keys, default=None):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return default


def parse_approval(run: dict) -> dict | None:
    controls = run.get("pending_controls") or []
    if isinstance(controls, dict):
        controls = controls.get("items") or controls.get("data") or [controls]
    for c in controls:
        if not isinstance(c, dict):
            continue
        kind = str(c.get("type") or c.get("kind") or "approval").lower()
        if "clarify" in kind:
            continue
        rid = _first(c, "request_id", "prompt_id", "id")
        if rid is None:
            continue
        summary = _first(c, "command", "description", "summary", "message", "title", "prompt",
                         default="(no description)")
        return {"request_id": rid, "execution_generation": c.get("execution_generation"),
                "summary": str(summary)[:500]}
    return None


class HermesClient:
    def __init__(self, base_url: str, api_key: str, model: str | None = None,
                 timeout_seconds: float = 300, poll_seconds: float = 1.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        if not api_key:
            raise HermesError("HERMES_API_KEY is not set in .env")
        self.model = model
        self.timeout = timeout_seconds
        self.poll = poll_seconds
        self.sleep = sleep
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=30, transport=transport,
                                 headers={"Authorization": f"Bearer {api_key}"})

    def _req(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.http.request(method, path, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise HermesUnavailable(f"Cannot reach Hermes at {self.http.base_url}: {e}") from e
        except httpx.HTTPError as e:
            raise HermesError(f"Cannot reach Hermes at {self.http.base_url}: {e}") from e
        if r.status_code >= 400:
            raise HermesError(f"Hermes {method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def ping(self) -> bool:
        try:
            return self.http.get("/health", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def start(self, user_input: str, instructions: str, history: list[dict]) -> RunResult:
        # No session_id: Loji's SQLite history is the single source of truth.
        body = {"input": user_input, "instructions": instructions}
        if history:
            body["conversation_history"] = history
        if self.model:
            body["model"] = self.model
        run = self._req("POST", "/v1/runs", json=body)
        run_id = run.get("run_id") or run.get("id")
        if not run_id:
            raise HermesError(f"Hermes returned no run_id: {run}")
        tools: list[str] = []
        followed = threading.Event()
        watcher = threading.Thread(target=self._follow, args=(run_id, tools, followed), daemon=True)
        watcher.start()
        result = self.wait(run_id)
        watcher.join(2)      # the stream ends with the run
        result.tools = list(tools) if followed.is_set() else None
        return result

    def _follow(self, run_id: str, tools: list[str], followed: threading.Event) -> None:
        """Note which tools a run calls, from its event stream. Best effort: the answer never depends on it."""
        try:
            with self.http.stream("GET", f"/v1/runs/{run_id}/events", timeout=self.timeout) as r:
                if r.status_code != 200:
                    return
                followed.set()
                name = ""
                for line in r.iter_lines():
                    if line.startswith("event:"):
                        name = line[6:].strip()
                    elif line.startswith("data:"):
                        try:
                            data = json.loads(line[5:])
                        except ValueError:
                            continue
                        if isinstance(data, dict) and "tool.started" in (name, data.get("event"), data.get("type")):
                            tools.append(str(data.get("tool") or data.get("name") or ""))
                    elif not line:
                        name = ""
        except (httpx.HTTPError, RuntimeError):
            pass

    def approve(self, run_id: str, approval: dict, allow: bool) -> RunResult:
        self._req("POST", f"/v1/runs/{run_id}/approval", json={
            "request_id": approval["request_id"],
            "execution_generation": approval.get("execution_generation"),
            "choice": "once" if allow else "deny",
        })
        return self.wait(run_id)

    def wait(self, run_id: str) -> RunResult:
        deadline = time.monotonic() + self.timeout
        while True:
            run = self._req("GET", f"/v1/runs/{run_id}")
            status = run.get("status", "unknown")
            if status == "completed":
                return RunResult(run_id, status, output=str(run.get("output") or ""), raw=run)
            if status == "waiting_for_approval":
                approval = parse_approval(run)
                if approval:
                    return RunResult(run_id, status, approval=approval, raw=run)
            elif status in TERMINAL:
                raise HermesError(f"Hermes run {run_id} {status}: {run.get('error') or run.get('output') or ''}")
            if time.monotonic() > deadline:
                try:
                    self._req("POST", f"/v1/runs/{run_id}/stop")
                finally:
                    raise HermesError(f"Hermes run {run_id} timed out after {self.timeout:.0f}s")
            self.sleep(self.poll)

    def close(self) -> None:
        self.http.close()
