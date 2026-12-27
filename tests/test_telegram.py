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

    def send_typing(self, chat_id, action="typing"):
        pass

    def download(self, file_id):
        if file_id == "gone":
            raise TelegramError("download: 404")
        return file_id.encode()

    def send_voice(self, chat_id, ogg):
        self.sent.append({"chat_id": chat_id, "voice": ogg})


class FakeCore:
    def __init__(self):
        self.pending_items, self.chats, self.confirms, self.files = [], [], [], []

    def chat(self, message, use_tools=None, attachments=None, spoken=False):
        self.files.append(attachments)
        self.spoken = spoken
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

    def voice_listen(self, audio):
        if audio == b"early":
            raise CoreError("HTTP 503: the voice isn't installed yet")
        return audio.decode()

    broken_voice = False

    def voice_speak(self, text, part=None, fmt="wav"):
        if self.broken_voice:
            raise CoreError("HTTP 503: no")
        return f"{fmt}:{text}".encode()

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
    u = msg("x"); del u["message"]["text"]; u["message"]["location"] = {}
    bot.handle(u)
    assert "not this kind of message" in bot.api.sent[-1]["text"]


def attached(uid=ME, update_id=1, **fields):
    u = msg("x", uid=uid)
    del u["message"]["text"]
    u["message"].update(fields)
    return {**u, "update_id": update_id}


def test_pictures_and_documents(bot):
    bot.handle(attached(photo=[{"file_id": "small"}, {"file_id": "large"}], caption="apa ini?"))
    assert bot.client.chats[-1] == ("apa ini?", None) and bot.client.files[-1] == [("photo1.jpg", b"large")]
    assert bot.api.sent[-1]["text"] == "😊 Halo Timothy!"
    bot.handle(attached(document={"file_id": "d", "file_name": "tugas.pdf", "file_size": 10}))
    assert bot.client.chats[-1][0] == "" and bot.client.files[-1] == [("tugas.pdf", b"d")]

    asked = len(bot.client.chats)
    bot.handle(attached(document={"file_id": "d", "file_name": "film.mkv", "file_size": 21 * 2**20}))
    assert "film.mkv is too big" in bot.api.sent[-1]["text"]
    bot.handle(attached(document={"file_id": "gone", "file_name": "x.pdf"}))
    assert "couldn't download" in bot.api.sent[-1]["text"]
    bot.handle(attached(uid=STRANGER, photo=[{"file_id": "p"}]))
    assert len(bot.client.chats) == asked


def test_album_is_one_message_even_when_split_over_two_polls(bot):
    def part(n, **extra):
        return attached(update_id=n, photo=[{"file_id": f"p{n}"}], media_group_id="g", **extra)
    batches = [[part(1, caption="compare"), part(2)], [part(3)], []]
    bot.api.get_updates = lambda offset, timeout: batches.pop(0)
    bot.poll_once()
    assert bot.client.chats == [("compare", None)] and bot.offset == 4
    assert bot.client.files[0] == [(f"photo{n}.jpg", f"p{n}".encode()) for n in (1, 2, 3)]


def test_download_hides_the_token():
    api = TelegramAPI("123:SECRET")

    def handler(req):
        if req.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/" + json.loads(req.content)["file_id"]}})
        assert req.url.path.startswith("/file/bot123:SECRET/photos/")
        return httpx.Response(200, content=b"jpg") if req.url.path.endswith("good") else httpx.Response(404)
    api._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert api.download("good") == b"jpg"
    with pytest.raises(TelegramError) as e:
        api.download("bad")
    assert "SECRET" not in str(e.value) and "404" in str(e.value)


def _voice(file_id):
    u = msg("x")
    del u["message"]["text"]
    u["message"]["voice"] = {"file_id": file_id, "duration": 2}
    return u


def test_voice_message_gets_text_and_voice_back(bot):
    bot.handle(_voice("apa kabar"))
    assert [m.get("text") or m["voice"] for m in bot.api.sent] == [
        "🎤 apa kabar", "😊 Halo Timothy!", b"ogg:Halo Timothy!"]
    assert bot.client.chats == [("apa kabar", None)]
    bot.handle(msg("hai"))                               # typed: text only
    assert bot.api.sent[-1]["text"] == "😊 Halo Timothy!"
    bot.handle(msg("/voice on")); bot.handle(msg("hai"))
    assert "voice" in bot.api.sent[-1]
    bot.handle(msg("/voice off")); bot.handle(_voice("hai"))
    assert bot.api.sent[-1]["text"] == "😊 Halo Timothy!"


def test_typed_request_for_a_voice_message(bot):
    for text in ("Can you send a voice note?", "coba kirim vn dong", "你能发语音吗？", "say it out loud",
                 "Using your voice Give me audio practice Chinese", "Can you give me audio practice",
                 "Using your voice? Send me a voice note"):
        bot.handle(msg(text))
        assert "voice" in bot.api.sent[-1] and bot.client.spoken, text
    for text in ("hai", "don't send me voice notes", "jangan kirim vn lagi ya", "不要发语音"):
        bot.handle(msg(text))
        assert "text" in bot.api.sent[-1] and not bot.client.spoken, text
    bot.handle(msg("/voice off")); bot.handle(msg("send me a voice message"))
    assert "voice" in bot.api.sent[-1]
    bot.client.broken_voice = True
    bot.handle(msg("send me a voice message"))
    assert "couldn't make the voice message" in bot.api.sent[-1]["text"]


def test_voice_problems_are_explained(bot):
    bot.handle(_voice("early"))
    assert "Get voice" in bot.api.sent[-1]["text"]
    bot.handle(_voice("gone"))
    assert "send it again" in bot.api.sent[-1]["text"]
    bot.handle(_voice(""))
    assert "any words" in bot.api.sent[-1]["text"]
    stranger = _voice("hai"); stranger["message"]["from"]["id"] = STRANGER
    n = len(bot.api.sent)
    bot.handle(stranger)
    assert len(bot.api.sent) == n and bot.client.chats == []


def test_api_uploads_voice_and_downloads_without_leaking_the_token():
    api = TelegramAPI("123:SECRET")

    def handler(req):
        if req.url.path.endswith("/sendVoice"):
            body = req.read()
            assert b'name="chat_id"' in body and b"OggS" in body and b'filename="loji.ogg"' in body
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        if req.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": json.loads(req.content)["file_id"]}})
        return httpx.Response(200, content=b"data") if req.url.path == "/file/bot123:SECRET/voice/1.oga" \
            else httpx.Response(404)
    api._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert api.send_voice(ME, b"OggS")["message_id"] == 1
    assert api.download("voice/1.oga") == b"data"
    with pytest.raises(TelegramError) as e:
        api.download("nope")
    assert "404" in str(e.value) and "SECRET" not in str(e.value)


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


def test_memory_commands():
    class Core(FakeCore):
        saved = [{"id": 3, "fact": "Timothy likes nasi goreng."}]

        def facts(self):
            return list(self.saved)

        def forget_fact(self, fact_id):
            self.saved = [f for f in self.saved if f["id"] != fact_id]
    api, core = FakeAPI(), Core()
    bot = LojiBot(Settings(bot_token="t", allowed_user_id=ME), api, core)
    for text in ("/memory", "/forget", "/forget 9", "/forget 3", "/memory"):
        bot.on_command(ME, text)
    sent = [m["text"] for m in api.sent]
    assert "3. Timothy likes nasi goreng." in sent[0] and "number from /memory" in sent[1]
    assert "no memory number 9" in sent[2] and sent[3] == "Forgotten: Timothy likes nasi goreng." and "Nothing yet" in sent[4]
