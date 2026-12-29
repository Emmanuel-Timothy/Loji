"""Does this message need something from the web that is newer than the model? Then she looks it up without being asked.

An 8B model with tools often answers news from its old memory. So a quick question to the same model comes first,
and when it names something to look up, the turn asks for that search and checks that it really happened.
"""
from __future__ import annotations

import re

from .llm import OllamaClient
from .persona import reply_language

NEWS, CHANGING = "news", "changing fact"
KINDS = [NEWS, CHANGING, "lasting knowledge", "about the user", "about the assistant", "this computer", "task", "chat"]
SCHEMA = {"type": "object", "required": ["kind", "search"], "properties": {
    "kind": {"type": "string", "enum": KINDS}, "search": {"type": "string"}}}

PROMPT = """Today is {today}. {name} is the AI companion of {user}. Her own knowledge is years old. Decide what the newest message from {user} is about, so she can check the web first when her knowledge may be out of date.
kind:
- "{news}": something public that happened, came out or was announced recently or will soon: events, politics, wars, disasters, sports results, games, films, music, products, companies, celebrities, security incidents. Also when {user} only mentions it and asks nothing.
- "{changing}": a public fact that changes: prices, weather, exchange rates, who holds an office or title, newest versions, schedules, opening hours.
- "lasting knowledge": explanations, history, science, definitions, how something works.
- "about the user": {user}'s own life, plans, feelings, family, school or work.
- "about the assistant": {name} herself, how she is, what she likes, her features.
- "this computer": this PC: its memory, disk, speed, temperature, battery, apps, files or time, also when it is about "now".
- "task": writing, translating, coding, maths, or work on text in the message.
- "chat": greetings, jokes, thanks, small talk, opinions.
search: only for "{news}" and "{changing}": a short web search in the words and language of the newest message, never translated, with the names from the earlier messages when the newest one refers to them. No year unless {user} says one. Never anything private about {user}. Empty when it isn't clear what to look up, and for all other kinds."""

EXAMPLES = [
    ("did you hear about the new iphone?", NEWS, "new iPhone"),
    ("gila ya gempa kemarin di Jepang", NEWS, "gempa Jepang"),
    ("my exam yesterday was so hard", "about the user", ""),
    ("explain how a VPN works", "lasting knowledge", ""),
    ("harga emas hari ini berapa?", CHANGING, "harga emas hari ini"),
    ("听说OpenAI又发布了新模型", NEWS, "OpenAI 新模型 发布"),
    ("translate this: the president resigned today", "task", ""),
    ("is my GPU hot right now?", "this computer", ""),
    ("现在比特币多少钱？", CHANGING, "比特币 价格"),
    ("did you miss me today?", "about the assistant", ""),
]


def worth_checking(message: str) -> bool:
    return len(message) <= 1500 and (len(re.findall(r"\w+", message)) >= 2 or len(re.findall(r"[\u4e00-\u9fff]", message)) >= 3)


def what_to_search(llm: OllamaClient, message: str, past: list[dict], name: str, user: str, today: str) -> tuple[str, str]:
    """(kind, search words); the words are '' when there is nothing to look up. Raises LLMError."""
    messages = [{"role": "system", "content": PROMPT.format(name=name, user=user, today=today, news=NEWS, changing=CHANGING)}]
    for text, kind, search in EXAMPLES:
        messages += [{"role": "user", "content": f"Newest message: {text}"},
                     {"role": "assistant", "content": f'{{"kind": "{kind}", "search": "{search}"}}'}]
    before = "\n".join(f"{user if m['role'] == 'user' else name}: {' '.join(m['content'].split())[:300]}" for m in past[-4:])
    messages.append({"role": "user", "content": (f"Earlier messages:\n{before}\n\n" if before else "") + f"Newest message: {message}\n(Write the search in {reply_language(message, user)}.)"})
    answer = llm.ask_json(messages, SCHEMA) or {}
    kind, search = str(answer.get("kind", "")), " ".join(str(answer.get("search", "")).split())[:150]
    return kind, search if kind in (NEWS, CHANGING) else ""
