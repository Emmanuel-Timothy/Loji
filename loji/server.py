"""FastAPI core. All clients (avatar, Telegram, LAN) talk to POST /chat."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .config import Config, load_config
from .db import Store
from .llm import LLMError, OllamaClient
from .persona import EMOTIONS, build_system_prompt, parse_reply


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    session_id: str = Field(default="default", min_length=1, max_length=100)


class ChatOut(BaseModel):
    reply: str
    emotion: str
    session_id: str
    message_id: int


class FactIn(BaseModel):
    fact: str = Field(min_length=1, max_length=1000)


def create_app(cfg: Config | None = None, llm: OllamaClient | None = None) -> FastAPI:
    cfg = cfg or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = Store(cfg.db_path)
        app.state.llm = llm or OllamaClient(cfg)
        yield
        app.state.store.close()
        app.state.llm.close()

    app = FastAPI(title="Loji core", version="0.2.0", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok", "model": cfg.model_name, "ollama": app.state.llm.ping(),
                "think": cfg.think, "emotions": list(EMOTIONS)}

    @app.post("/chat", response_model=ChatOut)
    async def chat(body: ChatIn):
        store: Store = app.state.store
        history = store.recent_messages(body.session_id, cfg.history_messages)
        facts = [f["fact"] for f in store.list_facts()]
        messages = [{"role": "system",
                     "content": build_system_prompt(cfg.persona_name, cfg.user_name, facts)}]
        for m in history:
            content = m["content"]
            if m["role"] == "assistant":  # show the model its own tag format
                content = f"[emotion: {m['emotion'] or 'neutral'}]\n{content}"
            messages.append({"role": m["role"], "content": content})
        messages.append({"role": "user", "content": body.message})

        try:
            result = await run_in_threadpool(app.state.llm.chat, messages)
        except LLMError as e:
            raise HTTPException(status_code=502, detail=str(e))

        text, emotion = parse_reply(result.content)
        if not text:
            text = "..."
        store.add_message(body.session_id, "user", body.message)
        msg_id = store.add_message(body.session_id, "assistant", text, emotion, result.reasoning)
        return ChatOut(reply=text, emotion=emotion, session_id=body.session_id, message_id=msg_id)

    @app.get("/history")
    def history(session_id: str = "default", limit: int = 50):
        return {"session_id": session_id,
                "messages": app.state.store.recent_messages(session_id, max(1, min(limit, 500)))}

    @app.delete("/history")
    def clear_history(session_id: str = "default"):
        return {"deleted": app.state.store.clear_session(session_id)}

    @app.get("/facts")
    def list_facts():
        return {"facts": app.state.store.list_facts()}

    @app.post("/facts")
    def add_fact(body: FactIn):
        return {"id": app.state.store.add_fact(body.fact)}

    @app.delete("/facts/{fact_id}")
    def delete_fact(fact_id: int):
        if not app.state.store.delete_fact(fact_id):
            raise HTTPException(status_code=404, detail="fact not found")
        return {"deleted": fact_id}

    return app
