"""Ollama client. Uses Ollama's native /api/chat because it supports the
`think` switch (Qwen3 reasoning) and `num_ctx`, which the /v1 OpenAI
endpoint cannot set per request."""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from .config import Config


@dataclass
class LLMReply:
    content: str
    reasoning: str | None


class LLMError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, cfg: Config, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.http = httpx.Client(base_url=cfg.ollama_host, timeout=cfg.timeout_seconds,
                                 transport=transport)

    def chat(self, messages: list[dict]) -> LLMReply:
        payload = {
            "model": self.cfg.model_name,
            "messages": messages,
            "stream": False,
            "think": self.cfg.think,
            "options": {"num_ctx": self.cfg.num_ctx, "temperature": self.cfg.temperature},
        }
        try:
            r = self.http.post("/api/chat", json=payload)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach Ollama at {self.cfg.ollama_host}: {e}") from e
        if r.status_code != 200:
            raise LLMError(f"Ollama returned {r.status_code}: {r.text[:300]}")
        msg = r.json().get("message", {})
        return LLMReply(content=msg.get("content", ""), reasoning=msg.get("thinking") or None)

    def ping(self) -> bool:
        try:
            return self.http.get("/api/version", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        self.http.close()
