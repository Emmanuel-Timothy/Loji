"""Ollama client. Uses Ollama's native /api/chat because it supports the
`think` switch (Qwen3 reasoning) and `num_ctx`, which the /v1 OpenAI
endpoint cannot set per request."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass

import httpx

from .config import Config


@dataclass
class LLMReply:
    content: str
    reasoning: str | None


class LLMError(RuntimeError):
    pass


# What this family of embedding models expects in front of a question (documents go in as they are)
QUERY_PREFIX = "Instruct: Given a question or message, retrieve passages from the user's documents that answer it\nQuery:"


class VisionMissing(LLMError):
    """The vision model isn't set up; the text says how to fix it."""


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

    def ask_json(self, messages: list[dict], schema: dict) -> dict | None:
        """A short job for the main model, answered as JSON. None when the answer isn't usable."""
        payload = {
            "model": self.cfg.model_name, "messages": messages, "stream": False, "think": False, "format": schema,
            # the same num_ctx as chat(), or Ollama would load the model again
            "options": {"num_ctx": self.cfg.num_ctx, "temperature": 0, "num_predict": 500},
        }
        try:
            r = self.http.post("/api/chat", json=payload)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach Ollama at {self.cfg.ollama_host}: {e}") from e
        if r.status_code != 200:
            raise LLMError(f"Ollama returned {r.status_code}: {r.text[:300]}")
        text = r.json().get("message", {}).get("content") or ""
        try:
            answer = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except ValueError:
            return None
        return answer if isinstance(answer, dict) else None

    def look(self, jpeg: bytes, prompt: str, last: bool = True) -> str:
        """What the vision model sees. It leaves the GPU after the last picture, so the main model
        gets its memory back (together they nearly fill 12 GB)."""
        model = self.cfg.vision_model
        if not model:
            raise VisionMissing("I can't look at pictures: no vision_model is set in config.yaml.")
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(jpeg).decode()]}],
            "stream": False,
            "keep_alive": 0 if last else "2m",
            "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 1500},
        }
        try:
            r = self.http.post("/api/chat", json=payload)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach Ollama at {self.cfg.ollama_host}: {e}") from e
        if r.status_code == 404:
            raise VisionMissing(f"I can't look at pictures yet. Install my vision model once with: ollama pull {model}")
        if r.status_code != 200:
            raise LLMError(f"The vision model failed ({r.status_code}): {r.text[:300]}")
        text = (r.json().get("message", {}).get("content") or "").strip()
        if not text:
            raise LLMError("The vision model returned nothing for that picture. Try again.")
        return text

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        """Vectors for the library. On the CPU: the main and vision models already fill the GPU."""
        model = self.cfg.library_model
        payload = {"model": model, "input": [QUERY_PREFIX + t for t in texts] if query else texts,
                   "keep_alive": "30m", "options": {"num_gpu": 0, "num_ctx": 2048}}
        try:
            r = self.http.post("/api/embed", json=payload)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach Ollama at {self.cfg.ollama_host}: {e}") from e
        if r.status_code == 404:
            raise LLMError(f"The embedding model is missing. Install it once with: ollama pull {model}")
        if r.status_code != 200:
            raise LLMError(f"The embedding model failed ({r.status_code}): {r.text[:300]}")
        vectors = r.json().get("embeddings") or []
        if len(vectors) != len(texts) or any(len(v) != 1024 for v in vectors):
            raise LLMError(f"{model} doesn't give vectors of 1024 numbers, which the library needs.")
        return vectors

    def pull(self, model: str) -> None:
        """Download a model (does nothing when it is there)."""
        try:
            r = self.http.post("/api/pull", json={"model": model, "stream": False}, timeout=3600)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach Ollama at {self.cfg.ollama_host}: {e}") from e
        if r.status_code != 200:
            raise LLMError(f"Ollama could not download {model}: {r.text[:300]}")

    def ping(self) -> bool:
        try:
            return self.http.get("/api/version", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        self.http.close()
