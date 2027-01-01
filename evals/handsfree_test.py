"""How well hands-free works with the real models, tested with generated voices.

    python evals/handsfree_test.py [wake] [id] [over] [--voices 0 2 5 7] [--threshold 0.1 0.25 0.4]

wake: does she hear "Loji", and only that?   id: can she tell voices apart?
over: does she stop when you talk over her through laptop speakers, and only then?
Real people in a real room are harder, so treat this as a best case.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clients.avatar.echo import EchoCanceller, Played  # noqa: E402
from clients.avatar.handsfree import (READ_ALOUD, WAKE_WORDS, Hearing, Vad, VoiceID, WakeWord, after_name,  # noqa: E402
                                      speaker_embedder)
from clients.avatar.voice import BLOCK, RATE, encode_wav  # noqa: E402
from loji.config import load_config  # noqa: E402
from loji.voice.engine import VoiceEngine, resample  # noqa: E402
from loji.voice.models import installed, model_dir  # noqa: E402

CALLS = [("Loji, what's the weather like tomorrow?", "en"), ("Hey Loji, open my notes please.", "en"), ("Loji!", "en"),
         ("Loji, besok cuacanya gimana?", "id"), ("Hai Loji, tolong bukakan catatanku.", "id"), ("Loji!", "id")]
OTHER = [("I watched a movie with my brother yesterday, and the logic of the story was rather low, geez.", "en"),
         ("The lodging was cheap, so we stayed in the lodge near the lake for a couple of nights.", "en"),
         ("Technology and biology are low energy subjects, but the lottery is all about luck and logistics.", "en"),
         ("Kemarin aku pergi ke toko buku sama teman, lalu kami makan di restoran dekat kantor.", "id"),
         ("Logika ceritanya aneh, teknologi dan biologi itu pelajaran yang lumayan sulit buat aku.", "id"),
         ("Lo jadi pergi nggak? Kalau jadi, lo jilid dulu laporannya, terus kirim ke bos.", "id")]
OVER = [("Wait, wait, that's not what I meant at all.", "en"), ("Stop.", "en"),
        ("Eh tunggu dulu, maksudku bukan yang itu.", "id")]
REPLY = [("Okay, so here is the plan for today. First we make coffee, because nothing good happens before coffee.", "en"),
         ("Then we clean up your desktop, answer two emails, and after that you can finally play something.", "en"),
         ("Habis itu kita jalan-jalan sebentar, biar kamu nggak duduk terus seharian di depan layar.", "id"),
         ("And tonight I want to hear everything about your day, so don't you dare fall asleep early.", "en")]
rng = np.random.default_rng(0)


class Voices:
    def __init__(self, cfg):
        self.eng = VoiceEngine(cfg.voice_dir, cfg.voice_speaker, cfg.voice_speed, threads=cfg.voice_threads)
        self.pitch, self.her, self.cache = cfg.voice_pitch, cfg.voice_speaker, {}

    def __call__(self, text, lang, speaker, pitch=1.0):
        key = (text, lang, speaker, pitch)
        if key not in self.cache:
            x, rate = self.eng.say(text, lang, speaker, pitch)
            x = resample(x, rate, RATE)
            self.cache[key] = x * (0.05 / np.sqrt(np.mean(np.square(x))))
        return self.cache[key]


def room(x, noise=0.006):
    """A bit of echo and background noise, about 18 dB below the voice."""
    ir = np.zeros(3200)
    ir[0] = 1
    ir[80:] = rng.normal(size=3120) * np.exp(-np.arange(3120) / 800) * 0.06
    x = np.concatenate([np.zeros(RATE), np.convolve(x, ir)[:len(x)], np.zeros(RATE)])
    return (x + rng.normal(size=len(x)) * noise).astype(np.float32)


def blocks(x):
    return (x[i:i + BLOCK].astype(np.float32) for i in range(0, len(x) - BLOCK + 1, BLOCK))


def wake(say, voices, cfg, thresholds):
    """Through the same decisions as in the chat window: the quick model first, Whisper for what it missed."""
    sounds = [(t, lang, room(np.concatenate([say(t, lang, v), np.zeros(RATE)])), group is CALLS)
              for v in voices for group in (CALLS, OTHER) for t, lang in group]
    vad, words, heard = Vad(model_dir(cfg.voice_dir, "vad")), {}, []
    for th in thresholds:
        w = WakeWord(model_dir(cfg.voice_dir, "wake"), th)
        count = dict.fromkeys(("quick", "second", "missed", "quick by mistake", "second by mistake"), 0)
        for n, (text, lang, x, call) in enumerate(sounds):
            log = []
            h = Hearing(vad, w, SimpleNamespace(active=False, text="", level=0, stop=lambda: None, resume=lambda: None),
                        SimpleNamespace(mine=None, is_me=lambda x: True), lambda k, s: log.append((k, s)))
            w._start()
            vad.reset()
            for b in blocks(x):
                h.step(b)
            kinds = [k for k, _ in log]
            how = "missed"
            if "woken" in kinds:
                how = "quick"
                if call and th == thresholds[0] and "heard" in kinds:
                    got = say.eng.listen(encode_wav(dict(log)["heard"]))["text"]
                    heard.append((f"{text} [{lang}]", after_name(got) or got))
            elif "overheard" in kinds:
                if n not in words:
                    t0 = time.perf_counter()
                    words[n] = (say.eng.listen(encode_wav(dict(log)["overheard"]))["text"], time.perf_counter() - t0)
                if after_name(words[n][0]) is not None:
                    how = "second"
            if call:
                count[how] += 1
                if how == "missed":
                    print(f"   missed: {text} [{lang}] -> {words.get(n, (kinds,))[0]}")
            elif how != "missed":
                count[how + " by mistake"] += 1
                print(f"   {how} by mistake: {text}  {w.words[int(w.found)] if how == 'quick' else words[n][0]}")
        print(f"threshold {th}:", count)
    print(f"second check takes {np.median([s for _, s in words.values()]):.1f} s")
    print("what she understood:", *(f"{a}  ->  {b}" for a, b in heard), sep="\n   ")


def who(say, voices, model, threshold):
    embed = speaker_embedder(model)
    same, other = {}, {}
    for v in voices:
        mine = np.mean([embed(room(say(t, lang, v))) for t, lang in zip(READ_ALOUD, ("en", "id", "en"))], axis=0)
        mine /= np.linalg.norm(mine)
        for u in voices:
            for t, lang in OTHER + CALLS[:2] + CALLS[3:5] + OVER[:1]:
                x = room(say(t, lang, u))[RATE:-RATE]
                size = "short" if len(x) < 2.5 * RATE else "long"
                (same if u == v else other).setdefault(size, []).append(float(embed(x) @ mine))
    for size in ("long", "short"):
        s, o = np.array(same.get(size, [0])), np.array(other.get(size, [0]))
        print(f"{size}: you {s.min():.2f} to {s.max():.2f} (10% below {np.percentile(s, 10):.2f}), "
              f"others {o.min():.2f} to {o.max():.2f} (10% above {np.percentile(o, 90):.2f})")
        for th in sorted({0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, threshold}):
            print(f"   {th:.2f}: ignores you {np.mean(s < th):.0%}, lets others through {np.mean(o >= th):.0%}")


def over(say, voices, cfg):
    """Her reply comes back through the microphone; after 9 s someone talks over her as loudly as she is."""
    vad = Vad(model_dir(cfg.voice_dir, "vad"))
    her = np.concatenate([np.concatenate([say(t, lang, say.her, say.pitch), np.zeros(RATE // 5)]) for t, lang in REPLY])
    ir = np.zeros(2400)
    ir[0] = 1
    ir[20:] = rng.normal(size=2380) * np.exp(-np.arange(2380) / 500) * 0.05
    delay = 3000
    for level in (None, 1.0, 0.6):
        for text, lang in (OVER if level else [("", "")]):
            result = []
            for v in voices[:4] if level else [0]:
                you = say(text, lang, v) * level if level else np.zeros(1)
                played, log = Played(), []
                echo = EchoCanceller(played)
                sp = SimpleNamespace(active=True, text="", level=0.0, on=True)

                def stop():
                    sp.active = sp.on = False
                sp.stop, sp.pause, sp.resume = stop, lambda: setattr(sp, "on", False), lambda: setattr(sp, "on", sp.active)
                now = [0.0]
                h = Hearing(vad, SimpleNamespace(step=lambda b: None), sp, SimpleNamespace(mine=None, is_me=lambda x: True),
                            lambda k, x: (log.append((round(now[0], 1), k)), h.tell("resume") if k == "maybe stop" else None))
                vad.reset()
                air = np.zeros(len(her) + 20 * RATE)        # what comes out of the speakers
                pos, start = 0, int(9 * RATE)
                for i in range(0, min(len(her) + 2 * RATE, start + 6 * RATE if level else 10 ** 9), BLOCK):
                    now[0] = i / RATE
                    b = np.zeros(BLOCK)
                    if sp.on and pos < len(her):
                        b = her[pos:pos + BLOCK]
                        b = np.pad(b, (0, BLOCK - len(b)))
                        pos += BLOCK
                    elif pos >= len(her):
                        sp.active = False
                    sp.level = float(np.abs(b).max())
                    air[i + delay:i + delay + BLOCK] = np.tanh(b * 2) / 2
                    played.add(10 * RATE + i, b.astype(np.float32))
                    past = air[max(0, i - len(ir)):i + BLOCK]
                    mic = np.convolve(past, ir)[:len(past)][-BLOCK:] + rng.normal(size=BLOCK) * 0.0015
                    a, z = max(i, start), min(i + BLOCK, start + len(you))
                    if level and z > a:
                        mic[a - i:z - i] += you[a - start:z - start]
                    h.step(echo.clean(mic.astype(np.float32), 10 * RATE + i))
                result.append(log)
            print(f"{f'{text!r} at {level:.0%} of her loudness' if level else 'nobody talks'}:", *result, sep="\n   ")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("what", nargs="*", default=[])
    ap.add_argument("--voices", type=int, nargs="+", default=[0, 2, 4, 5, 7, 9])
    ap.add_argument("--threshold", type=float, nargs="+", default=[0.1])
    a = ap.parse_args()
    cfg = load_config()
    say = Voices(cfg)
    what = a.what or ["wake", "id", "over"]
    if "wake" in what and installed(cfg.voice_dir, "wake"):
        print(f"== wake word ({len(WAKE_WORDS)} pronunciations)")
        wake(say, a.voices, cfg, a.threshold)
    if "id" in what and installed(cfg.voice_dir, "who"):
        print("== voice ID")
        d = model_dir(cfg.voice_dir, "who")
        who(say, a.voices, d / f"{d.name}.onnx", 0.5)
    if "over" in what:
        print("== talking over her (she should stop soon after 9.0 s)")
        over(say, a.voices, cfg)


if __name__ == "__main__":
    main()
