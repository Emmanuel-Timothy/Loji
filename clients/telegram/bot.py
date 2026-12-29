"""Loji Telegram bot.

- Long polling (getUpdates): no webhook, no open port, nothing exposed to the internet.
- Locked to one Telegram user ID (TELEGRAM_ALLOWED_USER_ID); everyone else is ignored silently.
- Talks to the core's POST /chat with its own session id ("telegram" by default).
- M3 confirm step: a pending action gets inline Approve / Deny buttons -> POST /chat/confirm.
- Voice messages: understood, and answered with text plus a voice message (the core does the speech).
- Emotion shown as one emoji in front of the reply.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, fields, replace
from pathlib import Path

import yaml
from dotenv import load_dotenv

from clients.avatar.client import CoreError, LojiClient

from .api import TelegramAPI, TelegramError

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("loji.telegram")

EMOJI = {
    "neutral": "🙂", "happy": "😊", "excited": "🤩", "warm": "☺️", "playful": "😜",
    "curious": "🧐", "thinking": "🤔", "confused": "😕", "surprised": "😮", "concerned": "😟",
    "sad": "😢", "annoyed": "😤", "flustered": "😳", "shy": "🙈", "sleepy": "😴",
    "bored": "🥱", "scared": "😨", "love": "😍", "jealous": "😒", "pouty": "🥺", "smug": "😏",
    "proud": "😌", "laughing": "😂", "crying": "😭", "angry": "😠", "amazed": "🤯",
    "determined": "💪", "skeptical": "🤨", "relieved": "😮‍💨", "nervous": "😬",
}
MAX_FILE = 20 * 1024 * 1024  # Telegram's download limit for bots
MAX_LEN = 4000  # Telegram limit is 4096 chars per message
COMMANDS = [
    ("help", "What I can do here"),
    ("status", "Is the core / model up?"),
    ("tools", "on | off | auto: web search and system tools"),
    ("voice", "on | off | auto: answer with voice messages"),
    ("memory", "What I remember about you"),
    ("forget", "number: delete one memory, for example /forget 3"),
    ("pending", "Show an action waiting for approval"),
]
HELP = ("Just write or send a voice message, in English, Bahasa Indonesia or 中文.\n"
        "You can also send me pictures and files (PDF, Word, Excel, PowerPoint, text). "
        "Put your question in the caption, or ask afterwards.\n\n"
        "/status  core and model status\n"
        "/tools on|off|auto  tools for this chat (auto = config.yaml)\n"
        "/voice on|off|auto  voice answers (auto = when you send or ask for a voice message)\n"
        "/memory  what I remember about you\n"
        "/forget 3  delete memory number 3\n"
        "/pending  re-show an action waiting for your OK")


@dataclass
class Settings:
    core_url: str = "http://127.0.0.1:8765"
    session_id: str = "telegram"
    use_tools: bool | None = None
    show_emotion: bool = True
    voice_replies: str = "auto"     # auto = when you send or ask for a voice message | on | off
    poll_timeout: int = 30
    skip_older_than_minutes: float = 10
    bot_token: str = ""
    allowed_user_id: int = 0
    core_token: str = ""
    proxy: str = ""


def load_settings(path: str | Path | None = None) -> Settings:
    load_dotenv(ROOT / ".env")
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.is_absolute():
        p = ROOT / p
    raw = (yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}) or {}
    tg, srv = raw.get("telegram") or {}, raw.get("server") or {}
    s = Settings()
    if srv:
        s.core_url = f"http://{srv.get('host', '127.0.0.1')}:{srv.get('port', 8765)}"
    names = {f.name for f in fields(Settings)} - {"bot_token", "allowed_user_id", "core_token", "proxy"}
    s = replace(s, **{k: v for k, v in tg.items() if k in names and v is not None})
    uid = os.getenv("TELEGRAM_ALLOWED_USER_ID", "").strip()
    return replace(s, bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
                   allowed_user_id=int(uid) if uid.lstrip("-").isdigit() else 0,
                   core_token=os.getenv("LOJI_LAN_TOKEN", "").strip(),
                   proxy=os.getenv("TELEGRAM_PROXY", "").strip())


def action_key(run_id: str) -> str:
    """Short stable id for callback_data (Telegram allows 64 bytes; run ids can be longer)."""
    return hashlib.sha256(run_id.encode()).hexdigest()[:16]


# "Send me a voice note", "vn dong", "发个语音". Off with a "don't" in front.
_VOICE_WORDS = (r"voice[ -]?(?:note|message|msg|reply|clip)s?|\bvn\b|\bvoicenotes?\b|\baudio (?:message|note|practice|lesson|clip)s?|\b(?:give|send) me (?:an? |some )?audio\b|"
                r"\b(?:in|with|use|using|hear) your voice\b|\b(?:out loud|aloud)\b|"
                r"\bpesan suara|\brekaman suara|\b(?:pakai|pake|dengan|denger|dengar|dengerin|kirim) (?:pesan )?suara|"
                r"语音|語音|用声音|你的声音|念给我|读给我|说给我听")
_VOICE_RE = re.compile(_VOICE_WORDS, re.IGNORECASE)
_NO_VOICE_RE = re.compile(r"(?:\b(?:don'?t|do not|stop|no|without|jangan|gak usah|ga usah|nggak usah|tanpa|berhenti)\b"
                          r"|不要|不用|别)[^.!?。！？,，]{0,25}(?:" + _VOICE_WORDS + ")", re.IGNORECASE)


_SENT_RE = re.compile(r"\s*[(（][^()（）]{0,30}(?:voice (?:note|message)|语音)[^()（）]{0,40}[)）]", re.I)


def asks_for_voice(text: str) -> bool:
    return bool(_VOICE_RE.search(text)) and not _NO_VOICE_RE.search(text)


def album_id(upd: dict) -> str | None:
    return (upd.get("message") or {}).get("media_group_id")


def join_albums(updates: list[dict]) -> list[dict]:
    """One update per album: the first message, with all of them under "album"."""
    out, albums = [], {}
    for upd in updates:
        group = album_id(upd)
        if group in albums:
            albums[group].append(upd["message"])
            continue
        if group:
            albums[group] = [upd["message"]]
            upd = {**upd, "message": {**upd["message"], "album": albums[group]}}
        out.append(upd)
    return out


def split_text(text: str, size: int = MAX_LEN) -> list[str]:
    parts = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        if cut < size // 2:
            cut = text.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n ")
    return parts + [text] if text else parts or [""]


class _Typing:
    """Keeps 'typing…' visible while the core thinks (Telegram clears it after ~5 s)."""

    def __init__(self, api: TelegramAPI, chat_id: int, action: str = "typing"):
        self.api, self.chat_id, self.action, self.stop = api, chat_id, action, threading.Event()

    def __enter__(self):
        def run():
            while not self.stop.is_set():
                try:
                    self.api.send_typing(self.chat_id, self.action)
                except TelegramError:
                    pass
                self.stop.wait(4.5)
        threading.Thread(target=run, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.stop.set()


class LojiBot:
    def __init__(self, settings: Settings, api: TelegramAPI, client: LojiClient | None = None):
        if not settings.allowed_user_id:
            raise SystemExit("TELEGRAM_ALLOWED_USER_ID is not set in .env "
                             "(find it with: python -m clients.telegram --whoami)")
        self.s, self.api = settings, api
        self.client = client or LojiClient(settings.core_url, settings.session_id, settings.core_token)
        self.use_tools = settings.use_tools
        choice = settings.voice_replies     # YAML reads a bare on/off as true/false
        self.voice = {True: "on", False: "off"}.get(choice, choice)
        self.spoken = False                 # was the message being answered a voice message?
        self.asked = False                  # does it ask for one?
        self.offset: int | None = None

    # ---- polling -------------------------------------------------------------
    def run_forever(self) -> None:
        me = self.api.get_me()
        self.api.delete_webhook()  # getUpdates refuses to work while a webhook is set
        try:
            self.api.set_commands(COMMANDS)
        except TelegramError as e:
            log.warning("setMyCommands failed: %s", e)
        log.info("@%s polling; only Telegram user %s is answered; core %s, session '%s'",
                 me.get("username"), self.s.allowed_user_id, self.s.core_url, self.s.session_id)
        backoff = 1.0
        while True:
            try:
                self.poll_once()
                backoff = 1.0
            except TelegramError as e:
                log.warning("%s (retrying in %.0fs)", e, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def poll_once(self) -> None:
        updates = self.api.get_updates(self.offset, self.s.poll_timeout)
        # An album arrives as one message per picture. If the batch ends inside one, fetch the rest.
        for _ in range(5):
            group = album_id(updates[-1]) if updates else None
            if not group:
                break
            self.offset = updates[-1]["update_id"] + 1
            try:
                more = self.api.get_updates(self.offset, 1)
            except TelegramError as e:
                log.warning("%s", e)   # answer what already arrived
                break
            updates += more
            if not more:
                break
        if updates:
            self.offset = updates[-1]["update_id"] + 1
        for upd in join_albums(updates):
            try:
                self.handle(upd)
            except TelegramError as e:
                log.warning("couldn't answer update %s: %s", upd.get("update_id"), e)
            except Exception:
                log.exception("error handling update %s", upd.get("update_id"))

    # ---- dispatch ------------------------------------------------------------
    def _allowed(self, user: dict | None, chat: dict | None) -> bool:
        ok = bool(user) and user.get("id") == self.s.allowed_user_id and (chat or {}).get("type") == "private"
        if not ok:
            log.info("ignored update from user id %s (chat type %s)",
                     (user or {}).get("id"), (chat or {}).get("type"))
        return ok

    def handle(self, upd: dict) -> None:
        if "callback_query" in upd:
            cq = upd["callback_query"]
            msg = cq.get("message") or {}
            if self._allowed(cq.get("from"), msg.get("chat")):
                self.on_button(cq)
            return
        msg = upd.get("message")
        if not msg or not self._allowed(msg.get("from"), msg.get("chat")):
            return
        if time.time() - msg.get("date", time.time()) > self.s.skip_older_than_minutes * 60:
            log.info("skipped message sent while the bot was offline")
            return
        chat_id, text = msg["chat"]["id"], (msg.get("text") or "").strip()
        self.spoken = self.asked = False
        sound = msg.get("voice") or msg.get("audio")
        if sound:
            self.on_voice(chat_id, sound, msg["message_id"])
            return
        if msg.get("photo") or msg.get("document"):
            self.on_files(chat_id, msg)
            return
        if not text:
            self.api.send_message(chat_id, "I can read text, voice messages, pictures and files, "
                                           "but not this kind of message yet.")
            return
        if text.startswith("/"):
            self.on_command(chat_id, text)
        else:
            self.on_text(chat_id, text, msg["message_id"])

    def on_command(self, chat_id: int, text: str) -> None:
        cmd, _, arg = text.partition(" ")
        cmd, arg = cmd[1:].split("@")[0].lower(), arg.strip().lower()
        if cmd in ("start", "help"):
            self.api.send_message(chat_id, HELP)
        elif cmd == "status":
            try:
                h = self.client.health()
                tools = {True: "on", False: "off", None: f"auto ({'on' if h.get('tools_enabled') else 'off'})"}
                self.api.send_message(chat_id, f"Core: up\nModel: {h.get('model')}\n"
                                               f"Ollama: {'up' if h.get('ollama') else 'DOWN'}\n"
                                               f"Tools here: {tools[self.use_tools]}")
            except CoreError as e:
                self.api.send_message(chat_id, f"⚠️ {e}")
        elif cmd == "tools":
            choice = {"on": True, "off": False, "auto": None}
            if arg not in choice:
                self.api.send_message(chat_id, "Use /tools on, /tools off or /tools auto")
                return
            self.use_tools = choice[arg]
            self.api.send_message(chat_id, f"Tools: {arg}" + (" (follows config.yaml)" if arg == "auto" else ""))
        elif cmd == "voice":
            if arg not in ("on", "off", "auto"):
                self.api.send_message(chat_id, "Use /voice on, /voice off or /voice auto")
                return
            self.voice = arg
            self.api.send_message(chat_id, f"Voice answers: {arg}"
                                  + (" (when you send or ask for a voice message)" if arg == "auto" else ""))
        elif cmd == "memory":
            self.show_memory(chat_id)
        elif cmd == "forget":
            self.forget(chat_id, arg)
        elif cmd == "pending":
            self.show_pending(chat_id, nothing_msg=True)
        else:
            self.api.send_message(chat_id, "Unknown command. /help")

    def show_memory(self, chat_id: int) -> None:
        try:
            facts = self.client.facts()
        except CoreError as e:
            self.api.send_message(chat_id, f"⚠️ {e}")
            return
        if not facts:
            self.api.send_message(chat_id, "Nothing yet. I pick things up while we chat.")
            return
        text = "What I remember about you:\n" + "\n".join(f"{f['id']}. {f['fact']}" for f in facts)
        for part in split_text(text + "\n\nDelete one with /forget and its number."):
            self.api.send_message(chat_id, part)

    def forget(self, chat_id: int, arg: str) -> None:
        if not arg.isdecimal():
            self.api.send_message(chat_id, "Use /forget and a number from /memory, for example /forget 3")
            return
        try:
            fact = next((f for f in self.client.facts() if f["id"] == int(arg)), None)
            if fact:
                self.client.forget_fact(fact["id"])
        except CoreError as e:
            self.api.send_message(chat_id, f"⚠️ {e}")
            return
        self.api.send_message(chat_id, f"Forgotten: {fact['fact']}" if fact else f"There is no memory number {arg}. See /memory")

    # ---- chat ----------------------------------------------------------------
    def on_voice(self, chat_id: int, sound: dict, reply_to: int) -> None:
        if sound.get("file_size", 0) > 20_000_000:
            self.api.send_message(chat_id, "That recording is too big for me (20 MB at most).", reply_to=reply_to)
            return
        try:
            with _Typing(self.api, chat_id):
                text = self.client.voice_listen(self.api.download(sound["file_id"]))
        except CoreError as e:
            hint = " Press Get voice in the chat window on your PC." if "installed yet" in str(e) else ""
            self.api.send_message(chat_id, f"⚠️ {e}{'.' if hint else ''}{hint}", reply_to=reply_to)
            return
        except TelegramError as e:
            log.warning("%s", e)
            self.api.send_message(chat_id, "⚠️ I couldn't download your voice message, please send it again.",
                                  reply_to=reply_to)
            return
        if not text:
            self.api.send_message(chat_id, "I couldn't make out any words.", reply_to=reply_to)
            return
        for part in split_text(f"🎤 {text}"):       # so you can see what she understood
            self.api.send_message(chat_id, part, reply_to=reply_to)
        self.spoken = True
        self.on_text(chat_id, text, reply_to)

    def send_spoken(self, chat_id: int, text: str) -> None:
        try:
            with _Typing(self.api, chat_id, "record_voice"):
                ogg = self.client.voice_speak(text, fmt="ogg")
                if ogg:
                    self.api.send_voice(chat_id, ogg)
        except (CoreError, TelegramError) as e:
            log.warning("no voice message: %s", e)
            self.api.send_message(chat_id, "⚠️ I couldn't make the voice message this time"
                                  + (": press Get voice in the chat window on your PC first."
                                     if "installed yet" in str(e) else "."))

    def on_files(self, chat_id: int, msg: dict) -> None:
        """Pictures and documents; an album comes as msg["album"] (see join_albums)."""
        wanted, caption = [], ""
        for m in msg.get("album") or [msg]:
            caption = caption or (m.get("caption") or "").strip()
            f = m.get("document") or m["photo"][-1]   # the last photo size is the largest
            name = f.get("file_name") or (f"photo{len(wanted) + 1}.jpg" if m.get("photo") else "file")
            if f.get("file_size", 0) > MAX_FILE:
                self.api.send_message(chat_id, f"{name} is too big. Telegram only lets me download files up to 20 MB.",
                                      reply_to=m["message_id"])
                return
            wanted.append((name, f["file_id"]))
        try:
            with _Typing(self.api, chat_id):
                files = [(name, self.api.download(fid)) for name, fid in wanted]
        except TelegramError as e:
            log.warning("%s", e)
            self.api.send_message(chat_id, "⚠️ I couldn't download that from Telegram. Try sending it again.",
                                  reply_to=msg["message_id"])
            return
        self.on_text(chat_id, caption, msg["message_id"], files)

    def on_text(self, chat_id: int, text: str, reply_to: int, files: list[tuple[str, bytes]] | None = None) -> None:
        self.asked = asks_for_voice(text)
        extra = {"attachments": files} if files else {}
        if self.will_speak():
            extra["spoken"] = True
        try:
            with _Typing(self.api, chat_id):
                r = self.client.chat(text, use_tools=self.use_tools, **extra)
        except CoreError as e:
            if "409" in str(e):
                self.api.send_message(chat_id, "I'm still waiting for your OK on this first:")
                self.show_pending(chat_id)
            else:
                self.api.send_message(chat_id, f"⚠️ {e}", reply_to=reply_to)
            return
        self.send_reply(chat_id, r)

    def send_reply(self, chat_id: int, r: dict) -> None:
        pa = r.get("pending_action")
        if pa:
            self.send_pending(chat_id, pa["run_id"], pa["summary"])
            return
        text = reply = r.get("reply") or "..."
        if self.will_speak():               # she likes to add "(voice note sent)"
            text = reply = _SENT_RE.sub("", reply).strip() or reply
        if self.s.show_emotion:
            text = f"{EMOJI.get(r.get('emotion', ''), EMOJI['neutral'])} {text}"
        for part in split_text(text):
            self.api.send_message(chat_id, part)
        if self.will_speak():
            self.send_spoken(chat_id, reply)

    def will_speak(self) -> bool:
        return self.asked or self.voice == "on" or self.voice == "auto" and self.spoken

    # ---- confirm step (M3) ---------------------------------------------------
    def send_pending(self, chat_id: int, run_id: str, summary: str) -> None:
        k = action_key(run_id)
        kb = {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"ok:{k}"},
                                   {"text": "❌ Deny", "callback_data": f"no:{k}"}]]}
        body = split_text(summary, MAX_LEN - 200)[0]
        self.api.send_message(chat_id, f"{EMOJI['concerned']} Before I do that, I need your OK:\n\n"
                                       f"{body}", reply_markup=kb)

    def show_pending(self, chat_id: int, nothing_msg: bool = False) -> None:
        try:
            items = self.client.pending()
        except CoreError as e:
            self.api.send_message(chat_id, f"⚠️ {e}")
            return
        for p in items:
            self.send_pending(chat_id, p["run_id"], p["summary"])
        if not items and nothing_msg:
            self.api.send_message(chat_id, "Nothing is waiting for approval.")

    def on_button(self, cq: dict) -> None:
        data = cq.get("data") or ""
        verb, _, key = data.partition(":")
        msg = cq.get("message") or {}
        chat_id, message_id = msg.get("chat", {}).get("id"), msg.get("message_id")
        if verb not in ("ok", "no") or not key:
            self.api.answer_callback(cq["id"])
            return
        try:
            match = next((p for p in self.client.pending() if action_key(p["run_id"]) == key), None)
        except CoreError as e:
            self.api.answer_callback(cq["id"], "Core unreachable")
            self.api.send_message(chat_id, f"⚠️ {e}")
            return
        if match is None:
            self.api.answer_callback(cq["id"], "Already handled")
            self.api.edit_text(chat_id, message_id, (msg.get("text") or "") + "\n\n(already handled or expired)")
            return
        approve = verb == "ok"
        self.api.answer_callback(cq["id"], "Approved" if approve else "Denied")
        self.api.edit_text(chat_id, message_id,
                           (msg.get("text") or "") + ("\n\n✅ Approved" if approve else "\n\n❌ Denied"))
        try:
            with _Typing(self.api, chat_id):
                r = self.client.confirm(match["run_id"], approve)
        except CoreError as e:
            self.api.send_message(chat_id, f"⚠️ {e}")
            return
        self.send_reply(chat_id, r)


# ---- --whoami: find your own Telegram user ID without third-party bots ----------
def whoami(api: TelegramAPI, wait_seconds: int = 120) -> None:
    me = api.get_me()
    api.delete_webhook()
    print(f"Send any message to @{me.get('username')} in Telegram now (waiting {wait_seconds}s)...")
    offset, end = None, time.time() + wait_seconds
    while time.time() < end:
        for upd in api.get_updates(offset, 10):
            offset = upd["update_id"] + 1
            u = (upd.get("message") or upd.get("callback_query") or {}).get("from")
            if u:
                print(f"\nUser ID: {u['id']}   ({u.get('first_name', '')} @{u.get('username', '-')})")
                print(f"Put this in .env:  TELEGRAM_ALLOWED_USER_ID={u['id']}")
                api.get_updates(offset, 0)  # mark it read so the bot won't answer it later
                return
    print("No message received.")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Loji Telegram bot (long polling)")
    ap.add_argument("--config", help="config.yaml path (default: repo config.yaml)")
    ap.add_argument("--whoami", action="store_true", help="print the user ID of whoever messages the bot, then exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    s = load_settings(a.config)
    try:
        api = TelegramAPI(s.bot_token, proxy=s.proxy or None)
    except TelegramError as e:
        raise SystemExit(str(e))
    try:
        if a.whoami:
            whoami(api)
        else:
            LojiBot(s, api).run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        api.close()
