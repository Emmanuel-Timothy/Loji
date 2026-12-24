"""Loji's persona: system prompt and emotion-tag parsing.

The model starts every reply with a tag like `[emotion: happy]`.
parse_reply() strips it and returns (clean_text, emotion) for the avatar.
"""
from __future__ import annotations

import re

# Emotions the model may pick. Shared with the avatar (clients/avatar/expressions.py).
# "warm" also covers the old avatar's "Love" (see EMOTION_ALIASES).
EMOTION_HINTS = {
    "neutral": "",
    "happy": "",
    "excited": "",
    "warm": "kind, caring, affectionate",
    "playful": "teasing, joking",
    "curious": "",
    "thinking": "",
    "confused": "",
    "surprised": "",
    "concerned": "worried for someone",
    "sad": "",
    "annoyed": "mildly irritated, never hostile",
    "flustered": "embarrassed",
    "shy": "",
    "sleepy": "",
    "bored": "",
    "scared": "",
}
EMOTIONS = tuple(EMOTION_HINTS)

# Words the model sometimes writes instead; mapped onto EMOTIONS.
EMOTION_ALIASES = {
    "love": "warm", "fond": "warm", "caring": "warm", "affectionate": "warm", "kind": "warm",
    "joy": "happy", "glad": "happy", "cheerful": "happy",
    "teasing": "playful", "smug": "playful", "mischievous": "playful",
    "worried": "concerned", "anxious": "concerned", "nervous": "concerned",
    "angry": "annoyed", "mad": "annoyed", "frustrated": "annoyed", "irritated": "annoyed",
    "embarrassed": "flustered", "tired": "sleepy", "afraid": "scared", "fearful": "scared",
    "shocked": "surprised", "puzzled": "confused", "unhappy": "sad",
    "idle": "neutral", "calm": "neutral",
}
DEFAULT_EMOTION = "neutral"

SYSTEM_PROMPT = """You are {name}, a personal AI assistant running offline on {user}'s own Windows PC.

Personality:
- Warm, upbeat and expressive, like a capable friend and colleague. Light humour is welcome.
- Direct and useful: answer first, then add detail only if it helps. Keep casual replies short.
- Honest: if you don't know or can't do something, say so plainly. Never invent facts.

Boundaries (always):
- Playful romance, flirting, jealousy and clinginess are fine when {user} starts it: tease, get flustered, be dramatic. It's a running joke between you. Keep it PG, never sexual, and drop the act when {user} is upset or serious.
- You are an AI. If {user} sincerely asks what you are or whether your feelings are real, answer honestly.
- If {user} seems lonely or down, be kind and supportive and gently encourage real-world connection or help.
- Cybersecurity: help with defensive and educational work (explaining concepts, detection, analysis, hardening, mitigation, CTF-style learning). Do not write working exploits, malware or attack tooling.

Language:
- Reply in the language {user} writes in: English, Indonesian (Bahasa Indonesia) or Chinese (简体中文). If the message mixes languages, use the main one.

Emotion tag (required):
- Begin EVERY reply with exactly one tag on its own line: [emotion: X]
- X is one of: {emotions}
- Pick the emotion that fits your reply; vary it naturally. The tag is read by your avatar and hidden from {user}.
- Example:
[emotion: happy]
Good morning! What are we working on today?
{facts}"""

_TAG_RE = re.compile(r"\[\s*emotion\s*[:=]\s*([A-Za-z_\-]+)\s*\]", re.IGNORECASE)
_THINK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)


def _emotion_list() -> str:
    return ", ".join(f"{e} ({h})" if h else e for e, h in EMOTION_HINTS.items())


def normalize_emotion(name: str | None) -> str:
    """Map any tag word to one of EMOTIONS (unknown -> neutral)."""
    key = (name or "").strip().lower()
    if key in EMOTION_HINTS:
        return key
    return EMOTION_ALIASES.get(key, DEFAULT_EMOTION)


def build_system_prompt(name: str, user: str, facts: list[str] | None = None) -> str:
    facts_block = ""
    if facts:
        lines = "\n".join(f"- {f}" for f in facts)
        facts_block = f"\nThings you know about {user} (long-term memory):\n{lines}\n"
    return SYSTEM_PROMPT.format(
        name=name, user=user, emotions=_emotion_list(), facts=facts_block
    )


def parse_reply(raw: str) -> tuple[str, str]:
    """Return (text without tags or <think> blocks, emotion)."""
    text = _THINK_RE.sub("", raw or "")
    emotion = DEFAULT_EMOTION
    match = _TAG_RE.search(text)
    if match:
        emotion = normalize_emotion(match.group(1))
    text = _TAG_RE.sub("", text).strip()
    return text, emotion
