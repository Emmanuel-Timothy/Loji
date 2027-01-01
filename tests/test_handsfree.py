"""Hands-free: the decisions, the echo canceller and the window. No models, no microphone."""
import io
import time
import wave
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from clients.avatar import handsfree  # noqa: E402
from clients.avatar.echo import EchoCanceller, Played  # noqa: E402
from clients.avatar.handsfree import READ_ALOUD, Hearing, VoiceID, after_name, is_stop, write_json  # noqa: E402
from clients.avatar.voice import BLOCK, RATE  # noqa: E402

QUIET, LOUD, HER = 0.001, 0.1, 0.02     # how loud each block is; the fake detector hears speech above 0.01


class FakeSpeaker:
    def __init__(self):
        self.active, self.level, self.text, self.did = False, 0.0, "", []

    def talk(self, text="Here is a long story."):
        self.active, self.level, self.text = True, 0.5, text

    def stop(self):
        self.active, self.level = False, 0.0
        self.did.append("stop")

    def pause(self):
        self.level = 0.0
        self.did.append("pause")

    def resume(self):
        self.level = 0.5 if self.active else 0.0
        self.did.append("resume")


class Ear:
    """Drives Hearing with blocks of a given loudness."""

    def __init__(self, is_me=None, ready=lambda: True):
        self.said, self.sp, self.next_wake = [], FakeSpeaker(), None
        vad = SimpleNamespace(step=lambda b: float(np.abs(b).max()) > 0.01, reset=lambda: None)
        voice = SimpleNamespace(mine=None if is_me is None else 1, is_me=is_me or (lambda x: True))
        self.h = Hearing(vad, SimpleNamespace(step=self._wake), self.sp, voice, lambda k, v: self.said.append((k, v)), ready)

    def _wake(self, _b):
        w, self.next_wake = self.next_wake, None
        return w

    def hear(self, loud, seconds):
        for _ in range(round(seconds * RATE / BLOCK)):
            self.h.step(np.full(BLOCK, loud, dtype=np.float32))

    def loji(self, ago=0.3):
        self.hear(LOUD, 0.5)
        self.next_wake = int(ago * RATE)

    @property
    def kinds(self):
        return [k for k, _ in self.said]


def test_what_the_quick_check_missed_gets_a_second_one():
    e = Ear()
    e.hear(QUIET, 1)
    e.hear(LOUD, 3)
    e.hear(QUIET, 3)
    assert e.kinds == ["overheard"] and e.h.mode == "idle" and len(e.said[0][1]) > 3 * RATE
    e.h.tell("wake")
    e.hear(QUIET, 1)
    assert e.kinds == ["overheard", "woken", "ready"]
    for quiet_ear, talk in ((Ear(), 20), (Ear(is_me=lambda x: False), 3), (Ear(ready=lambda: False), 3)):
        quiet_ear.hear(LOUD, talk)                  # a film, a stranger, or while she's busy
        quiet_ear.hear(QUIET, 2)
        assert quiet_ear.said == []


def test_her_name_counts_only_at_the_start():
    e = Ear()
    e.hear(LOUD, 3)
    e.next_wake = 0
    e.hear(LOUD, 1)
    e.hear(QUIET, 2)
    assert e.kinds == ["overheard"]


def test_her_name_in_words():
    for t, rest in (("Loji, what time is it?", "what time is it?"), ("Hey, Lodgy. Open my notes", "Open my notes"),
                    ("Low G", ""), ("Loh ji besok hujan?", "besok hujan?"), ("Hai Logi tolong", "tolong"),
                    ("洛基，你好", "你好"), ("Lodzzi!", ""), ("Lodzib besok hujan?", "besok hujan?"),
                    ("Hey, Luigi, open it", "open it")):
        assert after_name(t) == rest, t
    for t in ("The logic is wrong", "Logic first", "Lodging was cheap", "Lo jadi pergi?", "Log in please", "Lucy called",
              "Lodge", "逻辑很好", "Low glass", "I said Loji", ""):
        assert after_name(t) is None, t


def test_name_and_question_in_one_breath():
    e = Ear()
    e.loji()
    e.hear(LOUD, 2)
    e.hear(QUIET, 1.5)
    assert e.kinds == ["woken", "heard"]            # no chime while you're already talking
    clip = e.said[1][1]
    assert 2.5 * RATE < len(clip) < 3.3 * RATE      # all of it, from her name on


def test_only_her_name_then_the_question():
    e = Ear()
    e.loji(ago=0)
    e.hear(QUIET, 3)
    assert e.kinds == ["woken", "ready"]
    e.hear(LOUD, 1)
    e.hear(QUIET, 1.5)
    assert e.kinds[2:] == ["heard"] and len(e.said[2][1]) < 2.2 * RATE      # not the silence before it
    e.loji(ago=0)
    e.hear(QUIET, 9)
    assert e.kinds[3:] == ["woken", "ready", "nothing"]


def test_the_name_does_nothing_while_she_is_busy():
    e = Ear(ready=lambda: False)
    e.loji()
    e.hear(LOUD, 2)
    assert e.said == []


def test_a_tv_cannot_keep_her_listening_forever():
    e = Ear()
    e.loji()
    e.hear(LOUD, 35)
    assert e.kinds == ["woken", "heard"]


def test_her_name_stops_her_unless_she_said_it_herself():
    e = Ear()
    e.sp.talk("I am Loji, nice to meet you.")
    e.next_wake = 0
    e.hear(HER, 1)
    assert e.said == [] and e.sp.active
    e.sp.talk("Nice to meet you.")
    e.next_wake = 0
    e.hear(HER, 0.1)
    assert e.kinds == ["woken"] and not e.sp.active


def test_talking_over_her_stops_her():
    e = Ear()
    e.sp.talk()
    e.hear(HER, 4)
    assert e.sp.did == []                           # her own voice is not an interruption
    e.hear(LOUD, 2)
    e.hear(QUIET, 1.5)
    assert e.sp.did[:2] == ["pause", "stop"] and e.kinds == ["woken", "heard"]
    assert len(e.said[1][1]) > 2 * RATE             # the first words, said over her, are in there


def test_a_cough_only_pauses_her():
    e = Ear()
    e.sp.talk()
    e.hear(HER, 4)
    e.hear(LOUD, 0.35)
    e.hear(QUIET, 1)
    assert e.kinds == ["maybe stop"] and e.sp.did == ["pause"] and e.sp.active
    e.h.tell("resume")
    e.hear(QUIET, 0.1)
    assert e.sp.did == ["pause", "resume"] and e.h.mode == "idle"


def test_a_stranger_neither_stops_nor_asks_her():
    e = Ear(is_me=lambda x: len(x) < 0.8 * RATE)
    e.sp.talk()
    e.hear(HER, 4)
    e.hear(LOUD, 3)
    assert "stop" not in e.sp.did and e.said == [] and e.sp.active
    e = Ear(is_me=lambda x: len(x) < 0.8 * RATE)
    e.loji()
    e.hear(LOUD, 2)
    e.hear(QUIET, 1.5)
    assert e.kinds == ["woken", "stranger"]


def test_the_talk_button_trusts_whoever_presses_it():
    e = Ear(is_me=lambda x: False)
    e.h.tell("listen")
    e.hear(LOUD, 2)
    e.h.tell("finish")
    e.hear(LOUD, 0.1)
    assert e.kinds == ["heard"]
    e.h.tell("listen")
    e.hear(LOUD, 1)
    e.h.tell("cancel")
    e.hear(QUIET, 3)
    assert e.kinds == ["heard"]


def test_stop_words():
    for t in ("Stop.", "stop it!", "Okay, stop.", "Loji, diam dulu.", "Tunggu!", "停。", "别说了", "Wait, wait.", "Udah, cukup ya"):
        assert is_stop(t), t
    for t in ("Stop the music", "Wait, what did you say?", "Tunggu, maksudku besok", "停车场在哪里", "Enough about me", ""):
        assert not is_stop(t), t


def test_voice_id(tmp_path):
    def embed(x):
        v = np.array([x[0], 1 - x[0], 0.0], dtype=np.float32)
        return v / np.linalg.norm(v)
    clip = lambda who: np.full(2 * RATE, who, dtype=np.float32)
    v = VoiceID(tmp_path / "my_voice.json", embed, 0.8)
    assert v.is_me(clip(0))                         # nobody learned yet: everyone is welcome
    assert not v.learn([clip(1), clip(0.9), clip(0)]) and not v.path.exists()
    assert v.learn([clip(1), clip(0.95), clip(0.9)])
    again = VoiceID(v.path, embed, 0.8)
    assert again.is_me(clip(1)) and not again.is_me(clip(0))
    assert again.is_me(clip(0)[:RATE // 2])         # too short to tell
    again.forget()
    assert again.is_me(clip(0)) and not v.path.exists()
    write_json(v.path, {"voice": [1.0, 0.0]})       # made by another model: don't lock him out
    assert VoiceID(v.path, embed, 0.8).is_me(clip(0))


def test_her_voice_is_taken_out_of_the_microphone_and_yours_stays():
    rng = np.random.default_rng(1)
    swell = np.repeat(np.abs(rng.normal(size=80)) + 0.1, RATE // 5)
    her = (rng.normal(size=16 * RATE) * swell * 0.05).astype(np.float32)
    room = np.r_[1, rng.normal(size=1500) * np.exp(-np.arange(1500) / 300) * 0.1]
    delay = 2500
    back = np.r_[np.zeros(delay), np.convolve(her, room)][:len(her)]
    you = np.zeros(len(her))
    at = 12 * RATE
    you[at:at + RATE] = rng.normal(size=RATE) * 0.05
    mic = (back + you).astype(np.float32)
    played = Played()
    echo, out, t0 = EchoCanceller(played), [], 10 ** 7
    for i in range(0, len(mic) - BLOCK, BLOCK):
        played.add(t0 + i, her[i:i + BLOCK])
        out.append(echo.clean(mic[i:i + BLOCK], t0 + i))
    out = np.concatenate(out)
    power = lambda x: float(np.mean(np.square(x)))
    assert power(out[6 * RATE:at]) < 0.03 * power(mic[6 * RATE:at])
    assert power(out[at:at + RATE] - you[at:at + RATE]) < 0.1 * power(you[at:at + RATE])
    quiet = EchoCanceller(Played())
    assert all((quiet.clean(mic[i:i + BLOCK], i) == mic[i:i + BLOCK]).all() for i in range(0, RATE, BLOCK))


# ---- the window ----------------------------------------------------------------------
@pytest.fixture
def app(root, tmp_path, monkeypatch):
    from clients.avatar import app as module
    from tests.test_avatar import FakeClient

    class FakeHands:
        active = knows_me = False

        def __init__(self, *a):
            self.emit, self.ready, self.told, self.learned = a[3], a[4], [], None

        def start(self):
            self.active = True

        def stop(self):
            self.active = False

        def tell(self, command):
            self.told.append(command)

        def learn(self, clips):
            self.learned = clips
            self.knows_me = True
            return True

        def forget(self):
            self.knows_me = False
    monkeypatch.setattr(module, "HandsFree", FakeHands)
    monkeypatch.setattr(module, "chime", lambda: None)
    client = FakeClient()
    client.voice = {**client.voice, "installed": True, "handsfree": True}
    client.heard = b""
    client.voice_listen = lambda audio: setattr(client, "heard", audio) or client.words
    a = module.AvatarApp(root, module.Settings(renderer="face"), client, tmp_path / "avatar.json", tmp_path)
    a.client.words = "what time is it"
    a.pump = lambda until, seconds=5: _pump(a, until, seconds)
    a.pump(lambda: a.voice_ready)
    return a


def _pump(app, until, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        app.step(time.monotonic(), 0.03)
        time.sleep(0.01)
    assert until()


def log(app):
    return app.log.get("1.0", "end")


def test_window_wakes_listens_and_answers(app, tmp_path):
    assert app.hands_btn.cget("text") == "Hands-free off"
    app.toggle_hands()
    assert app.hands.active and "Hands-free is on" in log(app) and app.me_btn.cget("text") == "Anyone's voice"
    app.hands.emit("woken", None)
    app.pump(lambda: app.state == "listening")
    assert not app.hands.ready() and app.talk_btn.cget("text") == "Done"
    app.hands.emit("heard", np.zeros(RATE))
    app.pump(lambda: "what time is it" in log(app))
    with wave.open(io.BytesIO(app.client.heard)) as w:
        assert w.getnframes() == RATE
    app.pump(lambda: app.hands.ready())

    app.client.words = "Stop."                      # hushing her is not a question
    app.hands.emit("woken", None)
    app.hands.emit("heard", np.zeros(RATE))
    app.pump(lambda: app.talk_btn.cget("text") == "Talk" and not app.busy)
    assert "Stop." not in log(app)
    app.toggle_hands()
    assert not app.hands.active and handsfree.read_json(tmp_path / "handsfree.json") == {"on": False}


def test_window_checks_what_it_overheard(app):
    app.toggle_hands()
    app.client.words = "I'm going to the shop."
    app.hands.emit("overheard", np.zeros(RATE))
    app.pump(lambda: app.client.heard and not app.checking)
    assert "shop" not in log(app) and not app.client.sent
    app.client.words = "Lodgy, how are you?"
    app.hands.emit("overheard", np.zeros(RATE))
    app.pump(lambda: app.client.sent == ["how are you?"])
    app.pump(lambda: app.hands.ready() and app.state == "idle", 10)
    app.client.words = "Loji!"
    app.hands.emit("overheard", np.zeros(RATE))
    app.pump(lambda: app.hands.told == ["wake"])
    app.hands.emit("woken", None)
    app.client.words, app.hands.told = "Loji.", []
    app.hands.emit("heard", np.zeros(RATE))
    app.pump(lambda: app.hands.told == ["wake"] and not app.busy)
    app.hands.emit("woken", None)
    app.client.words = "[BLANK_AUDIO]"
    app.hands.emit("heard", np.zeros(RATE))
    app.pump(lambda: "couldn't make out" in log(app))
    assert app.client.sent == ["how are you?"]


def test_window_learns_and_forgets_a_voice(app):
    app.toggle_hands()
    app.teach_voice()
    for i in range(len(READ_ALOUD)):
        assert READ_ALOUD[i] in log(app) and not app.hands.ready()
        app.hands.emit("heard", np.zeros(4 * RATE))
        app.pump(lambda: app.lesson is None or len(app.lesson) == i + 1)
    assert len(app.hands.learned) == 3 and app.me_btn.cget("text") == "Only my voice" and app.hands.ready()
    app.teach_voice()
    assert app.me_btn.cget("text") == "Anyone's voice" and not app.hands.knows_me


def test_window_maybe_stop_and_a_lost_microphone(app):
    app.toggle_hands()
    for words in ("blah blah", "stop"):
        app.client.words, app.hands.told = words, []
        stopped = []
        app.speaker.stop = lambda: stopped.append(1)
        app.hands.emit("maybe stop", np.zeros(RATE))
        app.pump(lambda: app.hands.told == ["resume"])
        assert bool(stopped) == (words == "stop")
    app.hands.emit("woken", None)
    app.pump(lambda: app.state == "listening")
    app.hands.emit("error", "the microphone went silent")
    app.pump(lambda: not app.hands.active)
    assert "Hands-free is off now" in log(app) and not app.busy and app.talk_btn.cget("text") == "Talk"


def test_window_asks_before_the_download(app):
    app.client.voice = {**app.client.voice, "handsfree": False}
    app.hands_ready = False
    app.toggle_hands()
    app.pump(lambda: "one more download of 1,234 MB" in log(app))
    assert not app.hands.active
    app.client.voice_install = lambda: app.client.voice.update(handsfree=True) or app.client.voice
    app.toggle_hands()
    app.pump(lambda: app.hands.active)
