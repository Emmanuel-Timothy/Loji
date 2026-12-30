"""Load config.yaml (+ .env). Paths resolve relative to the repo root."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    model_name: str
    ollama_host: str
    think: bool
    num_ctx: int
    temperature: float
    timeout_seconds: float
    host: str
    port: int
    db_path: Path
    history_messages: int
    persona_name: str
    user_name: str
    memory_learn: bool = True
    memory_learn_after: float = 20
    memory_facts: int = 40
    agent_enabled: bool = False
    agent_look_up: bool = True
    hermes_url: str = "http://127.0.0.1:8642"
    hermes_api_key: str = ""
    tavily_api_key: str = ""
    agent_timeout_seconds: float = 300
    agent_poll_seconds: float = 1.0
    vision_model: str = "qwen3-vl:4b-instruct"
    vision_max_scans: int = 4
    attachment_tokens: int = 6000
    library_enabled: bool = True
    library_folder: Path = ROOT / "data" / "library"
    library_model: str = "qwen3-embedding:0.6b"
    library_passages: int = 5
    library_min_similarity: float = 0.4
    library_port: int = 54329
    database_url: str = ""      # his own PostgreSQL instead of the one in data/postgres
    voice_speaker: int = 0
    voice_speed: float = 1.05
    voice_chinese_speed: float = 0.9
    voice_threads: int = 4
    voice_pitch: float = 1.0
    voice_chinese_pitch: float = 1.0

    @property
    def voice_dir(self) -> Path:
        """Speech models (downloaded once, git-ignored)."""
        return self.db_path.parent / "voice"

    @property
    def postgres_dir(self) -> Path:
        """Loji's own PostgreSQL: programs, data and password (git-ignored)."""
        return self.db_path.parent / "postgres"

    @property
    def voice_switch(self) -> Path:
        return self.db_path.parent / "voice.json"


def load_config(path: str | os.PathLike | None = None) -> Config:
    load_dotenv(ROOT / ".env")
    cfg_path = Path(path or os.getenv("LOJI_CONFIG", ROOT / "config.yaml"))
    if not cfg_path.is_absolute():
        cfg_path = ROOT / cfg_path
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    m, s, mem, p, a, v = (raw.get(k, {}) or {} for k in ("model", "server", "memory", "persona", "agent", "voice"))
    att = raw.get("attachments", {}) or {}
    lib = raw.get("library", {}) or {}
    db_path = Path(mem.get("db_path", "data/loji.db"))
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    return Config(
        model_name=m.get("name", "qwen3:8b"),
        ollama_host=m.get("ollama_host", "http://localhost:11434").rstrip("/"),
        think=bool(m.get("think", False)),
        num_ctx=int(m.get("num_ctx", 16384)),
        temperature=float(m.get("temperature", 0.7)),
        timeout_seconds=float(m.get("timeout_seconds", 180)),
        host=s.get("host", "127.0.0.1"),
        port=int(s.get("port", 8765)),
        db_path=db_path,
        history_messages=int(mem.get("history_messages", 20)),
        memory_learn=bool(mem.get("learn", True)),
        memory_learn_after=float(mem.get("learn_after_seconds", 20)),
        memory_facts=int(mem.get("facts_in_prompt", 40)),
        persona_name=p.get("name", "Loji"),
        user_name=p.get("user_name", "Timothy"),
        agent_enabled=bool(a.get("enabled", False)),
        agent_look_up=bool(a.get("look_up_news", True)),
        hermes_url=a.get("hermes_url", "http://127.0.0.1:8642"),
        hermes_api_key=os.getenv("HERMES_API_KEY", ""),
        tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
        agent_timeout_seconds=float(a.get("timeout_seconds", 300)),
        agent_poll_seconds=float(a.get("poll_seconds", 1.0)),
        vision_model=str(att.get("vision_model") or ""),
        vision_max_scans=int(att.get("max_scanned_pages", 4)),
        attachment_tokens=int(att.get("max_tokens", 6000)),
        library_enabled=bool(lib.get("enabled", True)),
        library_folder=ROOT / Path(lib.get("folder") or "data/library").expanduser(),
        library_model=str(lib.get("model") or "qwen3-embedding:0.6b"),
        library_passages=int(lib.get("passages", 5)),
        library_min_similarity=float(lib.get("min_similarity", 0.4)),
        library_port=int(lib.get("port", 54329)),
        database_url=os.getenv("LOJI_DATABASE_URL", ""),
        voice_speaker=int(v.get("speaker", 0)),
        voice_speed=float(v.get("speed", 1.05)),
        voice_chinese_speed=float(v.get("chinese_speed", 0.9)),
        voice_threads=int(v.get("threads", 4)),
        voice_pitch=float(v.get("pitch", 1.0)),
        voice_chinese_pitch=float(v.get("chinese_pitch", 1.0)),
    )
