"""Telegram bot tests: fake Telegram API + fake core, no network."""
import json
import time

import httpx
import pytest

from clients.avatar.client import CoreError
from clients.telegram.api import TelegramAPI, TelegramError
from clients.telegram.bot import EMOJI, LojiBot, Settings, action_key, load_settings, split_text
from loji.persona import EMOTIONS

ME, STRANGER = 111, 999


class FakeAPI:
    def __init__(self):
        self.sent, self.edits, self.answers = [], [], []

    def send_message(self, chat_id, text, reply_markup=None, reply_to=None):
        self.sent.append({"chat_id": chat_id, "text": text, "markup": reply_markup})
        return {"message_id": len(self.sent)}

    def edit_text(self, chat_id, message_id, text):
        self.edits.append((message_id, text))

    def answer_callback(self, cid, text=None):
        self.answers.append(text)

    def send_typing(self, chat_id):
        pass


class FakeCore:
    def __init__(self):
        self.pending_items, self.chats, self.confirms = [], [], []

    def chat(self, message, use_tools=None):
        self.chats.append((message, use_tools))
        if self.pending_items:
            raise CoreError("HTTP 409: An action is waiting for approval")
        if message == "delete temp files":
            run = "run_" + "x" * 80                     # longer than callback_data allows
            self.pending_items.append({"run_id": run, "summary": "rm -r C:\\temp\\*"})
            return {"reply": "Before I do that...", "emotion": "concerned",
                    "pending_action": {"run_id": run, "summary": "rm -r C:\\temp\\*"}}
        if message == "down":
            raise CoreError("can't reach Loji core")
        return {"reply": "Halo Timothy!", "emotion": "happy", "pending_action": None}

    def pending(self):
        return list(self.pending_items)

    def confirm(self, run_id, approve):
        self.confirms.append((run_id, approve))
        self.pending_items = [p for p in self.pending_items if p["run_id"] != run_id]
        return {"reply": "Done, cleaned up." if approve else "Okay, I left it alone.",
                "emotion": "happy" if approve else "neutral"}

    def health(self):
        return {"model": "qwen3:8b", "ollama": True, "tools_enabled": False}


def msg(text, uid=ME, chat_type="private", age=0):
    return {"update_id": 1, "message": {"message_id": 5, "date": int(time.time() - age), "text": text,
                                        "from": {"id": uid}, "chat": {"id": uid, "type": chat_type}}}


def button(data, uid=ME, text="Before I do that..."):
    return {"update_id": 2, "callback_query": {"id": "cb", "data": data, "from": {"id": uid},
            "message": {"message_id": 9, "text": text, "chat": {"id": uid, "type": "private"}}}}


@pytest.fixture
def bot():
    return LojiBot(Settings(allowed_user_id=ME), FakeAPI(), FakeCore())


def test_every_emotion_has_an_emoji():
    assert set(EMOJI) == set(EMOTIONS)


def test_reply_with_emotion_emoji(bot):
    bot.handle(msg("hai"))
    assert bot.api.sent[-1]["text"] == "😊 Halo Timothy!"
    assert bot.client.chats == [("hai", None)]


def test_strangers_groups_and_old_messages_ignored(bot):
    bot.handle(msg("hai", uid=STRANGER))
    bot.handle(msg("hai", chat_type="group"))
    bot.handle(msg("hai", age=3600))
    bot.handle(button("ok:abc", uid=STRANGER))
    assert bot.api.sent == [] and bot.api.answers == [] and bot.client.chats == []


def test_no_user_id_refuses_to_start():
    with pytest.raises(SystemExit, match="TELEGRAM_ALLOWED_USER_ID"):
        LojiBot(Settings(), FakeAPI(), FakeCore())


def test_approve_flow(bot):
    bot.handle(msg("delete temp files"))
    m = bot.api.sent[-1]
    row = m["markup"]["inline_keyboard"][0]
    assert "rm -r" in m["text"] and [b["text"] for b in row] == ["✅ Approve", "❌ Deny"]
    assert all(len(b["callback_data"].encode()) <= 64 for b in row)

    bot.handle(msg("hello?"))                            # core says 409 -> buttons shown again
    assert "waiting for your OK" in bot.api.sent[-2]["text"] and bot.api.sent[-1]["markup"]

    bot.handle(button(row[0]["callback_data"]))
    assert bot.client.confirms[0][1] is True and bot.api.answers[-1] == "Approved"
    assert bot.api.edits[-1][1].endswith("✅ Approved")
    assert bot.api.sent[-1]["text"] == "😊 Done, cleaned up."

    bot.handle(button(row[1]["callback_data"]))          # second press: already handled
    assert bot.api.answers[-1] == "Already handled" and len(bot.client.confirms) == 1


def test_deny_flow(bot):
    bot.handle(msg("delete temp files"))
    deny = bot.api.sent[-1]["markup"]["inline_keyboard"][0][1]["callback_data"]
    bot.handle(button(deny))
    assert bot.client.confirms[0][1] is False
    assert bot.api.sent[-1]["text"] == "🙂 Okay, I left it alone."


def test_commands(bot):
    bot.handle(msg("/tools off"))
    bot.handle(msg("hai"))
    assert bot.client.chats[-1] == ("hai", False)
    bot.handle(msg("/status"))
    assert "qwen3:8b" in bot.api.sent[-1]["text"] and "off" in bot.api.sent[-1]["text"]
    bot.handle(msg("/pending"))
    assert bot.api.sent[-1]["text"] == "Nothing is waiting for approval."
    bot.handle(msg("/tools maybe"))
    assert "/tools on" in bot.api.sent[-1]["text"]


def test_core_down_and_non_text(bot):
    bot.handle(msg("down"))
    assert bot.api.sent[-1]["text"].startswith("⚠️")
    u = msg("x"); del u["message"]["text"]; u["message"]["photo"] = [{}]
    bot.handle(u)
    assert "only read text" in bot.api.sent[-1]["text"]


def test_split_text():
    long = ("word " * 2000).strip()
    parts = split_text(long, 4000)
    assert all(len(p) <= 4000 for p in parts) and " ".join(parts) == long
    assert split_text("short") == ["short"]
    assert action_key("a") == action_key("a") != action_key("b")


def test_load_settings_env(tmp_path, monkeypatch):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("server: {host: 127.0.0.1, port: 9000}\ntelegram: {session_id: tg2, show_emotion: false}\n")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_ID", "4242")
    s = load_settings(cfg)
    assert (s.core_url, s.session_id, s.show_emotion) == ("http://127.0.0.1:9000", "tg2", False)
    assert (s.bot_token, s.allowed_user_id) == ("123:abc", 4242)


def test_api_hides_token_in_errors():
    api = TelegramAPI("123:SECRET")
    seen = []

    def handler(req):
        seen.append((req.url.path, json.loads(req.content)))
        if req.url.path.endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": [{"update_id": 7}]})
        return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})

    api._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert api.get_updates(None, 30) == [{"update_id": 7}]
    assert seen[0][1] == {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
    with pytest.raises(TelegramError) as e:
        api.get_me()
    assert "SECRET" not in str(e.value) and "401" in str(e.value)

    def boom(req):
        raise httpx.ConnectError(f"failed {req.url}")
    api._http = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(TelegramError) as e:
        api.get_me()
    assert "SECRET" not in str(e.value)
