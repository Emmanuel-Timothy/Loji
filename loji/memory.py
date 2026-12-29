"""Long-term memory: Loji picks up lasting facts about her user from chats by herself.

After a reply the user's message waits in the to_learn table. Once the chat has been quiet for a
moment, a background thread asks the model which lasting facts are in it. An 8B model invents small
things, so the code checks every answer:
- the quote it gives must be in the message, otherwise nothing is saved;
- if the sentence it wrote says more than the message, the quote itself is saved instead;
- dates like "on Friday" are worked out here, not by the model.
Before a reply, a second small job picks the facts that fit the message. With all of them in her
prompt she offered nasi goreng and her user's cat in every other reply.
Only private chats end up in to_learn: the core queues them itself, so nothing else is ever read.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
import time
import unicodedata

from .config import Config
from .db import Store
from .llm import LLMError, OllamaClient
from .persona import is_upset

log = logging.getLogger("uvicorn.error")

MAX_MESSAGE = 1000      # longer ones are mostly pasted text, which isn't about the user
MAX_FACT = 200
MAX_PER_MESSAGE = 3
OLD_EVENT = 14          # days after which a past event is the first to leave a full prompt

LEARN_PROMPT = """You look after the long-term memory of {name}, the AI companion of {user}. Read the newest message from {user} and pick the lasting facts about {user} in it: things a close friend would still want to know in a month.

Worth saving: family, friends and pets, where {user} lives, school and work, birthday, favourite things, likes and dislikes, hobbies, allergies, goals, projects, habits, and important plans such as an exam or a trip.

A message can mix a fact with a question, a request or a complaint: then save the fact, also when it is only a few words at the end. When {user} asks {name} to remember something about {user}, always save it.

Most messages have nothing worth saving. Then answer {{"facts": []}}. Never save:
- questions, requests and commands ("open Spotify", "search the weather", "teach me Chinese")
- what {user} feels, does, eats or watches just now ("I'm tired", "I'm hungry", "I'm back")
- jokes, teasing or flirting with {name}, and anything about {name} ("I like your new voice", "you're my wife")
- guesses, "if", "maybe" and "imagine", stories, song lines, and words to type, translate or send
- what {name} said, unless {user} clearly agrees
- passwords, codes and numbers of cards or accounts

For each fact give:
- quote: the words that say it, copied exactly from the newest message
- fact: one short sentence that starts with "{user}", in the same language as the message. Add nothing that {user} did not say, no reasons and no guesses.
- replaces: the number of the known fact that is no longer true because of this one, otherwise 0

Skip what is already in the known facts.

Examples (not about {user}):
"I'm so tired today" -> {{"facts": []}}
"can you check if my wifi is slow?" -> {{"facts": []}}
"type I love my cat in notepad" -> {{"facts": []}}
"btw my sister Dewi just started college in Bandung, anyway what's 5+5" -> {{"facts": [{{"quote": "my sister Dewi just started college in Bandung", "fact": "{user}'s sister Dewi goes to college in Bandung.", "replaces": 0}}]}}
"help me fix this css please, I'm making a website for my mom's bakery" -> {{"facts": [{{"quote": "I'm making a website for my mom's bakery", "fact": "{user} is making a website for {user}'s mom's bakery.", "replaces": 0}}]}}
"rekomendasi film dong, aku takut film horor" -> {{"facts": [{{"quote": "aku takut film horor", "fact": "{user} takut film horor.", "replaces": 0}}]}}
"any idea what my boyfriend Rio would want for his birthday? he collects vinyl" -> {{"facts": [{{"quote": "my boyfriend Rio would want for his birthday? he collects vinyl", "fact": "{user}'s boyfriend Rio collects vinyl.", "replaces": 0}}]}}
"aku nggak suka durian" -> {{"facts": [{{"quote": "aku nggak suka durian", "fact": "{user} nggak suka durian.", "replaces": 0}}]}}
"我下周五有面试" -> {{"facts": [{{"quote": "我下周五有面试", "fact": "{user}下周五有面试。", "replaces": 0}}]}}"""

LEARN_MESSAGE = """Known facts:
{known}

{name} said before: {before}

Newest message from {user}: {message}"""

LEARN_SCHEMA = {
    "type": "object", "required": ["facts"],
    "properties": {"facts": {"type": "array", "items": {
        "type": "object", "required": ["quote", "fact", "replaces"],
        "properties": {"quote": {"type": "string"}, "fact": {"type": "string"}, "replaces": {"type": "integer"}}}}},
}

RECALL_PROMPT = """{name} is the AI companion of {user}. Below are facts she remembers about {user}. Which of them does she need for a good answer to the newest message?
Choose a fact only if the message asks about it, or if it is about the same topic: favourite food when {user} asks what to eat, hobbies when {user} is bored, an exam when {user} talks about studying. Choose at most 3.
For greetings, small talk, questions about {name} and general questions choose none. The message may be in another language than the facts.
Answer with the numbers: {{"use": [2]}}, or {{"use": []}} for none."""

RECALL_MESSAGE = """Facts:
{known}

{name} said before: {before}

Newest message from {user}: {message}"""

RECALL_SCHEMA = {"type": "object", "required": ["use"],
                 "properties": {"use": {"type": "array", "items": {"type": "integer"}}}}

# On a message that asks about the user, when tools are on: she searched the web for "when is my exam?"
FROM_MEMORY = ("\n\n[Not from {user}: you remember this about {user}:\n{facts}\n"
               "If it answers the message, answer from it and don't search. Don't mention this note.]")

FORGET_PROMPT = """{user} may be asking {name}, an AI companion, to forget something she has saved. Which saved facts does {user} want deleted? Choose only facts that the newest message clearly means. "Forget it" and "forget that" often just mean "never mind": then choose none. If you are not sure, choose none. The message may be in another language than the facts: "adikku" or "我弟弟" can mean the fact about a brother or sister, "lupain" means "forget".
Answer with the numbers: {{"delete": [3]}}, or {{"delete": []}} for none."""

FORGET_MESSAGE = """Saved facts:
{known}

The chat so far:
{before}

Newest message from {user}: {message}"""

FORGET_SCHEMA = {"type": "object", "required": ["delete"],
                 "properties": {"delete": {"type": "array", "items": {"type": "integer"}}}}

# Added to the message when the user asked her to forget something, so she says what really happened.
FORGOT = ("\n\n[Not from {user}: you just deleted this from your saved memory, for good:\n{facts}\n"
          "Tell {user} briefly that it's gone. Write in {language}. Don't mention this note.]")
NOT_FORGOTTEN = ("\n\n[Not from {user}: nothing was deleted from your saved memory, because no saved fact clearly matches. "
                 "If {user} wanted you to forget something, say that you found nothing saved about it, and that {user} can delete "
                 "memories under \"What she remembers\" in the Loji control window. Otherwise just answer. "
                 "Write in {language}. Don't mention this note.]")

_ABOUT_ME = re.compile(r"\b(?:i|i['’]?m|i['’]?ve|i['’]?d|i['’]?ll|im|ive|me|my|mine|we|our|us|aku|saya|gue|gua|gw|kami|kita|"
                       r"ku\w{3,}|\w{3,}ku|namaku|punyaku)\b|[我咱俺]", re.IGNORECASE)
_SECRET = re.compile(r"passwords?|passcode|\bpwd\b|\bpin\b|\botp\b|\bcvv\b|api key|secret key|private key|seed phrase|\btoken\b|kata sandi|sandi\b|"
                     r"密码|验证码|卡号|(?:\d[ -]?){9,}", re.IGNORECASE)
_NEGATIVE = re.compile(r"\b(?:not|no|never|none|nothing|cannot|without|hates?|dislikes?|tidak|tak|nggak|enggak|ngga|gak|ga|kagak|bukan|belum|jangan|"
                       r"tanpa|benci)\b|n['’]t\b|\b(?:dont|doesnt|cant|didnt|isnt|wont)\b|[不没未别无]|讨厌", re.IGNORECASE)
_FORGET = re.compile(r"\b(?:(?<!i )(?<!always )forget|erase|delete|remove|stop remembering|don['’]?t (?:remember|save)|lupakan|lupain|hapus|hapusin)\b|(?<![我都又])忘(?:了|掉|记)|别记|不要记|删(?:掉|除|了)",
                     re.IGNORECASE)
_REMEMBER = re.compile(r"\b(?:don['’]?t|do not|never|won['’]?t|can['’]?t|jangan|jgn|gak bisa|nggak bisa) (?:\w+ )?(?:forget|lupa\w*)\b|别忘|不要忘|不会忘|忘不了",
                       re.IGNORECASE)
# "Can you remember that my favourite colour is red?" is a request, not a question
_KEEP = re.compile(r"\b(?:(?:can|could|will|would) you|please|pls|also|to) remember\b|^\W*(?:\w+,? )?remember\b|\bremember (?:that|this)\b|"
                   r"\b(?:tolong|coba|bisa|kamu harus) (?:di)?(?:ingat|inget)\w*|\b(?:ingat|inget) (?:ya|kalau|kalo|bahwa)\b|记住|(?<!还)记得", re.IGNORECASE)
# What follows is text to work on, not something about the user
_DICTATED = re.compile(r"\b(?:translate|terjemah\w*|artikan)\b[^.!?。！？\n]*$|翻译[^。！？\n]*$|"
                       r"\b(?:type|write|say|send|post|text|tell \w+|poem|lyrics|story|sentence|ketik\w*|tulis\w*|kirim\w*|bilang|puisi)\b[^.!?\n]{0,40}[:\"“']\s*$|"
                       r"\b(?:type|ketik\w*)\s*$|(?:写|输入|发送)[^。！？\n]{0,20}[:：“\"]\s*$", re.IGNORECASE)
_WORK_ON_IT = re.compile(r"^\W*(?:(?:please|pls|tolong|coba|can you|could you)\s+)*(?:translate|terjemah\w*|type|write|ketik\w*|tulis\w*)\b|^\W*(?:请|帮我|麻烦)*(?:翻译|写|输入)", re.IGNORECASE)
_MEMORY = re.compile(r"\b(?:memor(?:y|ies)|remember\w*|forget|facts?|about me|told you|i said|ingat\w*|ingatan|memori|lupa\w*|tentang aku|bilang)\b|忘|记",
                     re.IGNORECASE)
# "What do you know about me?": everything
_TELL_ALL = re.compile(r"\b(?:know|remember|learn\w*|memor\w+) (?:\w+ ){0,3}(?:about|of) me\b|\bwho am i\b|\babout me\b[^.!]*\?|\bdescribe me\b|"
                       r"\b(?:tau|tahu|inget|ingat) (?:\w+ ){0,3}(?:tentang|soal) (?:aku|saya|gue|gw)\b|\bsiapa aku\b|"
                       r"(?:知道|记得|了解).{0,4}我.{0,4}(?:什么|哪些|多少)|我是谁|关于我", re.IGNORECASE)
_ALL = re.compile(r"\b(?:all|everything|semua\w*)\b|全部|所有|一切", re.IGNORECASE)


# -- small text helpers ---------------------------------------------------------------------
def plain(text: str) -> str:
    """Lower case, without punctuation, single spaces: for comparing."""
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("’", "'")
    return " ".join(re.sub(r"[^\w']+", " ", text).split())


def one_line(text: str, size: int = MAX_FACT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= size else text[:size].rsplit(" ", 1)[0] + "..."


def is_question(text: str) -> bool:
    return bool(re.search(r"[?？]", text))


def worth_reading(message: str, before: str) -> bool:
    """Cheap first look, so commands and small talk cost no model time."""
    return (len(message) <= MAX_MESSAGE and bool(re.search(r"\w", message)) and not _SECRET.search(message)
            and bool(_ABOUT_ME.search(message) or is_question(before)))


# Words the model may add when it turns "I" into a sentence about the user.
_GLUE = set("""the and has have had his her their them they that this with who which was were will would does did are for from into also
said says name named called about person likes like enjoys loves wants plans planning going gets currently works live lives
punya memiliki adalah yang dan dengan dari untuk akan sedang seorang bernama nama namanya mereka dia juga suka tinggal ingin mau""".split())
_GLUE_ZH = set("的是有在了和他她它喜欢叫名字人会要")


def says_more(fact: str, sources: str, user: str) -> bool:
    """Does `fact` contain something that isn't in `sources` (what was really said)?"""
    fact, sources, user = plain(fact), plain(sources), plain(user)
    if set(re.findall(r"\d+", fact)) - set(re.findall(r"\d+", sources)):
        return True
    known = re.findall(r"[^\W\d_]+", sources)
    for word in re.findall(r"[^\W\d_\u4e00-\u9fff]{3,}", fact.replace(user, " ")):
        if word in _GLUE:
            continue
        # "studies" for "studying", "allergic" for "allergy", "kucingnya" for "kucing"
        stem = word[:max(3, min(5, len(word) - 2))]
        if not any(w.startswith(stem) or len(w) > 3 and word.startswith(w) or stem in w and len(stem) > 3 for w in known):
            return True
    chinese = [c for c in re.findall(r"[\u4e00-\u9fff]", fact) if c not in _GLUE_ZH]
    return bool(chinese) and sum(c in sources for c in chinese) / len(chinese) < 0.9


def check(item: dict, message: str, before: str, name: str, user: str) -> str | None:
    """The sentence to save for one of the model's answers, or None."""
    quote, fact = one_line(str(item.get("quote", ""))), one_line(str(item.get("fact", "")))
    quote = quote.strip(" \"'“”.,;")
    if len(plain(quote)) < 2 or f" {plain(quote)} " not in f" {plain(message)} " and not (
            re.search(r"[\u4e00-\u9fff]", quote) and plain(quote).replace(" ", "") in plain(message).replace(" ", "")):
        return None     # not what was said
    if _SECRET.search(quote) or _SECRET.search(fact) or is_upset([quote]):
        return None
    if is_question(quote):
        if not _KEEP.search(message):
            return None
        quote = quote.rstrip("?？ ")
    at = one_line(message, MAX_MESSAGE).casefold().find(quote.casefold())
    if _WORK_ON_IT.search(quote):
        return None
    if at > 0 and _DICTATED.search(one_line(message, MAX_MESSAGE)[:at]):
        return None
    # A short answer ("nasi goreng") only means something together with the question
    asked = next((s for s in reversed(re.findall(r"[^.!?。！？\n]+[?？]", before))), "").strip()
    if (fact and plain(fact).startswith(plain(user)) and not says_more(fact, f"{message} {asked}", user)
            and bool(_NEGATIVE.search(quote)) == bool(_NEGATIVE.search(fact))):
        return fact
    said = re.sub(r"\b(?:lol|lmao|btw|ha(?:ha)+|he(?:he)+|wk(?:wk)+)\b", " ", plain(quote))
    if not asked and len(re.findall(r"[\u4e00-\u9fff]|[^\W\u4e00-\u9fff][\w']*", said)) < 4 and plain(quote) == plain(message):
        return None     # "nooo I didn't lol" says nothing by itself
    if _ABOUT_ME.search(quote):
        return f'{user} said: "{quote}"'
    if not asked:       # "can't stand coffee": take the sentence it is in
        whole = next((s.strip() for s in re.findall(r"[^.!?。！？\n]+", message) if plain(quote) in plain(s)), "")
        return f'{user} said: "{one_line(whole)}"' if _ABOUT_ME.search(whole) else None
    return f'{name} asked "{one_line(asked, 100)}" and {user} said: "{quote}"'


def parts(text: str, user: str) -> set[str]:
    """The words that make a fact what it is. "lives" and "works" count: they tell what a new fact replaces."""
    drop = _GLUE - {"works", "work", "lives", "live", "tinggal"} | set(plain(user).split())
    text = plain(text)
    return ({w[:5] for w in re.findall(r"[^\W\d_\u4e00-\u9fff]{3,}", text) if w not in drop} | set(re.findall(r"\d+", text))
            | {c for c in re.findall(r"[\u4e00-\u9fff]", text) if c not in _GLUE_ZH})


def alike(a: str, b: str, user: str) -> float:
    """How much two facts share, 0 to 1."""
    x, y = parts(a, user), parts(b, user)
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


# -- dates ----------------------------------------------------------------------------------
_DAYS = [("monday", "senin", "一"), ("tuesday", "selasa", "二"), ("wednesday", "rabu", "三"), ("thursday", "kamis", "四"),
         ("friday", "jumat|jum'at", "五"), ("saturday", "sabtu", "六"), ("sunday", "minggu", "日天")]
_IN_DAYS = re.compile(r"\bin (\d{1,3}) (day|week)s?\b|\b(\d{1,3}) (hari|minggu) lagi\b|(\d{1,3}) ?(天|周|个星期)(?:之?后|以后)", re.IGNORECASE)
_VAGUE = re.compile(r"\b(?:next|this|last|coming|depan|ini|lalu|kemarin|yesterday|ago|soon|sebentar lagi|now|sekarang|new|baru)\b|下|这|上|昨|现在|最近|新", re.IGNORECASE)
# Something over, or "Friday next week": no clear coming day
_OTHER_TIME = re.compile(r"\b(?:was|were|had|went|did|ago|last|kemarin|tadi|lalu|next week|minggu depan)\b|下个?(?:周|星期|礼拜)|上个?(?:周|星期|礼拜)|昨", re.IGNORECASE)
_YEARLY = re.compile(r"\bbirthday\b|\bborn\b|\banniversary\b|\bulang ?tahun\b|\bultah\b|\blahir\b|生日", re.IGNORECASE)


def event_date(text: str, today: dt.date) -> dt.date | None:
    """The day that words like "tomorrow" or "on Friday" mean, when that is clear."""
    t = text.casefold()
    if _OTHER_TIME.search(t):
        return None
    if m := _IN_DAYS.search(t):
        n, unit = next((m[i], m[i + 1]) for i in (1, 3, 5) if m[i])
        return today + dt.timedelta(days=int(n) * (1 if unit in ("day", "hari", "天") else 7))
    for pattern, days in ((r"day after tomorrow|\blusa\b|后天", 2), (r"\btomorrow\b|\btmrw?\b|\bbesok\b|明天|明晚", 1),
                          (r"\btoday\b|\btonight\b|\bhari ini\b|\bnanti malam\b|今天|今晚", 0)):
        if re.search(pattern, t):
            return today + dt.timedelta(days=days)
    for i, (en, idn, zh) in enumerate(_DAYS):
        # "Minggu" is also "week", so Indonesian days need "hari" or "Jumat ini"
        if (m := re.search(rf"\b(?:(\w+) )?{en}\b|\b(?:(\w+) )?hari (?:{idn})\b(?: (\w+))?|(.?)(?:周|星期|礼拜)[{zh}]", t)):
            around = {w for w in m.groups() if w}
            if around & {"next", "last", "every", "each", "setiap", "tiap", "depan", "lalu", "kemarin", "下", "上", "每"}:
                return None      # not one clear day; the prompt then says when it was told
            return today + dt.timedelta(days=(i - today.weekday()) % 7)
    return None


def nice(d: dt.date) -> str:
    return f"{d:%A} {d.day} {d:%B %Y}"


def with_date(fact: dict, today: dt.date) -> str:
    """The fact as she reads it, with the real date behind words like "tomorrow"."""
    text = fact["fact"].rstrip()
    if fact.get("event_date"):
        day = dt.date.fromisoformat(fact["event_date"])
        if _YEARLY.search(text):
            return f"{text} (that is {day.day} {day:%B})"
        n = (day - today).days
        when = ("today" if n == 0 else "tomorrow" if n == 1 else "yesterday" if n == -1
                else f"in {n} days" if n > 0 else f"{-n} days ago")
        return f"{text} ({'this is' if n >= 0 else 'this was'} {when}, {nice(day)})"
    if fact.get("said_on") and _VAGUE.search(text):
        return f"{text} (told you on {nice(dt.date.fromisoformat(fact['said_on']))})"
    return text


def nearest(facts: list[dict], message: str, limit: int, today: dt.date) -> list[dict]:
    """At most `limit` facts: the ones that share words with the message, then what is current."""
    def current(f: dict) -> int:
        if not f.get("event_date") or _YEARLY.search(f["fact"]):
            return 1
        return 2 if (today - dt.date.fromisoformat(f["event_date"])).days <= OLD_EVENT else 0

    def rank(f: dict) -> tuple:
        return alike(f["fact"], message, ""), current(f), f.get("source") != "chat", f["id"]
    if len(facts) <= limit:
        return facts
    return sorted(sorted(facts, key=rank, reverse=True)[:limit], key=lambda f: f["id"])


def pick(facts: list[dict], message: str, limit: int, today: dt.date) -> list[str]:
    """Those facts as she reads them."""
    return [with_date(f, today) for f in nearest(facts, message, limit, today)]


# -- the worker -----------------------------------------------------------------------------
def numbered(facts: list[dict]) -> str:
    return "\n".join(f"{f['id']}. {f['fact']}" for f in facts) or "(none)"


def asks_to_forget(message: str) -> bool:
    """Also when it may only mean "never mind": the model decides that. "Delete the file" doesn't count."""
    m = _FORGET.search(message)
    if not m or _REMEMBER.search(message):
        return False
    return bool(re.match(r"forget|lup|忘|stop|don|别|不", m[0], re.IGNORECASE) or _MEMORY.search(message))


class Memory:
    """Learns in the background and forgets on request. Has its own database connection."""

    def __init__(self, cfg: Config, llm: OllamaClient):
        self.cfg, self.llm = cfg, llm
        self.store = Store(cfg.db_path)
        self.lock = threading.Lock()        # one job at a time
        self.wake, self.stopped = threading.Event(), threading.Event()
        self.chatting = 0
        self.last_chat: float | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.cfg.memory_learn:
            self.thread = threading.Thread(target=self._run, name="loji-memory", daemon=True)
            self.thread.start()

    def close(self) -> None:
        self.stopped.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=10)
            if self.thread.is_alive():      # the model is still busy; what waits stays in the table
                return
        self.store.close()

    # `with memory.chat():` around a reply, so learning never makes her answer wait in line
    def chat(self):
        return _Chatting(self)

    def quiet(self) -> bool:
        return (not self.chatting and self.last_chat is not None
                and time.monotonic() - self.last_chat >= self.cfg.memory_learn_after)

    def _run(self) -> None:
        while not self.stopped.is_set():
            self.wake.wait(None if self.last_chat is None else max(1.0, self.cfg.memory_learn_after / 4))
            if self.stopped.is_set():
                return
            if not self.quiet():
                self.wake.clear()
                continue
            waiting = []
            try:
                with self.lock:
                    waiting = self.store.waiting_to_learn()
                    if waiting:
                        self.learn(waiting[0])
            except LLMError as e:
                log.warning("Memory: %s. I'll try again after the next chat.", e)
                waiting = []
            except Exception:
                log.exception("Memory: could not read a message")
                if waiting:
                    self.store.learned(waiting[0]["message_id"])
            if not waiting:
                self.last_chat = None       # sleep until the next chat
                self.wake.clear()

    def learn(self, item: dict) -> list[str]:
        """Read one waiting message. Returns the facts saved from it."""
        message, before = item["content"], item["before"] or ""
        saved = []
        if worth_reading(message, before):
            name, user = self.cfg.persona_name, self.cfg.user_name
            known = self.store.list_facts()
            # with many facts the model only needs those that could be the same or out of date
            near = sorted(known, key=lambda f: (alike(f["fact"], message, user), f["id"]), reverse=True)[:30]
            answer = self.llm.ask_json([
                {"role": "system", "content": LEARN_PROMPT.format(name=name, user=user)},
                {"role": "user", "content": LEARN_MESSAGE.format(
                    known=numbered(sorted(near, key=lambda f: f["id"])), name=name, user=user,
                    before=one_line(before, 400) or "(nothing)", message=message)}], LEARN_SCHEMA)
            items = answer.get("facts") if isinstance(answer, dict) else None
            for it in (items if isinstance(items, list) else [])[:MAX_PER_MESSAGE]:
                fact = check(it, message, before, name, user) if isinstance(it, dict) else None
                if fact and self._save(fact, it, dt.date.fromisoformat(item["said_on"])):
                    saved.append(fact)
        self.store.learned(item["message_id"])
        return saved

    def _save(self, fact: str, item: dict, said_on: dt.date) -> bool:
        user = self.cfg.user_name
        known = self.store.list_facts()
        day = event_date(str(item.get("quote", "")), said_on)
        old = next((f for f in known if f["id"] == item.get("replaces")), None)
        if old is None:     # said again in other words, with the same yes or no
            old = next((f for f in known if parts(fact, user) and parts(fact, user) <= parts(f["fact"], user)
                        and bool(_NEGATIVE.search(f["fact"])) == bool(_NEGATIVE.search(fact))), None)
            if old and (not day or old["event_date"] == day.isoformat()):
                return False
        # The model may name the wrong fact, so it must be about the same thing. What was added by hand stays.
        if old and old["source"] == "chat" and alike(old["fact"], fact, user) >= 0.3:
            self.store.replace_fact(old["id"], fact, said_on, day)
            log.info("Memory: updated a fact (%d)", old["id"])
        else:
            log.info("Memory: saved a new fact (%d)", self.store.add_fact(fact, "chat", said_on, day))
        return True

    def recall(self, message: str, facts: list[dict], past: list[dict], now: dt.datetime | None = None) -> list[str]:
        """What she should have in mind for her reply to `message`. `past`: the chat so far."""
        now = now or dt.datetime.now(dt.timezone.utc)
        today = now.astimezone().date()
        known = facts if _TELL_ALL.search(message) else []
        if facts and not known and re.search(r"\w", message):
            offered = [f for f in facts if f["fact"]]
            if len(offered) > self.cfg.memory_facts:
                offered = nearest(offered, message, self.cfg.memory_facts, today)
            name, user = self.cfg.persona_name, self.cfg.user_name
            before = past[-1]["content"] if past and past[-1]["role"] == "assistant" else ""
            answer = self.llm.ask_json([
                {"role": "system", "content": RECALL_PROMPT.format(name=name, user=user)},
                {"role": "user", "content": RECALL_MESSAGE.format(
                    known=numbered(offered), name=name, user=user, before=one_line(before, 300) or "(nothing)",
                    message=one_line(message, MAX_MESSAGE))}], RECALL_SCHEMA)
            ids = answer.get("use") if isinstance(answer, dict) else None
            chosen = set((ids if isinstance(ids, list) else [])[:3])
            known = [f for f in offered if f["id"] in chosen]
        # The first message after a while: what just happened or is about to ("how did the interview go?")
        last = dt.datetime.fromisoformat(past[-1]["created_at"]).replace(tzinfo=dt.timezone.utc) if past else None
        if last is None or now - last > dt.timedelta(hours=3):
            soon = [f for f in facts if f not in known and f.get("event_date") and not _YEARLY.search(f["fact"])
                    and -2 <= (dt.date.fromisoformat(f["event_date"]) - today).days <= 1]
            known = known + soon[:1]
        return pick(known, message, self.cfg.memory_facts, today)

    def forget(self, message: str, session_id: str, past: list[dict]) -> list[str]:
        """Delete the saved facts `message` asks to forget. Returns them."""
        with self.lock:
            for item in self.store.waiting_to_learn():      # "forget that" may be about something just said
                if item["session_id"] == session_id:
                    self.learn(item)
            known = self.store.list_facts()
            if not known:
                return []
            name, user = self.cfg.persona_name, self.cfg.user_name
            before = "\n".join(f"{user if m['role'] == 'user' else name}: {one_line(m['content'], 300)}" for m in past[-4:])
            answer = self.llm.ask_json([
                {"role": "system", "content": FORGET_PROMPT.format(name=name, user=user)},
                {"role": "user", "content": FORGET_MESSAGE.format(known=numbered(known), before=before or "(nothing)",
                                                                   user=user, message=one_line(message, MAX_MESSAGE))}],
                FORGET_SCHEMA)
            ids = answer.get("delete") if isinstance(answer, dict) else None
            chosen = [f for f in known if f["id"] in (ids if isinstance(ids, list) else [])]
            if len(chosen) > 3 and not _ALL.search(message):
                return []       # too much for a guess
            for f in chosen:
                self.store.delete_fact(f["id"])
            return [f["fact"] for f in chosen]


class _Chatting:
    def __init__(self, memory: Memory):
        self.memory = memory

    def __enter__(self):
        self.memory.chatting += 1

    def __exit__(self, *exc):
        self.memory.chatting -= 1
        self.memory.last_chat = time.monotonic()
        self.memory.wake.set()
