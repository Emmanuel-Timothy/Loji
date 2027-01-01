"""Sound for the avatar: plays what the core says, records what you say.

The speech models live in the core. This side only needs the sound card, and a
tiny speech detector to notice when you stop talking.
"""
from __future__ import annotations

import io
import queue
import threading
import time
import wave
from pathlib import Path

from loji.voice.engine import resample

from .client import CoreError, LojiClient

RATE = 16000
BLOCK = 512             # what the speech detector wants per step
NOTHING_HEARD = 8.0     # seconds of silence before giving up
PAUSE = 1.0             # seconds of silence that end what you were saying
LONGEST = 120.0


class SoundError(Exception):
    pass


def _audio():
    try:
        import numpy as np
        import sounddevice as sd
    except (ImportError, OSError) as e:
        raise SoundError(f"sound needs: pip install -r requirements.txt ({e})") from e
    return np, sd


def decode_wav(data: bytes):
    import numpy as np
    with wave.open(io.BytesIO(data)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()


def encode_wav(samples) -> bytes:
    import numpy as np
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


class Speaker:
    """say() returns at once; `active` stays true until she is done, `level` moves the mouth.

    `played` (echo.Played) gets a copy of every sound, so hands-free can take it out of the microphone."""

    def __init__(self, client: LojiClient, on_error):
        self.client, self.on_error = client, on_error   # on_error(text), called from a worker thread
        self.played = None
        self.text = ""
        self._stop = threading.Event()
        self._hold = threading.Event()
        self._thread: threading.Thread | None = None
        self.level = 0.0

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def say(self, text: str) -> None:
        self.stop()
        self.text = text
        self._stop = threading.Event()
        self._hold.clear()
        previous, stop = self._thread, self._stop
        self._thread = threading.Thread(target=self._run, args=(text, stop, previous), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.level = 0.0

    def pause(self) -> None:
        self._hold.set()

    def resume(self) -> None:
        self._hold.clear()

    def _run(self, text: str, stop: threading.Event, previous: threading.Thread | None) -> None:
        if previous:
            previous.join(5)
        clips: queue.Queue = queue.Queue(maxsize=2)     # stay a little ahead, not the whole reply

        def put(item) -> None:
            while not stop.is_set():
                try:
                    return clips.put(item, timeout=0.1)
                except queue.Full:
                    pass

        def fetch() -> None:
            try:
                part = 0
                while not stop.is_set():
                    data = self.client.voice_speak(text, part)
                    if not data:
                        break
                    put(data)
                    part += 1
                put(None)
            except Exception as e:
                put(e)

        threading.Thread(target=fetch, daemon=True).start()
        out = None
        try:
            _, sd = _audio()
            rate = 0
            while not stop.is_set():
                try:
                    item = clips.get(timeout=0.02 if out else 0.1)
                except queue.Empty:
                    if out:                     # the next sentence isn't ready: keep the sound running
                        self._write(out, None, rate // 25, stop)
                    continue
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                samples, r = decode_wav(item)
                if r != rate:
                    if out:
                        out.__exit__(None, None, None)
                    out, rate = sd.OutputStream(samplerate=r, channels=1, dtype="int16").__enter__(), r
                    self._clock = time.monotonic() + float(getattr(out, "latency", 0) or 0)
                self._play(out, samples, rate, stop)
            if stop.is_set() and out:
                out.abort()
        except Exception as e:      # no sound card, unplugged headphones, core gone: the text is still there
            if not stop.is_set():
                self.on_error(str(e) if isinstance(e, (CoreError, SoundError)) else f"no sound: {e}")
        finally:
            try:
                if out:
                    out.__exit__(None, None, None)
            except Exception:
                pass                # the device is gone
            if stop is self._stop:
                self.level = 0.0

    def _play(self, out, samples, rate: int, stop: threading.Event) -> None:
        import numpy as np
        step = rate // 25
        copy = resample(samples / 32768.0, rate, RATE) if self.played else None
        i = 0
        while i < len(samples) and not stop.is_set():
            if self._hold.is_set():
                self._write(out, None, step, stop)
                continue
            block = samples[i:i + step]
            loud = float(np.sqrt(np.mean(np.square(block / 32768.0))))
            if copy is not None:
                self.played.add(round(self._clock * RATE), copy[i * RATE // rate:(i + len(block)) * RATE // rate])
            self._write(out, block, rate, stop, min(1.0, loud * 7))
            i += step

    def _write(self, out, block, n: int, stop: threading.Event, level: float = 0.0) -> None:
        """One block of sound, or `n` samples of silence."""
        import numpy as np
        if block is None:
            rate, block = n * 25, np.zeros(n, dtype=np.int16)
        else:
            rate = n
        if stop is self._stop:
            self.level = level
        out.write(block.reshape(-1, 1))
        # when the next block will be heard; later than planned only if the sound card ran dry
        self._clock = max(self._clock + len(block) / rate, time.monotonic())


class Ears:
    """Listens once: from start() until you pause, finish() or cancel(). on_done(wav | None | SoundError)."""

    def __init__(self, vad_model: Path):
        self.vad_model = Path(vad_model)
        self._finish = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._cancel.is_set())

    def start(self, on_done) -> None:
        self._finish, self._cancel = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, args=(on_done, self._finish, self._cancel), daemon=True)
        self._thread.start()

    def finish(self) -> None:
        self._finish.set()

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self, on_done, finish: threading.Event, cancel: threading.Event) -> None:
        try:
            np, sd = _audio()
            blocks: queue.Queue = queue.Queue()

            def heard(indata, _frames, _time, _status) -> None:
                blocks.put(indata[:, 0].copy())

            def read():
                while not finish.is_set() and not cancel.is_set():
                    try:
                        yield blocks.get(timeout=2)
                    except queue.Empty:
                        raise SoundError("the microphone went silent") from None

            with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=heard):
                result = capture(read(), self.vad_model)
            out = encode_wav(result) if result is not None else None
        except SoundError as e:
            out = e
        except Exception as e:
            out = SoundError(f"can't use the microphone: {e}")
        if not cancel.is_set():
            on_done(out)


def capture(blocks, vad_model: Path):
    """Collect blocks until the speaker pauses. Returns the speech, or None if nobody spoke."""
    import numpy as np
    try:
        import sherpa_onnx as so
    except (ImportError, OSError) as e:
        raise SoundError(f"listening needs: pip install -r requirements.txt ({e})") from e
    if not Path(vad_model).exists():
        raise SoundError("the voice isn't installed yet")
    cfg = so.VadModelConfig(so.SileroVadModelConfig(model=str(vad_model), threshold=0.5, min_silence_duration=0.3,
                                                    min_speech_duration=0.2, window_size=BLOCK))
    vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
    kept, first, last, n = [], None, 0, 0           # block numbers of the first and latest speech
    for block in blocks:
        kept.append(block)
        vad.accept_waveform(block)
        while not vad.empty():
            vad.pop()
        n += 1
        t = n * BLOCK / RATE
        if vad.is_speech_detected():
            first, last = n if first is None else first, n
        if first is None and t > NOTHING_HEARD:
            return None
        if first is not None and (n - last) * BLOCK / RATE > PAUSE or t > LONGEST:
            break
    if first is None:
        return None
    margin = RATE // BLOCK // 2 + 8                 # the detector reacts late, so keep what came just before
    return np.concatenate(kept[max(0, first - margin):last + margin])
