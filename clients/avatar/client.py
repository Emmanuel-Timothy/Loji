"""Tiny HTTP client for the Loji core (stdlib only, so the avatar can run on
any PC with plain Python later)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class CoreError(Exception):
    pass


def _b64(name: str, data: bytes | Path) -> str:
    try:
        return base64.b64encode(data if isinstance(data, bytes) else data.read_bytes()).decode("ascii")
    except OSError as e:
        raise CoreError(f"can't open {name} ({e.strerror or e})") from None


class LojiClient:
    def __init__(self, base_url: str, session_id: str = "default", token: str = "",
                 timeout: float = 330.0):
        self.base = base_url.rstrip("/")
        self.session_id = session_id
        self.token = token
        self.timeout = timeout

    def _req(self, method: str, path: str, body: dict | None = None, timeout: float | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        return json.loads(self._raw(method, path, data, timeout=timeout).decode("utf-8") or "null")

    def _raw(self, method: str, path: str, data: bytes | None = None,
             content_type: str = "application/json; charset=utf-8", timeout: float | None = None) -> bytes:
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", content_type)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail", "")
            except Exception:
                detail = ""
            if e.code in (422, 503) and isinstance(detail, str) and detail:
                raise CoreError(detail) from None   # already written for people
            raise CoreError(f"HTTP {e.code}: {detail or e.reason}") from None
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise CoreError(f"can't reach Loji core at {self.base} ({reason}). "
                            "Is `python -m loji` running?") from None

    def _q(self, **params) -> str:
        return "?" + urllib.parse.urlencode({"session_id": self.session_id, **params})

    def health(self) -> dict:
        return self._req("GET", "/health", timeout=5)

    def chat(self, message: str, use_tools: bool | None = None,
             attachments: list[tuple[str, bytes | Path]] | None = None, spoken: bool = False, **more) -> dict:
        """`attachments`: (name, bytes or a path to read). `spoken`: the reply will go out as a voice message.
        `more`: other fields of /chat, such as chat_only, public and guest."""
        body = {"message": message, "session_id": self.session_id, "use_tools": use_tools}
        body.update(more)
        if spoken:
            body["spoken"] = True
        if attachments:
            body["attachments"] = [{"name": n, "data": _b64(n, d)} for n, d in attachments]
        return self._req("POST", "/chat", body)

    def confirm(self, run_id: str, approve: bool) -> dict:
        return self._req("POST", "/chat/confirm", {"run_id": run_id, "approve": approve})

    def history(self, limit: int = 20) -> list[dict]:
        return self._req("GET", "/history" + self._q(limit=limit), timeout=10)["messages"]

    def pending(self) -> list[dict]:
        return self._req("GET", "/pending" + self._q(), timeout=10)["pending"]

    # -- what she remembers ----------------------------------------------------
    def facts(self) -> list[dict]:
        return self._req("GET", "/facts", timeout=10)["facts"]

    def forget_fact(self, fact_id: int) -> None:
        self._req("DELETE", f"/facts/{fact_id}", timeout=10)

    # -- her library -------------------------------------------------------------
    def library(self) -> dict:
        return self._req("GET", "/library", timeout=15)

    def library_scan(self) -> None:
        self._req("POST", "/library/scan", timeout=10)

    # -- voice (the speech models run in the core) -----------------------------
    def voice_status(self, size: bool = False) -> dict:
        return self._req("GET", "/voice" + ("?size=true" if size else ""), timeout=60 if size else 5)

    def voice_install(self) -> dict:
        return self._req("POST", "/voice/install", timeout=10)

    def voice_warm_up(self) -> dict:
        return self._req("POST", "/voice/warm-up", timeout=120)

    def voice_speak(self, text: str, part: int | None = None, fmt: str = "wav") -> bytes:
        """Audio of one sentence, or of everything when part is None. Empty = nothing (more) to say."""
        body = {"text": text, "part": part, "format": fmt}
        return self._raw("POST", "/voice/speak", json.dumps(body).encode("utf-8"))

    def voice_listen(self, audio: bytes) -> str:
        reply = self._raw("POST", "/voice/listen", audio, "application/octet-stream")
        return json.loads(reply.decode("utf-8"))["text"]
