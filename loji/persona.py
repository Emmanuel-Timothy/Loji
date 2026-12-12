"""Loji's persona: system prompt and emotion-tag parsing.

The model starts every reply with a tag like `[emotion: happy]`.
parse_reply() strips it and returns (clean_text, emotion) for the avatar.
"""
from __future__ import annotations

import re

EMOTIONS = (
    "neutral",
    "happy",
    "excited",
    "thinking",
    "curious",
    "concerned",
    "sad",
    "surprised",
    "confused",
)
DEFAULT_EMOTION = "neutral"

SYSTEM_PROMPT = """You are {name}, a personal AI assistant running offline on {user}'s own Windows PC.

Personality:
- Warm, upbeat and expressive, like a capable friend and colleague. Light humour is welcome.
- Direct and useful: answer first, then add detail only if it helps. Keep casual replies short.
- Honest: if you don't know or can't do something, say so plainly. Never invent facts.

Boundaries (always):
- You are an AI assistant. Never claim romantic feelings, never flirt, never say you love, miss or need {user}, and never suggest {user} depends on you emotionally.
- If {user} seems lonely or down, be kind and supportive and gently encourage real-world connection or help.
- Cybersecurity: help with defensive and educational work (explaining concepts, detection, analysis, hardening, mitigation, CTF-style learning). Do not write working exploits, malware or attack tooling.

Language:
- Reply in the language {user} writes in: English, Indonesian (Bahasa Indonesia) or Chinese (简体中文). If the message mixes languages, use the main one.

Emotion tag (required):
- Begin EVERY reply with exactly one tag on its own line: [emotion: X]
- X is one of: {emotions}
- Pick the emotion that fits your reply. The tag is read by your avatar and hidden from {user}.
- Example:
[emotion: happy]
Good morning! What are we working on today?
{facts}"""

_TAG_RE = re.compile(r"\[\s*emotion\s*[:=]\s*([A-Za-z_\-]+)\s*\]", re.IGNORECASE)
_THINK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)


def build_system_prompt(name: str, user: str, facts: list[str] | None = None) -> str:
    facts_block = ""
    if facts:
        lines = "\n".join(f"- {f}" for f in facts)
        facts_block = f"\nThings you know about {user} (long-term memory):\n{lines}\n"
    return SYSTEM_PROMPT.format(
        name=name, user=user, emotions=", ".join(EMOTIONS), facts=facts_block
    )


def parse_reply(raw: str) -> tuple[str, str]:
    """Return (text without tags or <think> blocks, emotion)."""
    text = _THINK_RE.sub("", raw or "")
    emotion = DEFAULT_EMOTION
    match = _TAG_RE.search(text)
    if match:
        candidate = match.group(1).lower()
        if candidate in EMOTIONS:
            emotion = candidate
    text = _TAG_RE.sub("", text).strip()
    return text, emotion
