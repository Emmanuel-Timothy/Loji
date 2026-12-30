"""FastAPI core. All clients (avatar, Telegram, LAN) talk to POST /chat.

Two backends:
- plain: Ollama directly (no tools)
- agent: Hermes Agent API server (web search, system info, ...) with a
  confirm step: if Hermes wants to run a dangerous action, /chat returns
  `pending_action` and nothing runs until POST /chat/confirm.
  The app tools (loji/apps.py) use the same step for sending, deleting, closing...
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator

from .apps import APPS_FILE, AppError, Apps, asks_for_app, make_apps, wants_pc_control, was_done
from .attachments import MAX_BYTES, AttachmentError, read_all, render
from .checkup import asks_for_checkup, render_checkup, run_checkup
from .config import Config, load_config
from .db import Store
from .hermes import HermesClient, HermesError, HermesUnavailable, RunResult
from .library import Library, LibraryError, Passage, asks_library, worth_searching
from .llm import LLMError, LLMReply, OllamaClient, VisionMissing
from .memory import FORGOT, FROM_MEMORY, NOT_FORGOTTEN, Memory, asks_to_forget
from .persona import (ABOUT_OWNER, GRAVE, LONG, is_grave, ADVICE, AFTER_NO_CHECK, AFTER_REPORT, APP_DONE, APP_NOT_USED, ATTACHMENTS_PROMPT, CHAT_ONLY_PROMPT, CHECKUP_ADVICE, EMOTIONS, LESSON_REMINDER,
                      CANT_LOOK_UP, LIBRARY_NOTHING, LIBRARY_NOTHING_WEB, LIBRARY_OFF, LIBRARY_PROMPT, LIBRARY_REMINDER, LOOK_UP,
                      NOT_LOOKED_UP, NOT_WRITTEN, WEB_REMINDER, WEB_RESULTS, WEB_WHAT, only_announced,
                      NO_MESSAGE, NOT_HERSELF, PLAYFUL, PUBLIC_PROMPT, PUBLIC_REMINDER, REPORT_REMINDER, SECURITY_PROMPT, SPOKEN_REMINDER, TONE_REMINDER,
                      TOOLS_REMINDER, asks_what_she_is, attachments_reminder, build_system_prompt, guest_name,
                      parse_reply, reply_language, said_by, says_nothing, talks_like_an_assistant, tone, without_disclaimer,
                      without_echo, without_name_label, without_stock_lines)
from .phrases import mandarin_lesson
from .safety import (DANGER, Report, asks_if_safe, asks_why, check_file, check_message, find_links, firewall_off, first_warning, has_report, own_words, render_reports,
                     without_downplaying, without_promises, without_wrong_numbers, worth_showing)
from .switches import read_tools_switch
from .web import (NEWS, WebError, WebSearch, asks_to_search, render_pages, search_words, what_to_search, without_own_links,
                  worth_checking)
from .voice.engine import VoiceEngine
from .voice.models import Installer, VoiceError, all_installed

log = logging.getLogger("uvicorn.error")


NOT_DONE = {"English": "I didn't actually get that done in {app} just now, sorry. Can you ask me once more?",
            "Indonesian": "Maaf, yang barusan di {app} sebenarnya belum aku lakukan. Coba minta sekali lagi, ya?",
            "Chinese": "抱歉，刚才在 {app} 里的操作其实没有完成。可以再说一次吗？"}

# In chats without tools the core says these itself: qwen3:8b claimed "Notepad's open!" and made up excuses for a failed search.
NO_CONTROL = {"English": "Nope, I can only chat here. I can't open or control anything on the PC from this chat.",
              "Indonesian": "Di sini aku cuma bisa ngobrol. Dari chat ini aku nggak bisa membuka atau mengatur apa pun di PC.",
              "Chinese": "我在这里只能聊天，不能从这个聊天里打开或控制电脑上的任何东西。"}
NO_SEARCH = {
    "off": {"English": 'I wanted to look up "{search}", but my internet access is switched off right now, so I won\'t guess.',
            "Indonesian": 'Aku mau cari "{search}", tapi akses internetku lagi dimatikan, jadi aku nggak mau asal tebak.',
            "Chinese": "我想搜索“{search}”，但是我的联网功能现在关着，所以我不乱猜。"},
    "limit": {"English": 'I tried to look up "{search}", but there were too many searches just now. Ask me again a bit later, I won\'t guess.',
              "Indonesian": 'Aku coba cari "{search}", tapi barusan pencariannya terlalu banyak. Tanya lagi nanti ya, aku nggak mau asal tebak.',
              "Chinese": "我想搜索“{search}”，但是刚才搜索次数太多了。过一会儿再问我吧，我不乱猜。"},
    "failed": {"English": 'I tried to look up "{search}", but I can\'t reach the web search right now. Ask me again later, I won\'t guess.',
               "Indonesian": 'Aku coba cari "{search}", tapi pencarian web lagi nggak bisa dihubungi. Tanya lagi nanti ya, aku nggak mau asal tebak.',
               "Chinese": "我想搜索“{search}”，但是现在连不上搜索服务。过一会儿再问我吧，我不乱猜。"},
    "nothing": {"English": 'I looked up "{search}" and found nothing. Can you give me a few other words to try?',
                "Indonesian": 'Aku sudah cari "{search}" tapi nggak ketemu apa-apa. Ada kata lain yang bisa kucoba?',
                "Chinese": "我搜索了“{search}”，但是什么都没找到。换几个词试试？"}}


NOT_CHECKED = {"English": "I haven't checked anything just now. Send me the link, file or text and ask \"is this safe?\", or say \"check my PC\".",
               "Indonesian": "Barusan aku belum mengecek apa pun. Kirim link, file atau teksnya dan tanya \"ini aman gak?\", atau bilang \"cek PC-ku\".",
               "Chinese": "我刚才还没有检查任何东西。把链接、文件或文字发给我，问“这个安全吗？”，或者说“检查我的电脑”。"}
SWITCHED_OFF = {"English": "My access to this PC is switched off, so I didn't look. You can turn it on in the control window.",
                "Indonesian": "Aksesku ke PC ini sedang dimatikan, jadi aku tidak mengeceknya. Kamu bisa menyalakannya di jendela kontrol.",
                "Chinese": "我对这台电脑的访问已关闭，所以没有检查。你可以在控制窗口里打开。"}


ABOUT_HIM_RE = re.compile(r"\b(?:secrets?|rahasia\w*|your (?:owner|creator|boss|human))\b|秘密|主人", re.IGNORECASE)


def in_language(lines: dict[str, str], language: str) -> str:
    return lines.get(language, lines["English"])


def is_question(message: str) -> bool:
    return bool(re.search(r"[?？]|^\s*(how|what|why|which|who|when|where|is|are|does|did|bagaimana|gimana|apa|kenapa|"
                          r"cara|mana|berapa)\b", message, re.IGNORECASE))


PUBLIC = "public:"  # the core puts this before the session id of every public chat, so none is ever private


class FileIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    data: str = Field(max_length=MAX_BYTES * 4 // 3 + 200_000)   # base64; the exact limit gives a nicer error


class ChatIn(BaseModel):
    message: str = Field(default="", max_length=20000)   # may be empty only with attachments
    attachments: list[FileIn] = []
    session_id: str = Field(default="default", min_length=1, max_length=100)
    use_tools: bool | None = None   # None = the switch, else config agent.enabled
    spoken: bool = False            # the client will send the reply as a voice message
    chat_only: bool = False         # no tools at all, whatever the switch says (Discord)
    public: bool = False            # other people read the reply: chat only, and no facts or private history
    guest: str | None = Field(default=None, min_length=1, max_length=100)   # who is speaking, if not the user

    @model_validator(mode="after")
    def something_to_answer(self):
        if not self.message and not self.attachments:
            raise ValueError("message is empty")
        if self.guest and not self.public:
            raise ValueError("guest needs public")
        if self.guest and self.attachments:
            raise ValueError("guests can't send files")
        if self.session_id.startswith(PUBLIC):
            raise ValueError(f"session_id can't start with {PUBLIC}")
        return self


class PendingAction(BaseModel):
    run_id: str
    summary: str


class ChatOut(BaseModel):
    reply: str
    emotion: str
    session_id: str
    message_id: int | None = None
    used_tools: bool = False
    pending_action: PendingAction | None = None
    sources: list[str] = []         # library passages she was given with this message
    links: list[dict] = []          # web pages she was given (chats without tools): title, url


class ConfirmIn(BaseModel):
    run_id: str = Field(min_length=1, max_length=200)
    approve: bool


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    part: int | None = Field(default=None, ge=0)    # one sentence of the reply; None = all of it
    format: Literal["wav", "ogg"] = "wav"


class FactIn(BaseModel):
    fact: str = Field(min_length=1, max_length=1000)


def create_app(cfg: Config | None = None, llm: OllamaClient | None = None,
               hermes: HermesClient | None = None, apps: Apps | None = None,
               voice: VoiceEngine | None = None, web: WebSearch | None = None) -> FastAPI:
    cfg = cfg or load_config()
    voice = voice or VoiceEngine(cfg.voice_dir, cfg.voice_speaker, cfg.voice_speed,
                                 cfg.voice_chinese_speed, cfg.voice_threads, cfg.voice_pitch,
                                 cfg.voice_chinese_pitch)
    installer = Installer(cfg.voice_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = Store(cfg.db_path)
        app.state.llm = llm or OllamaClient(cfg)
        app.state.hermes = hermes
        if app.state.hermes is None and cfg.hermes_api_key:
            app.state.hermes = HermesClient(cfg.hermes_url, cfg.hermes_api_key,
                                            timeout_seconds=cfg.agent_timeout_seconds,
                                            poll_seconds=cfg.agent_poll_seconds)
        app.state.apps = apps     # made on first use: it needs Windows
        app.state.web = web or WebSearch(cfg.tavily_api_key)
        app.state.memory = Memory(cfg, app.state.llm)
        app.state.memory.start()
        app.state.library = Library(cfg, app.state.llm, lambda: app.state.memory.chatting > 0)
        app.state.library.start()
        yield
        app.state.library.close()
        app.state.web.close()
        app.state.memory.close()
        app.state.store.close()
        app.state.llm.close()
        if app.state.hermes:
            app.state.hermes.close()

    app = FastAPI(title="Loji core", version="0.3.0", lifespan=lifespan)

    def tools_on(requested: bool | None = None) -> bool:
        switch = read_tools_switch(cfg.db_path)
        if switch is False:  # the off switch beats what a client asks for
            return False
        default = cfg.agent_enabled if switch is None else switch
        return default if requested is None else requested

    def system_prompt(tools: bool, facts: list[str], checks: bool = True) -> str:
        return build_system_prompt(cfg.persona_name, cfg.user_name, facts,
                                   f"{_dt.date.today():%A, %d %B %Y}" if tools else None,
                                   voice=all_installed(cfg.voice_dir)) + (
            SECURITY_PROMPT.format(user=cfg.user_name) if checks else "")

    def with_files(message: str, files: list[dict], question: str, budget: int) -> tuple[str, int]:
        text, used = render(files, question, budget)
        return ATTACHMENTS_PROMPT.format(files=text, message=message or NO_MESSAGE), used

    def history_for_model(session_id: str, question: str, budget: int) -> list[dict]:
        """Past messages. Files in them share `budget` tokens, the newest first."""
        store: Store = app.state.store
        past = store.recent_messages(session_id, cfg.history_messages)
        files = store.attachments_for([m["id"] for m in past])
        filled = {}
        for mid in sorted(files, reverse=True):
            message = next(m["content"] for m in past if m["id"] == mid)
            filled[mid], used = with_files(message, files[mid], question, budget)
            budget = max(0, budget - used)
        out = []
        asked = {"id": 0, "content": ""}
        for m in past:
            content = filled.get(m["id"], m["content"])
            if m["role"] == "user":
                asked = m
            else:
                if not asks_what_she_is(asked["content"]):
                    content = without_stock_lines(content)
                    if not content:      # nothing of her in it: leave out the question too
                        if out and out[-1]["role"] == "user" and asked["id"] not in filled:
                            out.pop()
                        continue
                # show the model its own tag format
                content = f"[emotion: {m['emotion'] or 'neutral'}]\n{content}"
            out.append({"role": m["role"], "content": content})
        return out

    def finish(session_id: str, result: RunResult, used_tools: bool, message: str | None = None) -> ChatOut:
        """`message`: what the user wrote, when stock assistant lines may be cut from the answer to it."""
        store: Store = app.state.store
        if result.status == "waiting_for_approval":
            store.save_pending(session_id, result.run_id, result.approval)
            text = (f"Before I do that, I need your OK. I want to run:\n{result.approval['summary']}\n"
                    "Approve or deny?")
            return ChatOut(reply=text, emotion="concerned", session_id=session_id, used_tools=True,
                           pending_action=PendingAction(run_id=result.run_id,
                                                        summary=result.approval["summary"]))
        asked = store.waiting_app_request()
        if asked:
            request_id, req = asked
            store.save_pending(session_id, request_id, {"request_id": request_id, "summary": req["summary"]})
            return ChatOut(reply=f"Before I do that, I need your OK:\n{req['summary']}\nApprove or deny?",
                           emotion="concerned", session_id=session_id, used_tools=True,
                           pending_action=PendingAction(run_id=request_id, summary=req["summary"]))
        text, emotion = parse_reply(result.output)
        last_reply = next((m["content"] for m in reversed(store.recent_messages(session_id, 4)) if m["role"] == "assistant"), None)
        if message is not None:
            text = without_disclaimer(text)
        if message is not None and talks_like_an_assistant(message, text):
            text = without_stock_lines(text) or text
        return say(session_id, honest(text, message, last_reply), emotion, used_tools)

    def honest(text: str, message: str | None, last_reply: str | None) -> str:
        """A report in the model's own text is copied from an earlier one: nothing was checked.
        `last_reply`: what she said before. If that had a report, port numbers must match it."""
        real = own_words(text)
        if last_reply and has_report(last_reply) and real:
            kept = without_wrong_numbers(real, last_reply + (message or ""), ports_only=True)
            kept = "" if kept != real or firewall_off(kept) else without_downplaying(kept, last_reply)
            real = text = kept or first_warning(last_reply) or real
        if real == text.strip():
            return text
        language = reply_language(message or "", cfg.user_name)
        return real or NOT_CHECKED.get(language, NOT_CHECKED["English"])

    def say(session_id: str, text: str, emotion: str, used_tools: bool = True) -> ChatOut:
        msg_id = app.state.store.add_message(session_id, "assistant", text or "...", emotion)
        return ChatOut(reply=text or "...", emotion=emotion, session_id=session_id,
                       message_id=msg_id, used_tools=used_tools)

    def do_in_app(req: dict) -> str:
        if app.state.apps is None:
            app.state.apps = make_apps(app.state.store)
        return app.state.apps.perform(req)

    async def confirm_app(p: dict, approve: bool) -> ChatOut:
        """Yes or no to something in an app. Hermes's run is already over, so on a yes
        the core does it, then lets Hermes finish what is left of the request."""
        store: Store = app.state.store
        store.delete_pending(p["run_id"])
        req = store.take_app_request(p["run_id"])
        if not approve:
            return say(p["session_id"], "Okay, I left it alone.", "neutral")
        if req is None:
            raise HTTPException(404, "That request is gone. Ask Loji again.")
        if not tools_on():
            return say(p["session_id"], "My tools are switched off, so I didn't do it.", "neutral")
        try:
            done = await run_in_threadpool(do_in_app, req)
        except AppError as e:
            return say(p["session_id"], f"That didn't work: {e}", "concerned")
        if req["action"] == "close":     # always the last step; asked to go on, the model tries to close it again
            return say(p["session_id"], done, "happy")
        asked = next((m["content"] for m in reversed(store.recent_messages(p["session_id"], cfg.history_messages))
                      if m["role"] == "user"), "")
        history = history_for_model(p["session_id"], asked, cfg.attachment_tokens)
        try:
            if app.state.hermes is None:
                return say(p["session_id"], done, "happy")
            result = await run_in_threadpool(app.state.hermes.start, APP_DONE.format(user=cfg.user_name, done=done),
                                             system_prompt(True, []), history)
        except HermesError as e:
            log.warning("Done in the app, but Hermes could not continue: %s", e)
            store.drop_unasked_app_requests()
            return say(p["session_id"], done, "happy")
        return finish(p["session_id"], result, used_tools=True)

    @app.get("/health")
    def health():
        h = app.state.hermes
        return {"status": "ok", "model": cfg.model_name, "ollama": app.state.llm.ping(),
                "think": cfg.think, "tools_enabled": tools_on(),
                "hermes": (h.ping() if h else None), "voice": all_installed(cfg.voice_dir),
                "emotions": list(EMOTIONS)}

    async def read_files(body: ChatIn, check: bool = False) -> list:
        if not body.attachments:
            return []
        try:
            return await run_in_threadpool(read_all, [(f.name, f.data) for f in body.attachments],
                                           body.message, app.state.llm.look, cfg.vision_max_scans,
                                           check_file if check else None, asks_if_safe(body.message))
        except AttachmentError as e:
            raise HTTPException(422, str(e))
        except VisionMissing as e:
            raise HTTPException(503, str(e))
        except LLMError as e:
            raise HTTPException(502, str(e))

    async def security_report(body: ChatIn, files: list, past: list[dict]) -> tuple[str, str, int] | None:
        """(report, advice for the model, level) when this message calls for a check. The checks only read."""
        store: Store = app.state.store
        language = reply_language(body.message, cfg.user_name)
        if not files and asks_for_checkup(body.message):
            if not tools_on(body.use_tools):
                return SWITCHED_OFF.get(language, SWITCHED_OFF["English"]), "", 0
            result = await run_in_threadpool(run_checkup)
            if result is None:
                return "The checkup only works on Windows.", "", 0
            return render_checkup(*result, language), CHECKUP_ADVICE, max((f.level for f in result[0]), default=0)
        reports: list[Report] = []
        if asks_if_safe(body.message):
            reports = [f.check for f in files if f.check]
            own = check_message(body.message) if not files or find_links(body.message) else None
            if own:
                reports.append(own)
            elif not files and asks_why(body.message) and past and has_report(past[-1]["content"]):
                return None       # the report is right above
            elif not files:       # "is it safe?" about what he sent just before
                for m in reversed([m for m in past if m["role"] == "user"][-3:]):
                    reports = [Report.from_dict(r) for r in store.file_checks(m["id"])]
                    if not reports and find_links(m["content"]):
                        reports = [check_message(m["content"])]
                    if reports:
                        break
            reports = [r for r in reports if worth_showing(r, body.message)]
        else:                     # he didn't ask, but this he should know
            reports = [f.check for f in files if f.check and f.check.level == DANGER]
        if not reports:
            return None
        level = max(r.level for r in reports)
        return render_reports(reports, language), ADVICE[level].format(user=cfg.user_name), level

    def wants_app(message: str) -> str | None:
        return None if is_question(message) else asks_for_app(message, app.state.apps.path if app.state.apps else APPS_FILE)

    def cant_do(message: str) -> bool:
        return wants_pc_control(message, app.state.apps.path if app.state.apps else APPS_FILE)

    async def from_library(message: str, past: list[dict], web: bool) -> tuple[list[Passage], str]:
        """(passages that fit, note for the model when he asked for his documents and there are none)"""
        library: Library = app.state.library
        asked = asks_library(message)
        if not library.set_up() or not (asked or worth_searching(message)):
            return [], ""
        question = message
        if len(message.split()) < 6 and len(message) < 40:      # "and the second one?"
            before = next((m["content"] for m in reversed(past) if m["role"] == "user"), "")
            question = f"{before[:300]}\n{message}" if before else message
        try:
            found = await run_in_threadpool(library.search, question[:2000], asked)
        except (LibraryError, LLMError) as e:
            log.warning("Answering without the library: %s", e)
            return [], LIBRARY_OFF if asked else ""
        return found, (LIBRARY_NOTHING_WEB if web else LIBRARY_NOTHING) if asked and not found else ""

    async def from_web(text: str, message: str, past: list[dict], user: str) -> tuple[str, list[dict], str]:
        """For chats without tools: (`message` with what the web says about `text`, links, the reply itself when the
        search failed). The core searches, the model only reads. Only words from this chat go out."""
        def no_search(why: str) -> tuple[str, list[dict], str]:
            return message, [], in_language(NO_SEARCH[why], reply_language(text, user)).format(search=words)
        asked = asks_to_search(text)
        if not asked and not (cfg.agent_look_up and worth_checking(text)):
            return message, [], ""
        today, kind = f"{_dt.date.today():%A, %d %B %Y}", ""
        try:
            if asked:
                words = await run_in_threadpool(search_words, app.state.llm, text, past, cfg.persona_name, user, today)
            else:
                kind, words = await run_in_threadpool(what_to_search, app.state.llm, text, past, cfg.persona_name, user, today)
        except LLMError as e:
            log.warning("Could not check whether this needs the web: %s", e)
            return message, [], ""
        if not words:
            return message + (WEB_WHAT.format(user=user) if asked else ""), [], ""
        if not tools_on():
            return no_search("off")
        try:
            pages = await run_in_threadpool(app.state.web.search, words, kind == NEWS, asked)
        except WebError as e:
            log.warning("%s", e)
            return no_search("limit" if e.limit else "failed")
        shown = words.replace('"', "'")
        if not pages:
            return no_search("nothing")
        return (WEB_RESULTS.format(search=shown, results=render_pages(pages), message=message)
                + WEB_REMINDER.format(user=user, today=today)), [{"title": s, "url": u} for s, u in {p.site: p.url for p in reversed(pages)}.items()][::-1], ""

    async def ask_model(messages: list[dict], asked: str, user: str, language: str) -> LLMReply:
        """One more try when a story was asked for and only announced."""
        result = await run_in_threadpool(app.state.llm.chat, messages)
        if only_announced(asked, parse_reply(result.content)[0]):
            last = {**messages[-1], "content": messages[-1]["content"] + NOT_WRITTEN.format(user=user, language=language)}
            again = await run_in_threadpool(app.state.llm.chat, [*messages[:-1], last])
            if len(again.content) > len(result.content):
                return again
        return result

    async def public_chat(body: ChatIn) -> ChatOut:
        """A chat other people read. No facts, no tools, and its history never mixes with a private one."""
        store: Store = app.state.store
        session_id = PUBLIC + body.session_id
        speaker = guest_name(body.guest) if body.guest else cfg.user_name
        label = f"guest {speaker}" if body.guest else speaker
        files = await read_files(body)
        said = said_by(label, body.message)
        message, budget = said, cfg.attachment_tokens
        if files:
            message, used = with_files(said if body.message else f"[{label}]: {NO_MESSAGE}",
                                       [vars(f) for f in files], body.message, budget)
            message += attachments_reminder(body.message, speaker)
            budget = max(0, budget - used)
        language = reply_language(body.message, speaker)
        links: list[dict] = []
        if not files:
            fixed = in_language(NO_CONTROL, language) if cant_do(body.message) else ""
            if not fixed:
                message, links, fixed = await from_web(body.message, message, store.recent_messages(session_id, 6), speaker)
            if fixed:
                store.add_message(session_id, "user", said)
                return say(session_id, fixed, "flustered", used_tools=False)
        if body.spoken and all_installed(cfg.voice_dir):
            message += SPOKEN_REMINDER.format(user=speaker, language=language)
        about_owner = body.guest and (cfg.user_name.lower() in body.message.lower() or ABOUT_HIM_RE.search(body.message))
        message += PUBLIC_REMINDER.format(
            who=f"{speaker}, a guest, not {cfg.user_name}" if body.guest else cfg.user_name, language=language,
            tone=(GRAVE if links and is_grave(body.message) else tone([body.message], cfg.persona_name, speaker, cfg.user_name))
            + (ABOUT_OWNER.format(user=cfg.user_name, who=speaker).rstrip(".") if about_owner else ""))
        system = (build_system_prompt(cfg.persona_name, cfg.user_name, voice=all_installed(cfg.voice_dir))
                  + CHAT_ONLY_PROMPT.format(user=cfg.user_name) + PUBLIC_PROMPT.format(user=cfg.user_name))
        try:
            result = await ask_model([
                {"role": "system", "content": system}, *history_for_model(session_id, body.message, budget),
                {"role": "user", "content": message}], body.message, speaker, language)
        except LLMError as e:
            raise HTTPException(502, str(e))
        text, emotion = parse_reply(result.content)
        text = without_name_label(without_echo(text, label, body.message), cfg.persona_name)
        if links:
            text = without_own_links(text)
        if talks_like_an_assistant(body.message, text):
            text = without_stock_lines(text) or text
        mid = store.add_message(session_id, "user", said)
        if files:
            store.add_attachments(mid, files)
        out = say(session_id, text, emotion, used_tools=False)
        out.links = links
        return out

    @app.post("/chat", response_model=ChatOut)
    async def chat(body: ChatIn):
        with app.state.memory.chat():
            return await answer(body)

    async def answer(body: ChatIn) -> ChatOut:
        if body.public:
            return await public_chat(body)
        store: Store = app.state.store
        use_tools = tools_on(body.use_tools) and not body.chat_only
        if store.list_pending(body.session_id):
            raise HTTPException(409, "An action is waiting for approval: POST /chat/confirm first "
                                     "(GET /pending lists it).")
        files = await read_files(body, check=not body.chat_only)
        message, budget = body.message, cfg.attachment_tokens
        if files:
            message, used = with_files(message, [vars(f) for f in files], body.message, budget)
            message += attachments_reminder(body.message, cfg.user_name)
            budget = max(0, budget - used)
        language = reply_language(body.message, cfg.user_name)
        if body.spoken and all_installed(cfg.voice_dir):
            message += SPOKEN_REMINDER.format(user=cfg.user_name, language=language)
        phrases = "" if files else mandarin_lesson(body.message, language)
        if phrases:
            message += LESSON_REMINDER.format(user=cfg.user_name, phrases=phrases, language=language)
        history = history_for_model(body.session_id, body.message, budget)

        past = store.recent_messages(body.session_id, 20)
        forget = asks_to_forget(body.message)
        if forget:
            try:
                gone = await run_in_threadpool(app.state.memory.forget, body.message, body.session_id, past)
            except LLMError as e:
                raise HTTPException(502, str(e))
            note = FORGOT if gone else NOT_FORGOTTEN
            message += note.format(user=cfg.user_name, language=language, facts="\n".join(f"- {f}" for f in gone))
        try:
            facts = await run_in_threadpool(app.state.memory.recall, body.message, store.list_facts(), past)
        except LLMError as e:
            log.warning("Answering without memory: %s", e)
            facts = []
        how = tone([m["content"] for m in past if m["role"] == "user"] + [body.message], cfg.persona_name, cfg.user_name)
        playful = how.startswith(PLAYFUL)
        last_reply = next((m["content"] for m in reversed(past) if m["role"] == "assistant"), None)

        def store_user_message(learn: bool = True) -> None:
            mid = store.add_message(body.session_id, "user", body.message)
            if files:
                store.add_attachments(mid, files)
                store.add_file_checks(mid, [f.check.to_dict() for f in files if f.check])
            if learn and cfg.memory_learn and body.message and not forget:
                store.queue_to_learn(mid, _dt.date.today())

        checked = None if body.chat_only else await security_report(body, files, past)
        if checked:
            # Straight to the model without tools, so nothing in a bad file or link can make her open it.
            report, advice, level = checked
            text, emotion = "", "neutral"
            if advice:
                try:
                    result = await run_in_threadpool(app.state.llm.chat, [
                        {"role": "system", "content": system_prompt(False, [])}, *history, {"role": "user", "content": message
                         + REPORT_REMINDER.format(user=cfg.user_name, report=report, language=language, advice=advice)}])
                    text, emotion = parse_reply(result.content)
                    text = without_promises(text)
                    right = without_wrong_numbers(text, report + body.message)
                    if advice == CHECKUP_ADVICE and (right != text or firewall_off(text)):
                        right = ""        # what is left makes no sense alone, and the report says it right
                    text = without_downplaying(right, report)
                except LLMError as e:
                    log.warning("The check is done, but the model could not comment on it: %s", e)
                if level == DANGER:
                    emotion = "concerned"
                elif not level and emotion in ("concerned", "scared", "nervous"):
                    emotion = "neutral"       # nothing was found
            store_user_message(learn=False)      # it quotes someone else's message or link
            return say(body.session_id, f"{text}\n\n{report}" if text else report, emotion, used_tools=False)

        if not body.chat_only and last_reply and has_report(last_reply):
            message += AFTER_REPORT.format(user=cfg.user_name, language=language)
        elif last_reply in SWITCHED_OFF.values():
            message += AFTER_NO_CHECK.format(user=cfg.user_name, language=language)

        found: list[Passage] = []
        if not forget and (not files or asks_library(body.message)):
            found, note = await from_library(body.message, past, use_tools)
            if found:
                inside = "\n".join('<passage from="{}">\n{}\n</passage>'.format(
                    p.source.replace('"', "'"), re.sub(r"<(/?)passage", r"(\1passage", p.content, flags=re.IGNORECASE)) for p in found)
                message = LIBRARY_PROMPT.format(passages=inside, message=message) + LIBRARY_REMINDER.format(
                    user=cfg.user_name, language=language)
            message += note.format(user=cfg.user_name, language=language)
        sources = list(dict.fromkeys(p.source for p in found))
        reading = bool(files or found)      # the answer is about a text, so its lines are not hers to trim

        search = ""
        if (cfg.agent_look_up and not body.chat_only and not forget and not files and worth_checking(body.message)
                and not (use_tools and wants_app(body.message))):
            try:
                kind, search = await run_in_threadpool(what_to_search, app.state.llm, body.message, past, cfg.persona_name,
                                                       cfg.user_name, f"{_dt.date.today():%A, %d %B %Y}")
                if found and kind != NEWS:      # his own documents answer it
                    search = ""
            except LLMError as e:
                log.warning("Could not check whether this needs the web: %s", e)
        links: list[dict] = []
        if body.chat_only and not (forget or files or found):
            fixed = in_language(NO_CONTROL, language) if cant_do(body.message) else ""
            if not fixed:
                message, links, fixed = await from_web(body.message, message, past, cfg.user_name)
            if fixed:
                store_user_message()
                return say(body.session_id, fixed, "flustered", used_tools=False)
        if (links or search) and how in (PLAYFUL, LONG) and is_grave(body.message):
            how = GRAVE
        plain_message = message + (CANT_LOOK_UP.format(user=cfg.user_name) if search else "")
        if search:
            message += LOOK_UP.format(user=cfg.user_name, search=search.replace('"', "'"), today=f"{_dt.date.today():%A, %d %B %Y}")

        if use_tools:
            if facts and is_question(body.message) and not files:
                message += FROM_MEMORY.format(user=cfg.user_name, facts="\n".join(f"- {f}" for f in facts))
            if app.state.hermes is None:
                raise HTTPException(503, "Tools are on but HERMES_API_KEY is not set in .env")
            store.drop_unasked_app_requests()
            wanted = wants_app(body.message)
            before = store.last_app_call()
            claimed = False

            def missing(r: RunResult) -> bool:
                return (r.status == "completed" and not store.waiting_app_request()
                        and not was_done(body.message, store.app_calls_since(before)))
            try:
                result = await run_in_threadpool(
                    app.state.hermes.start,
                    message + TOOLS_REMINDER.format(name=cfg.persona_name, user=cfg.user_name, language=language, tone=how),
                    system_prompt(True, facts), history)
                if wanted and missing(result):
                    # Small models sometimes copy an earlier "done" from the history without doing anything
                    log.warning("Loji used no app tool for a request about %s. Asking once more.", wanted)
                    result = await run_in_threadpool(
                        app.state.hermes.start,
                        message + APP_NOT_USED.format(user=cfg.user_name, app=wanted, language=language),
                        system_prompt(True, facts), history)
                    claimed = missing(result)
                elif not wanted and result.status == "completed" and only_announced(body.message, parse_reply(result.output)[0]):
                    again = await run_in_threadpool(
                        app.state.hermes.start, message + NOT_WRITTEN.format(user=cfg.user_name, language=language),
                        system_prompt(True, facts), history)
                    if again.status == "completed" and len(again.output) > len(result.output):
                        result = again
                elif search and result.status == "completed" and result.tools is not None and "web_search" not in result.tools:
                    log.warning("Loji answered without searching for %r. Asking once more.", search)
                    again = await run_in_threadpool(
                        app.state.hermes.start,
                        message + NOT_LOOKED_UP.format(user=cfg.user_name, search=search.replace('"', "'"), language=language),
                        system_prompt(True, facts), history)
                    if again.status == "completed" and parse_reply(again.output)[0]:
                        result = again
                elif result.status == "completed" and playful and not reading:
                    text = parse_reply(result.output)[0]
                    empty = talks_like_an_assistant(body.message, text) and says_nothing(without_stock_lines(text))
                    repeated = text == last_reply and len(text) >= 40     # "Done!" twice is fine
                    if ((empty or repeated) and not store.waiting_app_request() and not store.app_calls_since(before)):
                        again = await run_in_threadpool(
                            app.state.hermes.start,
                            message + NOT_HERSELF.format(name=cfg.persona_name, user=cfg.user_name, language=language),
                            system_prompt(True, facts), history)
                        if again.status == "completed" and parse_reply(again.output)[0]:
                            result = again
            except HermesUnavailable as e:
                log.warning("%s. Answering without tools; start it with: hermes gateway", e)
            except HermesError as e:
                store.drop_unasked_app_requests()
                raise HTTPException(502, str(e))
            else:
                store_user_message()
                if claimed:
                    return say(body.session_id, NOT_DONE[language if language in NOT_DONE else "English"].format(app=wanted),
                               "flustered")
                out = finish(body.session_id, result, used_tools=True,
                             message=body.message if playful and not reading else None)
                out.sources = sources
                return out

        message = plain_message
        if how != PLAYFUL:
            message += TONE_REMINDER.format(user=cfg.user_name, tone=how, language=reply_language(body.message, cfg.user_name))
        system = system_prompt(False, facts, checks=not body.chat_only) + (CHAT_ONLY_PROMPT.format(user=cfg.user_name) if body.chat_only else "")
        messages = [{"role": "system", "content": system}, *history,
                    {"role": "user", "content": message}]
        try:
            result = await ask_model(messages, body.message, cfg.user_name, language)
        except LLMError as e:
            raise HTTPException(502, str(e))
        text, emotion = parse_reply(result.content)
        if playful and not reading:
            text = without_disclaimer(text)
        if playful and not reading and talks_like_an_assistant(body.message, text):
            text = without_stock_lines(text) or text
        text = honest(text, body.message, last_reply)
        if links:
            text = without_own_links(text)
        store_user_message()
        msg_id = store.add_message(body.session_id, "assistant", text or "...", emotion, result.reasoning)
        return ChatOut(reply=text or "...", emotion=emotion, session_id=body.session_id, message_id=msg_id,
                       sources=sources, links=links)

    @app.get("/pending")
    def pending(session_id: str = "default"):
        return {"pending": [{"run_id": p["run_id"], "summary": p["summary"], "created_at": p["created_at"]}
                            for p in app.state.store.list_pending(session_id)]}

    @app.post("/chat/confirm", response_model=ChatOut)
    async def confirm(body: ConfirmIn):
        store: Store = app.state.store
        p = store.get_pending(body.run_id)
        if not p:
            raise HTTPException(404, "No pending action with that run_id")
        if p["run_id"].startswith("app-"):
            return await confirm_app(p, body.approve)
        if app.state.hermes is None:
            raise HTTPException(503, "Hermes is not configured")
        approval = {"request_id": p["request_id"], "execution_generation": p["generation"]}
        try:
            result = await run_in_threadpool(app.state.hermes.approve, body.run_id, approval, body.approve)
        except HermesError as e:
            store.delete_pending(body.run_id)  # Hermes fails closed (denies) on timeout
            raise HTTPException(502, str(e))
        store.delete_pending(body.run_id)
        return finish(p["session_id"], result, used_tools=True)

    @app.get("/history")
    def history(session_id: str = "default", limit: int = 50):
        messages = app.state.store.recent_messages(session_id, max(1, min(limit, 500)))
        files = app.state.store.attachments_for([m["id"] for m in messages])
        for m in messages:
            m["attachments"] = [{"name": f["name"], "kind": f["kind"]} for f in files.get(m["id"], [])]
        return {"session_id": session_id, "messages": messages}

    @app.delete("/history")
    def clear_history(session_id: str = "default"):
        return {"deleted": app.state.store.clear_session(session_id)}

    # -- voice -----------------------------------------------------------------
    @app.get("/voice")
    def voice_status(size: bool = False):
        return installer.status(size)

    @app.post("/voice/install")
    def voice_install():
        installer.start()
        return installer.status()

    @app.post("/voice/warm-up")
    def voice_warm_up():
        """Load the listening model while the user is still talking."""
        try:
            voice.warm_up()
        except VoiceError as e:
            raise HTTPException(503, str(e))
        return {"ok": True}

    @app.post("/voice/speak")
    def voice_speak(body: SpeakIn):
        """Audio of the reply. X-Parts says how many sentences there are; past the last one: 204."""
        try:
            data, parts = voice.speak(body.text, body.part, body.format)
        except VoiceError as e:
            raise HTTPException(503, str(e))
        if not data:
            return Response(status_code=204, headers={"X-Parts": str(parts)})
        return Response(data, media_type=f"audio/{body.format}", headers={"X-Parts": str(parts)})

    @app.post("/voice/listen")
    async def voice_listen(request: Request):
        """Body = a WAV or OGG/Opus recording. Nothing is stored."""
        data = bytearray()
        async for block in request.stream():
            data += block
            if len(data) > 25_000_000:
                raise HTTPException(413, "that recording is too big")
        try:
            return await run_in_threadpool(voice.listen, bytes(data))
        except VoiceError as e:
            raise HTTPException(503, str(e))

    @app.get("/library")
    def library_status():
        return app.state.library.status()

    @app.post("/library/scan")
    def library_scan():
        """Look for new and changed documents now instead of within a minute."""
        app.state.library.wake.set()
        return {"ok": True}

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
