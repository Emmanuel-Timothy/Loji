"""Voice tests: no models, no sound card, no network."""
import io
import tarfile
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from loji.config import load_config
from loji.server import create_app
from loji.voice import models, read_voice_switch, write_voice_switch
from loji.voice.engine import WINDOW, VoiceEngine, windows
from loji.voice.models import Installer, Model, VoiceError, installed
from loji.voice.text import by_script, clean, pieces

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")


def test_pieces_have_the_right_language():
    assert pieces("Hi Timothy! How are you today? Aku kangen kamu, tau nggak?") == [
        ("Hi Timothy! How are you today?", "en"), ("Aku kangen kamu, tau nggak?", "id")]
    assert [p[1] for p in pieces("你好，Timothy！今天过得怎么样？")] == ["zh", "zh"]
    # "Hmm" alone says nothing about the language: follow the rest of the reply
    assert pieces("Hmm.\nAku nggak yakin soal itu, tapi boleh dicoba.")[0][1] == "id"


def test_english_words_inside_chinese():
    assert by_script("我今天在用 Python 写代码。") == [("我今天在用", "zh"), ("Python", "en"), ("写代码。", "zh")]
    assert by_script("你好，Timothy！") == [("你好，", "zh"), ("Timothy！", "en")]
    assert by_script("用C++和VS Code写3个程序") == [
        ("用", "zh"), ("C++", "en"), ("和", "zh"), ("VS Code", "en"), ("写3个程序", "zh")]
    assert by_script("今天有3件事。") == [("今天有3件事。", "zh")]


def test_things_that_are_not_for_the_ear_are_left_out():
    text = clean("**Hi** 😊 see [the docs](https://a.b/c) or https://x.y/z\n\n```py\nprint(1)\n```\n"
                 "- one\n- 2.5 GB, `ok`\n---\nsnake_case")
    assert text == "Hi see the docs or\none\n2.5 GB, ok\nsnake_case"
    assert pieces("😊 ... ```x```") == []


def test_long_text_is_cut_but_nothing_is_lost():
    en = ", ".join(["this is a rather long part of the sentence"] * 30)
    zh = "今天的天气非常好" * 40
    for text, limit in ((en, 220), (zh, 80)):
        got = pieces(text)
        assert len(got) > 1 and all(len(p) <= limit for p, _ in got)
        assert "".join(p for p, _ in got).replace(" ", "") == text.replace(" ", "")


def test_voice_switch(tmp_path):
    f = tmp_path / "data" / "voice.json"
    assert read_voice_switch(f) is True
    write_voice_switch(f, False)
    assert read_voice_switch(f) is False
    f.write_text("broken")
    assert read_voice_switch(f) is True


# ---- download ------------------------------------------------------------------
def _archive(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"top/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def shop(monkeypatch):
    """A fake GitHub with two small models. shop.cut = drop the connection after this many bytes."""
    import os
    files = {"a.tar.bz2": _archive({"m.onnx": os.urandom(3000), "sub/x": b"1", "big.onnx": b"no"}), "v.onnx": b"vad"}
    monkeypatch.setattr(models, "HANDSFREE", {})
    monkeypatch.setattr(models, "MODELS", {
        "main": Model("Main", "https://h/a.tar.bz2", ("m.onnx",), keep=("m.onnx", "x")),
        "vad": Model("Vad", "https://h/v.onnx", ("v.onnx",))})
    s = SimpleNamespace(cut=None, ranges=[], files=files)

    def handler(req):
        data = s.files[req.url.path[1:]]
        if req.method == "HEAD":
            return httpx.Response(200, headers={"content-length": str(len(data) * 1000)})
        start = req.headers.get("range")
        s.ranges.append(start)
        offset = int(start[6:-1]) if start else 0
        body = data[offset:]
        cut, s.cut = s.cut, None
        return httpx.Response(206 if start else 200, headers={"content-length": str(len(body))},
                              stream=httpx.ByteStream(body[:cut] if cut else body))
    s.client = httpx.Client(transport=httpx.MockTransport(handler))
    return s


def test_install_resumes_and_keeps_only_what_is_needed(tmp_path, shop):
    inst = Installer(tmp_path, shop.client)
    st = inst.status(size=True)
    assert st["installed"] is False and st["download_mb"] >= 3
    inst.pause = 0
    shop.cut = 1000                             # drops once: it carries on by itself
    inst.start()
    inst._thread.join(5)
    assert shop.ranges == [None, "bytes=1000-", None]
    assert inst.status() == {"installed": True, "handsfree": True, "installing": False, "progress": "", "error": ""}
    assert sorted(p.name for p in (tmp_path / "a").rglob("*")) == ["m.onnx", "sub", "x"]
    assert not list(tmp_path.glob("*.part")) and not list(tmp_path.glob("*.tmp"))


def test_install_gives_up_when_nothing_arrives(tmp_path, shop):
    def dead(req):
        raise httpx.ReadTimeout("timed out")
    inst = Installer(tmp_path, httpx.Client(transport=httpx.MockTransport(dead)))
    inst.pause = 0
    inst.run()
    assert "timed out" in inst.error and not installed(tmp_path, "main")


def test_a_broken_download_is_reported_and_not_kept(tmp_path, shop):
    shop.files["a.tar.bz2"] = b"<html>sorry</html>"
    inst = Installer(tmp_path, shop.client)
    inst.run()
    assert inst.error and not installed(tmp_path, "main") and not list(tmp_path.iterdir())


# ---- engine ----------------------------------------------------------------------
class FakeEngine(VoiceEngine):
    """Beeps instead of speech; hears back how long each recording was."""

    def say(self, text, lang, speaker=None):
        rate = 24000 if lang == "zh" else 44100
        return np.sin(np.arange(rate // 2) / 20).astype(np.float32) * 0.5, rate

    def _get(self, key):
        class Stream(SimpleNamespace):
            def set_option(self, k, v):
                self.opt = (k, v)

            def accept_waveform(self, rate, x):
                self.result = SimpleNamespace(text=f" heard {len(x) / rate:.1f}", lang="id")
        return SimpleNamespace(create_stream=Stream, decode_stream=lambda s: None)


def test_speak_and_listen_round_trip(tmp_path):
    eng = FakeEngine(tmp_path)
    reply = "Halo Timothy, aku di sini kok. Ini sudah malam banget, ya? 你好！"
    ogg, parts = eng.speak(reply, fmt="ogg")
    assert parts == 3 and ogg[:4] == b"OggS" and b"OpusHead" in ogg[:100]     # what Telegram calls a voice message
    assert eng.listen(ogg) == {"text": "heard 2.0", "language": "id"}
    wav, _ = eng.speak(reply, part=2)
    assert sf.info(io.BytesIO(wav)).samplerate == 24000
    assert eng.speak(reply, part=3) == (b"", 3)
    with pytest.raises(VoiceError, match="can't read"):
        eng.listen(b"nonsense")
    silent = io.BytesIO()
    sf.write(silent, np.zeros(16000), 16000, format="WAV")
    assert eng.listen(silent.getvalue()) == {"text": "", "language": ""}


def test_long_recordings_are_cut_in_a_pause():
    rate = 1000
    audio = np.ones(70 * rate, dtype=np.float32)
    audio[25 * rate:25 * rate + 300] = 0
    got = windows(audio, rate)
    assert sum(map(len, got)) == len(audio) and all(len(w) <= WINDOW * rate for w in got)
    assert 25 * rate <= len(got[0]) <= 25 * rate + 300


def test_stage_directions_are_not_spoken():
    said = lambda t: " ".join(s for s, _ in pieces(t))
    assert said("晚安！🌙 （用温柔的语气说） 祝你做个好梦。") == "晚安！ 祝你做个好梦。"
    assert "berbicara" not in said("Selamat malam! (berbicara dengan pelan dan jelas) Tidur nyenyak ya.")
    assert "Nǐ" not in said('"你好，再见。" (Nǐ hǎo, zàijiàn.) It means hello, goodbye.')
    assert said("Selamat malam! Voice note sent. Tidur nyenyak ya.") == "Selamat malam! Tidur nyenyak ya."
    assert said("晚安，祝你做个好梦🌙 语音已发送，需要更多练习可以告诉我哦！").startswith("晚安")
    assert said("Voice note sent!") == "Voice note sent!"        # never silent
    assert "(about 5 km)" in said("It's far (about 5 km) from here.")


def test_a_lesson_is_said_in_two_languages():
    from loji.phrases import MANDARIN, mandarin_lesson
    lesson = mandarin_lesson("Using your voice Give me audio practice Chinese", "English")
    assert len(lesson.splitlines()) == 5 and all(ln.endswith(")") for ln in lesson.splitlines())
    assert mandarin_lesson("Kasih aku latihan bahasa Mandarin", "Indonesian")
    for other in ("teach me to cook Chinese food", "hello", "practice English with me", "你好"):
        assert mandarin_lesson(other, "English") == ""
    for zh, _, en, idn in MANDARIN:
        assert [lang for _, lang in by_script(f"{zh} ({en})")][-1] == "en", en
        assert [lang for _, lang in by_script(f"{zh} ({idn})")][-1] == "id", idn


def test_higher_pitch_keeps_the_length(tmp_path):
    """A stand-in voice hums at 200 Hz and really speaks slower when told to."""
    pytest.importorskip("sherpa_onnx")
    rate = 44100

    def generate(text, cfg):
        n = round(rate / cfg.speed)
        return SimpleNamespace(samples=0.5 * np.sin(2 * np.pi * 200 * np.arange(n) / rate), sample_rate=rate)
    eng = VoiceEngine(tmp_path, speed=1.0, pitch=1.3)
    eng._models["main"] = SimpleNamespace(num_speakers=10, generate=generate)
    x, r = eng.say("hi", "en")
    hz = np.abs(np.fft.rfft(x)).argmax() * r / len(x)
    assert r == rate and len(x) == pytest.approx(rate, abs=2) and hz == pytest.approx(260, abs=1)
    assert np.abs(x).max() == pytest.approx(0.5, abs=0.05)


def test_the_main_voice_says_english_words_in_chinese(tmp_path):
    pytest.importorskip("sherpa_onnx")
    said = []

    def voice(name, rate, n):
        def generate(text, cfg):
            said.append((name, text))
            return SimpleNamespace(samples=np.full(n, 0.1 if name == "main" else 0.3), sample_rate=rate)
        return SimpleNamespace(num_speakers=n, generate=generate)
    eng = VoiceEngine(tmp_path)
    eng._models.update(main=voice("main", 44100, 44100), chinese=voice("chinese", 16000, 16000))
    x, rate = eng.say("我在用 Python 写代码。", "zh")
    assert said == [("chinese", "我在用"), ("main", "Python"), ("chinese", "写代码。")]
    assert rate == 44100 and len(x) == pytest.approx(3 * 44100, abs=5)
    assert x[66150] == pytest.approx(0.3, abs=0.03)     # the quieter voice is raised to match

    eng.pitch = 1.25                                    # her cute pitch leaves the Chinese voice alone
    slow = []
    eng._models["chinese"].generate = lambda t, cfg: slow.append(cfg.speed) or SimpleNamespace(
        samples=np.full(16000, 0.3), sample_rate=16000)
    eng.say("你好。", "zh")
    assert slow == [pytest.approx(0.9)]


def test_sherpa_accepts_our_settings(tmp_path):
    """The real library, without models: a renamed option would fail here."""
    pytest.importorskip("sherpa_onnx")
    eng = VoiceEngine(tmp_path)
    vocoder = models.model_dir(tmp_path, "vocoder")
    vocoder.mkdir()
    (vocoder / "vocos-16khz-univ.onnx").touch()
    for load in (eng._load_main, eng._load_chinese):
        with pytest.raises(VoiceError, match="damaged"):
            load(tmp_path)
    with pytest.raises(VoiceError, match="installed yet"):
        eng.say("hi", "en")


# ---- core routes -----------------------------------------------------------------
@pytest.fixture
def core(tmp_path):
    from dataclasses import replace
    cfg = replace(load_config(), db_path=tmp_path / "t.db", hermes_api_key="")
    llm = SimpleNamespace(ping=lambda: True, close=lambda: None)
    with TestClient(create_app(cfg, llm=llm, voice=FakeEngine(tmp_path))) as c:
        yield c


def test_voice_routes(core):
    assert core.get("/voice").json()["installed"] is False and core.get("/health").json()["voice"] is False
    r = core.post("/voice/speak", json={"text": "Hello there, how are you? 你好！", "part": 0})
    assert r.headers["x-parts"] == "2" and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
    assert core.post("/voice/speak", json={"text": "Hello", "part": 1}).status_code == 204
    assert core.post("/voice/listen", content=r.content).json()["text"].startswith("heard")
    r = core.post("/voice/listen", content=b"nope")
    assert r.status_code == 503 and "can't read" in r.json()["detail"]


# ---- the avatar's side -------------------------------------------------------------
def test_speaker_plays_every_part_and_stops_at_once(monkeypatch, tmp_path):
    from clients.avatar import voice
    played = []

    class Out:
        def __init__(self, samplerate, **_):
            self.rate = samplerate

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def write(self, block):
            played.append(len(block) / self.rate)
            time.sleep(0.002)

        def abort(self):
            played.append("stopped")
    monkeypatch.setattr(voice, "_audio", lambda: (np, SimpleNamespace(OutputStream=Out)))
    eng, errors = FakeEngine(tmp_path), []
    client = SimpleNamespace(voice_speak=lambda text, part: eng.speak(text, part)[0])
    s = voice.Speaker(client, errors.append)
    s.say("This is the first sentence. This is the second sentence.")
    levels = []
    while s.active:
        levels.append(s.level)
        time.sleep(0.001)
    assert sum(played) == pytest.approx(2 * 0.68, abs=0.01) and max(levels) == 1.0 and s.level == 0.0

    played.clear()
    s.say("This is a sentence. " * 50)
    while not played:
        time.sleep(0.001)
    s.stop()
    assert not s.active and s.level == 0.0
    s._thread.join(2)
    assert played[-1] == "stopped" and not errors

    client.voice_speak = lambda text, part: 1 / 0
    s.say("x")
    s._thread.join(2)
    assert len(errors) == 1
