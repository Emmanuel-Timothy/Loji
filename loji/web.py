"""Does this message need something from the web that is newer than the model? Then she looks it up without being asked.

An 8B model with tools often answers news from its old memory. So a quick question to the same model comes first,
and when it names something to look up, the turn asks for that search and checks that it really happened.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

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


# -- searching without Hermes ------------------------------------------------------------
# Discord must never reach Hermes, because its runs come with the PC and app tools. So for chats without tools the core
# searches by itself and gives the model the text. Nothing a web page says can make anything happen.
_ASKS_RE = re.compile(
    r"\b(?:google|bing) (?:it|this|that|for|about|what|who|how|when|where)\b|\blook (?:it|this|that|them|him|her) up\b|\blook up\b"
    r"|\b(?:search|research|check|browse|find|look)\b[^.!?\n]{0,40}\b(?:the )?(?:web|internet|online|google)\b"
    r"|\b(?:research|search) (?:it|this|that|about|for|on|up)\b|\b(?:do|some|a) (?:web )?(?:research|search)\b"
    r"|\b(?:cari|cek|riset|telusuri|googling|gugling)\w*\b[^.!?\n]{0,40}\b(?:internet|web|google|online|info\w*|berita)\b|\b(?:googling|gugling)\b|\briset\w*\b"
    r"|上网|网上(?:查|搜|找)|搜索|搜一下|查一下|百度一下|谷歌一下", re.IGNORECASE)
WORDS = """Today is {today}. In a chat, {user} asks {name} to search the web. Write that search: a few words in the language of the topic, with the names from the earlier messages when the newest one says "it" or "that". Leave out words such as "search" or "report", and anything private about {user}. Empty when it isn't clear what to look up."""
WORDS_SCHEMA = {"type": "object", "required": ["search"], "properties": {"search": {"type": "string"}}}
RESULTS, CHARS = 5, 1300        # how many results, and how much of each: about 2000 tokens together


class WebError(RuntimeError):
    def __init__(self, text: str, limit: bool = False):
        super().__init__(text)
        self.limit = limit      # too many searches, so trying later helps


@dataclass
class Page:
    title: str
    url: str
    text: str
    date: str = ""

    @property
    def site(self) -> str:
        return (urlsplit(self.url).hostname or "").removeprefix("www.")


def asks_to_search(message: str) -> bool:
    return bool(_ASKS_RE.search(message))


def search_words(llm: OllamaClient, message: str, past: list[dict], name: str, user: str, today: str) -> str:
    """What to look up when a search was asked for; '' when that isn't clear. Raises LLMError."""
    before = "\n".join(f"{user if m['role'] == 'user' else name}: {' '.join(m['content'].split())[:400]}" for m in past[-6:])
    answer = llm.ask_json([
        {"role": "system", "content": WORDS.format(today=today, name=name, user=user)},
        {"role": "user", "content": (f"Earlier messages:\n{before}\n\n" if before else "") + f"Newest message: {message[:1500]}"}], WORDS_SCHEMA)
    return " ".join(str((answer or {}).get("search", "")).split())[:150]


class WebSearch:
    """Tavily's search. Works without an account, with a limit; TAVILY_API_KEY in .env uses your own (free) one."""

    def __init__(self, key: str = "", transport: httpx.BaseTransport | None = None):
        self.key = key
        login = {"Authorization": f"Bearer {key}"} if key else {"X-Tavily-Access-Mode": "keyless"}
        self.http = httpx.Client(base_url="https://api.tavily.com", timeout=25, transport=transport, headers=login)

    def search(self, words: str, news: bool = False, deep: bool = False) -> list[Page]:
        body = {"query": words, "max_results": RESULTS, "topic": "news" if news else "general", "safe_search": True,
                "search_depth": "advanced" if deep else "basic", "include_published_date": True}
        try:
            r = self.http.post("/search", json=body)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise WebError(f"web search failed: {type(e).__name__}") from None
        if r.status_code != 200:
            wait = r.headers.get("Retry-After")
            raise WebError(f"web search answered {r.status_code}{f' (try again in {wait} s)' if wait else ''}: {str(data)[:200]}"
                           .replace(self.key or "\0", "<key>"), limit=r.status_code in (429, 432, 433))
        pages = []
        for p in data.get("results") or []:
            url, text = str(p.get("url") or ""), " ".join(str(p.get("content") or "").split())
            if text and re.match(r"https?://[^\s<>]+$", url):
                pages.append(Page(" ".join(str(p.get("title") or "").split())[:150], url, text[:CHARS], str(p.get("published_date") or "")[:16]))
        return pages[:RESULTS]

    def close(self) -> None:
        self.http.close()


_SOURCE_LIST_RE = re.compile(r"\n+[*_#\s]*(?:sources?|references?|sumber|links?|来源|参考)[*_\s]*[:：][*_]*\s*\n(?:\s*(?:[-*•]|\d+\.)[^\n]*(?:\n|$))+\s*$", re.IGNORECASE)


def without_own_links(text: str) -> str:
    """Her replies without the source list and links she typed herself: those lead nowhere, the real ones go below."""
    return re.sub(r"\[([^\]\n]+)\]\([^)\s]*\)", r"\1", _SOURCE_LIST_RE.sub("", text)).strip() or text


def render_pages(pages: list[Page]) -> str:
    return "\n\n".join(f"{n}. {p.title} ({p.site}{', ' + p.date if p.date else ''})\n{p.text}" for n, p in enumerate(pages, 1))
