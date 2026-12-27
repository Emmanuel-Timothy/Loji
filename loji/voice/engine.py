"""Text to speech and speech to text with sherpa-onnx. Each model loads on first use and then stays."""
from __future__ import annotations

import io
import threading
from pathlib import Path

from .models import VoiceError, installed, model_dir
from .text import by_script, pieces

GAP_SECONDS = 0.18      # pause between sentences
WINDOW = 28.0           # Whisper hears at most 30 seconds at a time
MAX_LISTEN_SECONDS = 600


def _libs():
    try:
        import numpy as np
        import sherpa_onnx
        import soundfile as sf
    except (ImportError, OSError) as e:
        raise VoiceError(f"the voice needs: pip install -r requirements.txt ({e})") from e
    return np, sherpa_onnx, sf


class VoiceEngine:
    def __init__(self, base: Path, speaker: int = 0, speed: float = 1.05, chinese_speed: float = 0.9,
                 threads: int = 4, pitch: float = 1.0, chinese_pitch: float = 1.0):
        self.base, self.speaker = Path(base), speaker
        self.speed, self.chinese_speed, self.threads = speed, chinese_speed, threads
        self.pitch, self.chinese_pitch = (min(max(p, 0.7), 1.8) for p in (pitch, chinese_pitch))
        self._models: dict = {}
        self._locks = {k: threading.Lock() for k in ("main", "chinese", "listen")}

    # -- loading ---------------------------------------------------------------
    def _get(self, key: str):
        """Call with the model's lock held."""
        if key not in self._models:
            if not installed(self.base, key):
                raise VoiceError("the voice isn't installed yet")
            self._models[key] = {"main": self._load_main, "chinese": self._load_chinese,
                                 "listen": self._load_listen}[key](model_dir(self.base, key))
        return self._models[key]

    def _tts(self, rule_fsts: str = "", **model):
        _, so, _ = _libs()
        cfg = so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(num_threads=self.threads, provider="cpu", **model),
                                  rule_fsts=rule_fsts)
        if not cfg.validate():                  # loading a bad config would end the whole process
            raise VoiceError("the voice files are damaged; delete data/voice and install again")
        return so.OfflineTts(cfg)

    def _load_main(self, d: Path):
        _, so, _ = _libs()
        return self._tts(supertonic=so.OfflineTtsSupertonicModelConfig(
            duration_predictor=str(d / "duration_predictor.int8.onnx"),
            text_encoder=str(d / "text_encoder.int8.onnx"),
            vector_estimator=str(d / "vector_estimator.int8.onnx"),
            vocoder=str(d / "vocoder.int8.onnx"), tts_json=str(d / "tts.json"),
            unicode_indexer=str(d / "unicode_indexer.bin"), voice_style=str(d / "voice.bin")))

    def _load_chinese(self, d: Path):
        _, so, _ = _libs()
        if not installed(self.base, "vocoder"):
            raise VoiceError("the voice isn't installed yet")
        rules = [d / f"{name}{end}.fst" for name in ("phone", "date", "number") for end in ("", "-zh")]
        return self._tts(",".join(str(f) for f in rules if f.exists()),
                         matcha=so.OfflineTtsMatchaModelConfig(
                             acoustic_model=str(d / "model-steps-3.onnx"),
                             vocoder=str(model_dir(self.base, "vocoder") / "vocos-16khz-univ.onnx"),
                             lexicon=str(d / "lexicon.txt"), tokens=str(d / "tokens.txt")))

    def _load_listen(self, d: Path):
        _, so, _ = _libs()
        return so.OfflineRecognizer.from_whisper(
            encoder=str(d / "small-encoder.int8.onnx"), decoder=str(d / "small-decoder.int8.onnx"),
            tokens=str(d / "small-tokens.txt"), language="", num_threads=self.threads)

    # -- speaking --------------------------------------------------------------
    def say(self, text: str, lang: str, speaker: int | None = None, pitch: float | None = None):
        """One sentence -> (float32 samples, sample rate).

        Higher pitch = spoken slower by the same factor, then played faster: the length stays the same
        and the voice sounds smaller and younger, not just higher."""
        np, so, _ = _libs()
        parts = by_script(text) if lang == "zh" else []
        if len(parts) > 1:                      # the Chinese voice skips English words: the main voice says those
            clips = [self.say(t, part_lang, speaker, pitch) for t, part_lang in parts]
            rate = max(r for _, r in clips)
            clips = [resample(trim(x), r, rate) for x, r in clips]
            level = max(loudness(x) for x in clips)
            return np.clip(np.concatenate([x * (level / loudness(x)) for x in clips]), -1, 1), rate
        if parts:
            lang = parts[0][1]
        key = "chinese" if lang == "zh" else "main"
        cfg = so.GenerationConfig()
        cfg.speed = self.speed
        if key == "chinese":
            cfg.speed = self.chinese_speed      # one voice only; it slurs when rushed
        else:
            cfg.sid = self.speaker if speaker is None else speaker
            cfg.num_steps = 8
            cfg.extra["lang"] = lang
        pitch = pitch or (self.chinese_pitch if key == "chinese" else self.pitch)
        cfg.speed /= pitch
        with self._locks[key]:
            tts = self._get(key)
            if not 0 <= cfg.sid < tts.num_speakers:
                raise VoiceError(f"voice {cfg.sid} doesn't exist, use 0 to {tts.num_speakers - 1}")
            audio = tts.generate(text, cfg)
        samples = np.asarray(audio.samples, dtype=np.float32)
        if not len(samples):
            raise VoiceError("couldn't say that")
        samples = resample(samples, round(audio.sample_rate * pitch), audio.sample_rate)
        return np.clip(samples, -1, 1), audio.sample_rate

    def speak(self, text: str, part: int | None = None, fmt: str = "wav") -> tuple[bytes, int]:
        """(audio file, number of parts). part=None joins the whole reply into one file."""
        np, _, sf = _libs()
        todo = pieces(text)
        if part is None:
            chosen = todo
        else:
            chosen = todo[part:part + 1]
        if not chosen:
            return b"", len(todo)
        clips = [self.say(t, lang) for t, lang in chosen]
        rate = 48000 if fmt == "ogg" else clips[0][1]       # Opus knows only a few rates
        joined = []
        for samples, r in clips:
            joined += [resample(samples, r, rate), np.zeros(int(GAP_SECONDS * rate), dtype=np.float32)]
        data = np.concatenate(joined)
        buf = io.BytesIO()
        if fmt == "ogg":
            with sf.SoundFile(buf, "w", samplerate=rate, channels=1, format="OGG", subtype="OPUS") as f:
                for i in range(0, len(data), rate):         # libsndfile dislikes one huge write
                    f.write(data[i:i + rate])
        else:
            sf.write(buf, data, rate, format="WAV", subtype="PCM_16")
        return buf.getvalue(), len(todo)

    # -- listening -------------------------------------------------------------
    def warm_up(self) -> None:
        with self._locks["listen"]:
            self._get("listen")

    def listen(self, data: bytes) -> dict:
        """A WAV or OGG/Opus recording -> {"text", "language"}."""
        np, _, sf = _libs()
        try:
            with sf.SoundFile(io.BytesIO(data)) as f:
                if f.frames > MAX_LISTEN_SECONDS * f.samplerate:
                    raise VoiceError("that recording is longer than 10 minutes")
                rate = f.samplerate
                audio = f.read(dtype="float32", always_2d=True).mean(axis=1)
        except sf.LibsndfileError as e:
            raise VoiceError(f"can't read that recording ({e})") from e
        texts, langs = [], []
        with self._locks["listen"]:
            rec = self._get("listen")
            for chunk in windows(audio, rate):
                if len(chunk) < 0.2 * rate or np.abs(chunk).max() < 0.003:
                    continue                    # silence makes Whisper invent words
                s = rec.create_stream()
                s.set_option("language_candidates", "en,id,zh")
                s.accept_waveform(rate, chunk)
                rec.decode_stream(s)
                texts.append(s.result.text.strip())
                langs.append(s.result.lang)
        texts = [t for t in texts if any(c.isalnum() for c in t)]
        return {"text": " ".join(texts), "language": langs[0] if texts else ""}


def trim(x, keep: int = 1500):
    """Without the silence around it, so a word fits into the sentence."""
    import numpy as np
    loud = np.flatnonzero(np.abs(x) > 0.01)
    return x[max(0, loud[0] - keep):loud[-1] + keep] if len(loud) else x


def loudness(x) -> float:
    import numpy as np
    return max(float(np.sqrt(np.mean(np.square(x)))), 0.01)


def resample(x, src: int, dst: int):
    import numpy as np
    if src == dst or not len(x):
        return x
    n = round(len(x) * dst / src)
    pad = src // 50                             # 20 ms of silence, so the end can't leak into the start
    m = len(x) + pad
    k = max(1, round(m * dst / src))
    spectrum = np.fft.rfft(x, m)[:k // 2 + 1]   # dropping the top keeps a downsampled voice free of hiss
    return (np.fft.irfft(spectrum, k) * (k / m)).astype(np.float32)[:n]


def windows(audio, rate: int) -> list:
    """Cut long recordings at the quietest moment before the limit, not in the middle of a word."""
    import numpy as np
    out, step = [], rate // 10
    while len(audio) > WINDOW * rate:
        lo = int(18 * rate)
        tail = audio[lo:int(WINDOW * rate)]
        n = len(tail) // step
        loud = np.square(tail[:n * step]).reshape(n, step).sum(axis=1)
        cut = lo + int(loud.argmin()) * step + step // 2
        out.append(audio[:cut])
        audio = audio[cut:]
    return out + [audio]
