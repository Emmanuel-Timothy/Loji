"""Avatar tests. Logic tests always run; Tk tests skip without a display."""
import json
import os
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from clients.avatar.client import CoreError, LojiClient
from clients.avatar.expressions import ERROR, EXPRESSIONS, STATES, approach, resolve
from loji.persona import EMOTIONS


def test_every_persona_emotion_has_a_face():
    assert set(EMOTIONS) == set(EXPRESSIONS)


def test_emotion_aliases_and_sprite_fallbacks_point_at_real_emotions():
    from loji.persona import EMOTION_ALIASES
    assert set(EMOTION_ALIASES.values()) <= set(EMOTIONS)
    assert not set(EMOTION_ALIASES) & set(EMOTIONS)
    pytest.importorskip("tkinter")
    from clients.avatar.renderers.sprites import FALLBACK
    assert set(FALLBACK) | set(FALLBACK.values()) <= set(EMOTIONS)


def test_states_and_transitions():
    assert resolve("happy", "error") is ERROR
    assert resolve("happy", "thinking") == EXPRESSIONS["thinking"]
    assert resolve("sad", "listening").look_y == 0.0
    a, b = EXPRESSIONS["neutral"], EXPRESSIONS["happy"]
    mid = approach(a, b, 0.5)
    assert mid.mouth_curve == pytest.approx((a.mouth_curve + b.mouth_curve) / 2)
    assert approach(a, b, 1.0) == b
    assert set(STATES) == {"idle", "listening", "thinking", "speaking", "error"}


class _Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send(200, {"status": "ok", "model": "m", "ollama": True})
        elif self.path.startswith("/history"):
            self._send(200, {"messages": [{"role": "user", "content": "hi"}]})
        else:
            self._send(404, {"detail": "nope"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body.get("attachments"):
            self._send(422, {"detail": f"I can't read {body['attachments'][0]['name']}."})
        elif body["message"] == "busy":
            self._send(409, {"detail": "An action is waiting for approval"})
        else:
            self._send(200, {"reply": "Halo!", "emotion": "happy", "auth": self.headers.get("Authorization")})


@pytest.fixture
def fake_core():
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_client_roundtrip_and_errors(fake_core):
    c = LojiClient(fake_core, token="t")
    assert c.health()["ollama"] is True
    assert c.history() == [{"role": "user", "content": "hi"}]
    r = c.chat("你好")
    assert r["emotion"] == "happy" and r["auth"] == "Bearer t"
    with pytest.raises(CoreError, match="409.*approval"):
        c.chat("busy")
    with pytest.raises(CoreError, match="can't reach"):
        LojiClient("http://127.0.0.1:1", timeout=2).health()
    with pytest.raises(CoreError, match="^I can't read a.exe"):
        c.chat("", attachments=[("a.exe", b"MZ")])
    with pytest.raises(CoreError, match="can't open gone.txt"):
        c.chat("", attachments=[("gone.txt", Path("/nowhere/gone.txt"))])


# ---- Tk ----------------------------------------------------------------------
tk = pytest.importorskip("tkinter")


def test_face_renderer_draws_everything(root):
    from clients.avatar.renderers import make_renderer
    r = make_renderer("face", root, 300, 260)
    for name in EXPRESSIONS:
        r.set_emotion(name)
        for state in STATES:
            r.set_state(state)
            r.set_talk_level(0.8)
            r.tick(0.05)
            assert r.canvas.find_all()
    with pytest.raises(ValueError):
        make_renderer("nope", root, 10, 10)


@pytest.mark.parametrize("style", ["anime", "redline"])
def test_anime_styles_draw_every_emotion_and_state(root, style):
    pytest.importorskip("PIL")
    from clients.avatar.renderers import make_renderer
    r = make_renderer(style, root, 480, 340)
    r.next_blink = r.next_glance = 1e9
    faces = {}
    for name in EXPRESSIONS:
        r.set_emotion(name)
        for state in STATES:
            r.set_state(state)
            r.set_talk_level(0.8)
            r.tick(0.1)
        r.set_state("idle")
        for _ in range(8):
            r.tick(0.1)
        r.t = r.bob_phase = 0.0
        faces[name] = r.render().crop((150, 110, 330, 250)).tobytes()   # the face, without effects around it
    assert len(set(faces.values())) == len(EXPRESSIONS)                 # no two emotions look the same
    red = make_renderer("redline", root, 480, 340).render().crop((60, 40, 420, 330))
    assert all(p[0] >= p[1] and p[0] >= p[2] for p in zip(*[iter(red.tobytes())] * 3))    # nothing but red on black


def _png(root, path, color):
    img = tk.PhotoImage(master=root, width=8, height=8)
    img.put(color, to=(0, 0, 8, 8))
    img.write(str(path), format="png")


@pytest.mark.parametrize("use_pillow", [False, True])
def test_sprite_renderer_fallbacks(root, tmp_path, use_pillow):
    from clients.avatar.renderers import SpriteRenderer
    for name, col in (("neutral", "#888888"), ("happy", "#ffff00"), ("happy_talk", "#ff0000"),
                      ("thinking", "#0000ff")):
        _png(root, tmp_path / f"{name}.png", col)
    r = SpriteRenderer(root, 100, 100, sprite_dir=tmp_path, use_pillow=use_pillow)
    r.set_emotion("excited")              # missing -> happy
    r.tick(0.03)
    assert r.shown == "happy"
    r.set_state("speaking"); r.set_talk_level(1.0); r.tick(0.03)
    assert r.shown == "happy_talk"
    r.set_emotion("curious"); r.set_state("idle"); r.tick(0.03)   # curious -> thinking
    assert r.shown == "thinking"
    r.set_emotion("annoyed"); r.tick(0.03)                         # -> neutral
    assert r.shown == "neutral"
    with pytest.raises(FileNotFoundError):
        SpriteRenderer(root, 10, 10, sprite_dir=tmp_path / "missing")


class FakeClient:
    def __init__(self):
        self.sent, self.files = [], []

    def health(self):
        return {"model": "qwen3:8b", "ollama": True, "tools_enabled": False}

    def history(self, limit=20):
        return [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "hello"}]

    def pending(self):
        return []

    def chat(self, message, use_tools=None, attachments=None):
        self.sent.append(message)
        self.files.append(attachments)
        if message == "down":
            raise CoreError("can't reach Loji core")
        if message == "delete":
            return {"reply": "Before I do that, I need your OK.", "emotion": "concerned",
                    "pending_action": {"run_id": "r1", "summary": "rm old"}}
        return {"reply": "Aku senang!", "emotion": "warm"}

    voice = {"installed": False, "installing": False, "progress": "", "error": ""}

    def voice_status(self, size=False):
        return {**self.voice, "download_mb": 1234} if size else self.voice

    def voice_install(self):
        self.voice = {**self.voice, "installed": True}
        return {"installed": False, "installing": True, "progress": "Listening 10%", "error": ""}

    def voice_warm_up(self):
        return {"ok": True}

    def voice_listen(self, audio):
        return audio.decode()

    def confirm(self, run_id, approve):
        return {"reply": "Done." if approve else "Okay, left it.", "emotion": "happy"}


def _pump(app, root, seconds, cond=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        app.step(time.monotonic(), 0.05)
        root.update()
        time.sleep(0.01)


def test_app_chat_flow(root):
    from clients.avatar.app import AvatarApp, Settings
    fc = FakeClient()
    app = AvatarApp(root, replace(Settings(), emotion_hold_seconds=0.3, chars_per_second=60), fc)
    _pump(app, root, 2, lambda: "qwen3:8b" in app.status.cget("text"))
    assert "earlier" in app.log.get("1.0", "end")

    app.entry.insert(0, "halo")
    app.send()
    assert app.state == "thinking" and fc.sent == ["halo"]
    _pump(app, root, 2, lambda: app.state == "speaking")
    assert app.emotion == "warm"
    _pump(app, root, 3, lambda: app.state == "idle")
    assert app.log.get("1.0", "end").rstrip().endswith("Aku senang!")
    _pump(app, root, 2, lambda: app.emotion == "neutral")
    assert app.emotion == "neutral"

    app.entry.insert(0, "delete"); app.send()
    _pump(app, root, 2, lambda: app.pending is not None)
    app.entry.insert(0, "blocked"); app.send()
    assert fc.sent[-1] == "delete"               # no new chat while an approval is pending
    app._confirm(True)
    _pump(app, root, 3, lambda: app.state == "idle" and "Done." in app.log.get("1.0", "end"))
    assert app.pending is None and "Done." in app.log.get("1.0", "end")

    app.entry.delete(0, "end"); app.entry.insert(0, "down"); app.send()
    _pump(app, root, 2, lambda: app.state == "error")
    assert app.state == "error" and not app.busy


def test_attaching_files(root, tmp_path, monkeypatch):
    from clients.avatar import app as mod
    f = tmp_path / "a very long file name for homework.pdf"
    f.write_bytes(b"x")
    fc = FakeClient()
    app = mod.AvatarApp(root, mod.Settings(), fc, data_dir=tmp_path)
    monkeypatch.setattr(mod.filedialog, "askopenfilenames", lambda **k: (str(f), str(tmp_path / "missing.txt")))
    app.choose_files()
    assert app.files == [(f.name, f)] and "can't open missing.txt" in app.log.get("1.0", "end")
    monkeypatch.setattr(mod, "clipboard_files", lambda: [("pasted.png", b"png")])
    assert app._on_paste(None) == "break" and len(app.files_bar.winfo_children()) == 2
    monkeypatch.setattr(mod, "clipboard_files", lambda: [])
    assert app._on_paste(None) is None                     # text pastes as usual
    app.add_files([("huge.bin", b"0" * (mod.MAX_FILE + 1))])
    assert "too big" in app.log.get("1.0", "end") and len(app.files) == 2

    app.entry.insert(0, "down"); app.send()                # fails: files and text come back
    _pump(app, root, 2, lambda: app.state == "error")
    assert len(app.files) == 2 and app.entry.get() == "down"
    app._remove_file(0)
    app.entry.delete(0, "end"); app.send()                 # a file alone is enough
    _pump(app, root, 2, lambda: app.state == "speaking")
    assert fc.sent[-1] == "" and fc.files[-1] == [("pasted.png", b"png")]
    assert app.files == [] and "[pasted.png]" in app.log.get("1.0", "end")
    _pump(app, root, 3, lambda: app.state == "idle")
    app.add_files([("a.png", b"a")])
    app._on_words("what is this?")                         # a spoken question takes the files along
    assert "[a.png]\nwhat is this?" in app.log.get("1.0", "end") and app.files == []
    _pump(app, root, 2, lambda: len(fc.files) > 2)
    assert fc.sent[-1] == "what is this?" and fc.files[-1] == [("a.png", b"a")]


class FakeEars:
    active = False

    def start(self, on_done):
        self.active, self.on_done = True, on_done

    def finish(self):
        self.active = False
        self.on_done(b"halo lewat suara")

    def cancel(self):
        self.active = False


class FakeSpeaker:
    active, level = False, 0.6

    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)
        self.active = True

    def stop(self):
        self.active = False


def test_voice_download_talking_and_hushing(root, tmp_path):
    from clients.avatar.app import AvatarApp, Settings
    from loji.voice import read_voice_switch, write_voice_switch
    fc = FakeClient()
    app = AvatarApp(root, replace(Settings(), chars_per_second=500), fc, data_dir=tmp_path)
    app.ears, app.speaker = FakeEars(), FakeSpeaker()
    log = lambda: app.log.get("1.0", "end")
    _pump(app, root, 2, lambda: "earlier" in log())
    assert app.voice_btn.cget("text") == "Get voice"
    app.listen()                                                    # nothing is downloaded without a second click
    _pump(app, root, 2, lambda: "1,234 MB" in log())
    assert not app.ears.active and app.next_install_check is None
    app.toggle_voice()
    _pump(app, root, 2, lambda: "10%" in app.voice_btn.cget("text"))
    _pump(app, root, 4, lambda: app.voice_ready)
    assert "My voice is ready" in log() and app.voice_btn.cget("text") == "Voice on"

    app.listen()
    assert app.ears.active and app.state == "listening" and app.talk_btn.cget("text") == "Done"
    _pump(app, root, 0.2)
    assert app.state == "listening"
    app.listen()                                                    # Done: stop early
    _pump(app, root, 3, lambda: app.speaker.said)
    assert fc.sent == ["halo lewat suara"] and app.speaker.said == ["Aku senang!"]
    _pump(app, root, 0.5)
    assert app.state == "speaking" and app.talk > 0.4                # text is out, she's still talking
    app._escape()
    _pump(app, root, 1, lambda: app.state == "idle")
    assert app.state == "idle" and app.talk == 0.0

    app.listen()
    app._escape()
    assert not app.busy and app.state == "idle" and app.talk_btn.cget("text") == "Talk"
    app._on_heard(None)
    assert "didn't hear" in log()

    app.toggle_voice()
    assert read_voice_switch(tmp_path / "voice.json") is False
    app.speak("quiet", "happy")
    assert app.speaker.said == ["Aku senang!"]
    write_voice_switch(tmp_path / "voice.json", True)               # the control window switches it on
    app.follow_voice()
    assert app.voice_on and app.voice_btn.cget("text") == "Voice on"


def test_switching_styles_keeps_the_mood_and_is_remembered(root, tmp_path):
    pytest.importorskip("PIL")
    from clients.avatar.app import AvatarApp, Settings, saved_style
    f = tmp_path / "data" / "avatar.json"
    assert saved_style(f) is None
    app = AvatarApp(root, Settings(), FakeClient(), style_file=f)
    first = app.renderer
    assert first.name == "anime" and app.style_btn.cget("text") == "Red line"
    app.set_emotion("jealous")
    app.set_state("listening")
    app.switch_style()
    assert (app.renderer.name, app.renderer.emotion, app.renderer.state) == ("redline", "jealous", "listening")
    assert app.style_btn.cget("text") == "Colour" and saved_style(f) == "redline"
    app.switch_style()
    assert app.renderer is first and saved_style(f) == "anime"
    f.write_text("not json")
    assert saved_style(f) is None


def test_missing_pillow_falls_back_to_the_simple_face(root, monkeypatch):
    from clients.avatar.app import AvatarApp, Settings
    from clients.avatar.renderers import RENDERERS
    monkeypatch.setitem(RENDERERS, "anime", None)
    app = AvatarApp(root, Settings(), FakeClient())
    assert app.renderer.name == "face" and "pip install" in app.log.get("1.0", "end")


def test_settings_from_config(tmp_path):
    from clients.avatar.app import load_settings
    p = tmp_path / "c.yaml"
    p.write_text("server: {host: 127.0.0.1, port: 9000}\navatar: {renderer: sprites, topmost: true}\n")
    s = load_settings(p)
    assert s.core_url == "http://127.0.0.1:9000" and s.renderer == "sprites" and s.topmost is True
