"""Hands-free: say "Loji" and she listens, talk over her and she stops, and she can learn to hear only you.

Hearing decides, one 32 ms block at a time. HandsFree feeds it from the microphone. Nothing is
recorded or sent to the core until the wake word, and audio never leaves memory.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from collections import deque
from pathlib import Path

from loji.voice.models import model_dir

from .echo import EchoCanceller, Played
from .voice import BLOCK, NOTHING_HEARD, PAUSE, RATE, SoundError, _audio

LONGEST = 30.0          # a TV in the background must not keep her listening forever
SHORT = 0.8             # seconds of speech below which a voice can't be recognised: those get through
READ_ALOUD = ("Good morning Loji, it's me. Please open the window and tell me what today will bring.",
              "Halo Loji, ini aku. Besok pagi tolong ingatkan aku minum kopi sebelum mulai kerja.",
              "The quick brown fox jumps over the lazy dog, and then it takes a long nap in the sun.")
# How "Loji" may sound, in the model's alphabet: English phones and Chinese syllables.
WAKE_WORDS = ("L OW1 JH IY0", "L OW0 JH IY1", "L OW1 JH IY1", "L AO1 JH IY0", "L AA1 JH IY0",
              "l uò j ī", "l uó j í", "l óu j ī", "l òu j ì")
STOP = re.compile(r"^\W*(?:(?:ok(?:ay|e)?|hey|hei|no|loji|please|tolong|udah|sudah|oke)\W+)*"
                  r"(?:stop(?: it| talking| dulu)?|wait|hold on|hush|quiet|be quiet|shut up|enough|never ?mind|"
                  r"berhenti|diam|cukup|tunggu|sebentar|bentar|"
                  r"停|停下|停一下|别说了|別說了|等等|等一下|安静|安靜|闭嘴|閉嘴)"
                  r"(?:\W+(?:please|loji|dulu|ya|deh|now|stop|wait))*\W*$", re.I)


def is_stop(text: str) -> bool:
    """Only "stop", "tunggu", "别说了" and the like: hush, don't answer."""
    return bool(STOP.match(text))


# "Loji" the way Whisper writes it: Loji, Lodgy, Logi, Low G, Lord G, Loh ji, Lodzzi, 洛基
NAME = re.compile(r"^\W*(?:(?:hey|hei|hi|hai|hello|halo|ok(?:ay|e)?|eh|yo|你好|嗨|嘿|哈喽)[\s,.!，。！]*)?"
                  r"(?:l(?:o|u)(?:h|w|r?d)?[\s-]?(?:d?[jg]|dz+)(?:i|y|ie|ee|ey)(?![a-z])|lo[hc]?[ck]h?[iy](?![a-z])|"
                  r"lo(?:w|h|rd)[\s-][jg](?![a-z])|lodz+[a-z]{0,2}(?![a-z])|luigi(?![a-z])|lohg(?![a-z])|洛基|洛吉|罗吉|羅吉|罗技|萝吉|露吉)[\s,.!?，。！？:-]*", re.I)


def after_name(text: str) -> str | None:
    """What was said after "Loji", or None when it doesn't start with her name."""
    m = NAME.match(text)
    return text[m.end():].strip() if m else None


def seconds(blocks: int) -> float:
    return blocks * BLOCK / RATE


# -- what is remembered between starts ----------------------------------------
def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


class VoiceID:
    """Compares voices. Keeps yours as a list of numbers, not as a recording."""

    def __init__(self, path: Path, embed, threshold: float):
        import numpy as np
        self.path, self.embed, self.threshold = path, embed, threshold
        saved = read_json(path).get("voice")
        self.mine = np.asarray(saved, dtype=np.float32) if saved else None

    def is_me(self, samples) -> bool:
        if self.mine is None or len(samples) < SHORT * RATE:
            return True
        v = self.embed(samples)
        return len(v) != len(self.mine) or float(v @ self.mine) >= self.threshold

    def learn(self, clips: list) -> bool:
        """False when the clips don't sound like one person."""
        import numpy as np
        vs = [self.embed(c) for c in clips]
        if min(float(a @ b) for i, a in enumerate(vs) for b in vs[:i]) < self.threshold:
            return False
        mean = np.mean(vs, axis=0)
        self.mine = mean / np.linalg.norm(mean)
        write_json(self.path, {"voice": [round(float(x), 5) for x in self.mine]})
        return True

    def forget(self) -> None:
        self.mine = None
        self.path.unlink(missing_ok=True)


class Hearing:
    """The decisions, without microphone or models.

    vad.step(block) -> is someone speaking, vad.reset()
    wake.step(block) -> None, or how many samples ago "Loji" ended
    speaker: active, level, text, pause(), resume(), stop()
    emit(kind, value): "woken" | "ready" | "heard" (samples) | "nothing" | "stranger" | "maybe stop" (samples)
                      | "overheard" (samples): someone spoke and might have said her name; the words will tell
    """
    SETTLE = 8              # blocks until her voice has left the speakers after a pause
    CHECK = 16              # blocks in which you must still be talking to count as an interruption
    START = 45              # her name counts only this early in what you say, so "logic" mid-sentence doesn't
    LEARN = 40              # blocks of her voice before she can be interrupted, in the first reply only

    def __init__(self, vad, wake, speaker, voice_id: VoiceID, emit, ready=lambda: True):
        self.vad, self.wake, self.speaker, self.id, self.emit, self.ready = vad, wake, speaker, voice_id, emit, ready
        self.recent: deque = deque(maxlen=int(2.5 * RATE / BLOCK))      # (block, speech)
        self.echo: deque = deque(maxlen=90)         # how loud her voice comes back, after cleaning
        self.levels: deque = deque(maxlen=10)
        self.factor = 2.0                           # how much louder than that you must be
        self.utter: list = []                       # (block, speech) of what is being said right now
        self.mode = "idle"                          # idle | check | answer (waiting for a yes or no) | capture
        self.command: str | None = None             # from the window's thread: "listen" | "wake" | "finish" | "cancel" | "resume"

    # -- from the window ----------------------------------------------------------
    def tell(self, command: str | None) -> None:
        self.command = command

    # -- one block ------------------------------------------------------------------
    def step(self, block) -> None:
        command, self.command = self.command, None
        if command == "cancel":
            self._idle()
        elif command == "listen":
            self.speaker.stop()
            self._capture([], trusted=True)
        elif command == "wake" and self.mode == "idle":
            self._woken(0)
        speech = self.vad.step(block)
        self.recent.append((block, speech))
        woke = self.wake.step(block)
        if self.mode == "capture":
            self._collect(block, speech, command == "finish")
        elif self.mode == "check":
            self._check(speech)
        elif self.mode == "answer":
            if command == "resume" or not self.speaker.active:
                self._idle()
        elif self.speaker.active:
            if woke is not None and self.ready() and not self._said_by_her():
                self._woken(woke)
            else:
                self._over_her(block, speech)
        elif not self.ready():
            self.utter = []
        else:
            self._overhear(block, speech, woke)

    def _said_by_her(self) -> bool:
        return re.search(r"lo\W?d?[jg]", self.speaker.text, re.I) is not None

    def _idle(self) -> None:
        self.speaker.resume()
        self.mode = "idle"

    # -- the wake word ----------------------------------------------------------------
    def _overhear(self, block, speech: bool, woke: int | None) -> None:
        """The wake word model is quick but misses some: whatever it misses is checked once you pause."""
        import numpy as np
        if not self.utter:
            if speech:
                self.utter = list(self.recent)[-12:]
            elif woke is not None:
                self._woken(woke)
            return
        self.utter.append((block, speech))
        if woke is not None and len(self.utter) - woke // BLOCK <= self.START:
            return self._woken(woke)
        spoken = sum(s for _, s in self.utter)
        pause = PAUSE if seconds(spoken) > 1.5 else 0.5
        if any(s for _, s in self.utter[-int(pause * RATE / BLOCK):]):
            return
        said, self.utter = self.utter, []
        if 0.2 < seconds(spoken) and seconds(len(said)) < 15:
            mine = np.concatenate([b for b, s in said if s])
            if self.id.is_me(mine):
                self.emit("overheard", np.concatenate([b for b, _ in said]))

    def _woken(self, ago: int) -> None:
        self.speaker.stop()
        after = -(-ago // BLOCK)
        # The whole sentence, name included: Whisper understands it better than one that starts halfway.
        self._capture([b for b, _ in self.utter] or ([b for b, _ in list(self.recent)[-after:]] if after else []))
        self.chime = int(0.6 * RATE / BLOCK)        # she only chimes when you wait for her
        self.emit("woken", None)

    def _capture(self, before: list, trusted: bool = False, said: int = 0, paused: bool = False) -> None:
        """Start collecting. `said`: blocks of `before` that are speech."""
        self.mode, self.trusted, self.paused, self.utter = "capture", trusted, paused, []
        self.kept, self.speech = list(before), [False] * (len(before) - said) + [True] * said
        self.first, self.last, self.n, self.chime = (0 if said else None), 0, 0, 0
        self.vad.reset()

    def _collect(self, block, speech: bool, finish: bool) -> None:
        import numpy as np
        self.kept.append(block)
        self.speech.append(speech)
        self.n += 1
        if speech:
            self.first, self.last = self.n if self.first is None else self.first, self.n
        if self.chime and self.first is None:
            self.chime -= 1
            if not self.chime:
                self.emit("ready", None)
        if self.paused and sum(self.speech) >= 1.2 * RATE / BLOCK:      # enough to know who it is
            if not self._is_me():
                return self._idle()                 # the TV: she carries on
            self._interrupted()
        if self.first is None:
            if finish or seconds(self.n) > NOTHING_HEARD:
                self.mode = "idle"
                self.emit("nothing", None)
            return
        if not (finish or seconds(self.n - self.last) > PAUSE or seconds(self.n) > LONGEST):
            return
        if not self._is_me():
            self.speaker.resume()
            self.mode = "idle"
            if not self.paused:
                self.emit("stranger", None)
            return
        if self.paused:
            self._interrupted()
        self.mode = "idle"
        margin = RATE // BLOCK // 4
        start = 0 if self.first <= margin + 8 else len(self.kept) - self.n + self.first - margin - 8
        self.emit("heard", np.concatenate(self.kept[start:len(self.kept) - self.n + self.last + margin]))

    def _is_me(self) -> bool:
        import numpy as np
        mine = [b for b, s in zip(self.kept, self.speech) if s]
        return self.trusted or not mine or self.id.is_me(np.concatenate(mine))

    # -- talking over her ----------------------------------------------------------------
    def _over_her(self, block, speech: bool) -> None:
        """Someone is clearly louder than what is left of her voice: pause and listen whether they go on."""
        import numpy as np
        loud = float(np.sqrt(np.mean(np.square(block))))
        if self.speaker.level > 0:
            self.echo.append(loud)
        self.levels.append(loud)
        if len(self.echo) < self.LEARN or len(self.levels) < 10 or not self.ready():
            return
        usual = float(np.percentile(list(self.echo)[:-12], 90))
        talking = sum(s for _, s in list(self.recent)[-10:]) >= 7
        if talking and float(np.median(self.levels)) > max(0.006, self.factor * usual):
            self.speaker.pause()
            self.mode, self.n, self.spoken = "check", 0, 0
            self.levels.clear()

    def _check(self, speech: bool) -> None:
        self.n += 1
        if self.n == self.SETTLE:
            self.vad.reset()                        # it still remembers the sound from before
        elif self.n > self.SETTLE:
            self.spoken += speech
        if self.spoken >= 3:
            self.factor = max(2.0, self.factor * 0.9)
            before = [b for b, _ in list(self.recent)[-(self.n + 14):]]
            paused = self.id.mine is not None
            self._capture(before, said=self.spoken, paused=paused)
            if not paused:
                self._interrupted()
        elif self.n >= self.SETTLE + self.CHECK:    # silence: a short "stop", or it was her own voice after all
            import numpy as np
            self.factor = min(5.0, self.factor * 1.3)
            self.mode = "answer"
            self.emit("maybe stop", np.concatenate([b for b, _ in list(self.recent)[-(self.n + 20):]]))

    def _interrupted(self) -> None:
        self.paused = False
        self.speaker.stop()
        self.emit("woken", None)


# -- the models ------------------------------------------------------------------
def _sherpa():
    try:
        import sherpa_onnx
        return sherpa_onnx
    except (ImportError, OSError) as e:
        raise SoundError(f"listening needs: pip install -r requirements.txt ({e})") from e


class Vad:
    def __init__(self, folder: Path):
        so = _sherpa()
        self._vad = so.VoiceActivityDetector(so.VadModelConfig(so.SileroVadModelConfig(
            model=str(folder / "silero_vad.onnx"), threshold=0.5, min_silence_duration=0.3,
            min_speech_duration=0.15, window_size=BLOCK)), buffer_size_in_seconds=30)

    def step(self, block) -> bool:
        self._vad.accept_waveform(block)
        while not self._vad.empty():
            self._vad.pop()
        return self._vad.is_speech_detected()

    def reset(self) -> None:
        self._vad.reset()


class WakeWord:
    """Listens for "Loji" only: it has no idea what else is said."""

    def __init__(self, folder: Path, threshold: float, words: tuple[str, ...] = WAKE_WORDS, boost: float = 1.5):
        so = _sherpa()
        known = {ln.split()[0] for ln in (folder / "tokens.txt").read_text(encoding="utf-8").splitlines() if ln.strip()}
        words = tuple(w for w in words if known.issuperset(w.split()))      # an unknown sound would end the process
        if not words:
            raise SoundError("the wake word files are damaged; delete data/voice and install again")
        keywords = folder / "loji.txt"
        keywords.write_text("".join(f"{w} :{boost} #{threshold} @{i}\n" for i, w in enumerate(words)), encoding="utf-8")
        self.words = words
        part = "epoch-13-avg-2-chunk-8-left-64"
        self._kws = so.KeywordSpotter(
            tokens=str(folder / "tokens.txt"), encoder=str(folder / f"encoder-{part}.int8.onnx"),
            decoder=str(folder / f"decoder-{part}.onnx"), joiner=str(folder / f"joiner-{part}.int8.onnx"),
            keywords_file=str(keywords), num_threads=1)
        self._start()

    def _start(self) -> None:
        self._stream, self._samples = self._kws.create_stream(), 0

    def step(self, block) -> int | None:
        self._stream.accept_waveform(RATE, block)
        self._samples += len(block)
        while self._kws.is_ready(self._stream):
            self._kws.decode_stream(self._stream)
            result = self._kws.keyword_spotter.get_result(self._stream)     # reading it clears it: once, for both
            if result.keyword:
                self.found, times = result.keyword.strip(), list(result.timestamps)
                ended = int((times[-1] + 0.12) * RATE) if times else self._samples
                ago = min(max(self._samples - ended, 0), 2 * RATE)
                self._start()
                return ago
        if self._samples > 600 * RATE:              # keep the clock small
            self._start()
        return None


def speaker_embedder(model: Path):
    so = _sherpa()
    import numpy as np
    extractor = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2))

    def embed(samples):
        s = extractor.create_stream()
        s.accept_waveform(RATE, samples)
        s.input_finished()
        v = np.asarray(extractor.compute(s), dtype=np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-9)
    return embed


def chime() -> None:
    """Two soft notes: she heard her name and is listening."""
    try:
        np, sd = _audio()
        t = np.arange(int(44100 * 0.09)) / 44100
        notes = [np.sin(2 * np.pi * f * t) * np.hanning(len(t)) for f in (880, 1318.5)]
        sd.play((np.concatenate(notes) * 0.12).astype(np.float32), 44100)
    except Exception:
        pass                    # only a courtesy


# -- the microphone ----------------------------------------------------------------
class HandsFree:
    """Runs Hearing on the microphone until stop(). emit() is called from its thread; also emits "error" (text)."""

    def __init__(self, voice_dir: Path, data_dir: Path, speaker, emit, ready, wake_threshold: float, voice_match: float):
        self.voice_dir, self.speaker, self.emit, self.ready = Path(voice_dir), speaker, emit, ready
        self.wake_threshold, self.voice_match = wake_threshold, voice_match
        self.id_file = Path(data_dir) / "my_voice.json"
        self.hearing: Hearing | None = None
        self._early: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    @property
    def knows_me(self) -> bool:
        return self.id_file.exists()

    def start(self) -> None:
        if self.active:
            return
        previous, self._stop = self._thread, threading.Event()
        self.hearing, self._early = None, None
        self._thread = threading.Thread(target=self._run, args=(self._stop, previous), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.speaker.played = None
        self.speaker.resume()

    def tell(self, command: str) -> None:
        self._early = command                   # the models may still be loading
        if self.hearing:
            self.hearing.tell(command)

    def learn(self, clips: list) -> bool:
        return self.hearing is not None and self.hearing.id.learn(clips)

    def forget(self) -> None:
        if self.hearing:
            self.hearing.id.forget()
        self.id_file.unlink(missing_ok=True)

    def _load(self, emit) -> Hearing:
        who = model_dir(self.voice_dir, "who")
        return Hearing(Vad(model_dir(self.voice_dir, "vad")), WakeWord(model_dir(self.voice_dir, "wake"), self.wake_threshold),
                       self.speaker, VoiceID(self.id_file, speaker_embedder(who / f"{who.name}.onnx"), self.voice_match),
                       emit, self.ready)

    def _run(self, stop: threading.Event, previous: threading.Thread | None) -> None:
        if previous:
            previous.join(5)

        def emit(kind, value=None) -> None:
            if not stop.is_set():
                self.emit(kind, value)
        try:
            _, sd = _audio()
            self.hearing = self._load(emit)
            self.hearing.tell(self._early)
            played = Played()
            echo = EchoCanceller(played)
            self.speaker.played = played
            blocks: queue.Queue = queue.Queue()

            def heard(indata, _frames, _time, _status) -> None:
                blocks.put((time.monotonic(), indata[:, 0].copy()))

            at = None                               # sample number of the next block, on the clock Played uses
            with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=heard):
                while not stop.is_set():
                    try:
                        now, block = blocks.get(timeout=2)
                    except queue.Empty:
                        raise SoundError("the microphone went silent") from None
                    came = round(now * RATE) - BLOCK
                    if at is None or abs(came - at) > RATE // 4:    # the first one, or some were lost
                        at = came
                    self.hearing.step(echo.clean(block, at))
                    at += BLOCK
        except SoundError as e:
            emit("error", str(e))
        except Exception as e:
            emit("error", f"can't use the microphone: {e}")
        finally:
            if stop is self._stop:
                self.stop()

