"""Voice helper:  python -m loji.voice install | samples [pitch ...] | check"""
from __future__ import annotations

import sys
import threading
import time

from loji.config import load_config

from .engine import VoiceEngine
from .models import Installer, VoiceError

SAMPLE = ("Hi Timothy, it's me, Loji. So, is this the voice you want to hear every day?",
          "Hai Timothy, ini aku, Loji. Gimana, suka suaraku yang ini?",
          "嗨，我是Loji。你喜欢我这个声音吗？")

CHECK = ("Good morning! I made a list of three things we should do today, and the first one is coffee.",
         "Selamat pagi! Aku sudah bikin daftar tiga hal yang harus kita kerjakan hari ini.",
         "早上好！我们今天有三件事情要做，第一件是喝咖啡。")


def check(eng: VoiceEngine) -> None:
    """Say something in each language, listen to it again, and time both."""
    for text in CHECK * 2:              # the first round includes loading the models
        t0 = time.perf_counter()
        eng.speak(text, part=0)
        t1 = time.perf_counter()
        audio, _ = eng.speak(text, fmt="ogg")
        t2 = time.perf_counter()
        heard = eng.listen(audio)
        t3 = time.perf_counter()
        print(f"said:  {text}\nheard: {heard['text']}  [{heard['language']}]\n"
              f"first sentence {t1 - t0:.1f} s, all of it {t2 - t1:.1f} s, listening {t3 - t2:.1f} s\n")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")    # Chinese, also when Windows would use another code page
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    cfg = load_config()
    if what == "install":
        inst = Installer(cfg.voice_dir)
        t = threading.Thread(target=inst.run, daemon=True)
        t.start()
        while t.is_alive():
            t.join(1)
            print(f"\r{inst.progress:<60}", end="", flush=True)
        print("\r" + (inst.error or "The voice is installed.").ljust(60))
        sys.exit(bool(inst.error))
    if what == "samples":
        import soundfile as sf
        eng = VoiceEngine(cfg.voice_dir, speed=cfg.voice_speed, threads=cfg.voice_threads)
        out = cfg.voice_dir / "samples"
        out.mkdir(parents=True, exist_ok=True)
        try:
            for pitch in map(float, sys.argv[2:] or ["1"]):
                for sid in range(5):            # 0-4 are the female voices, 5-9 the male ones
                    for text, lang in zip(SAMPLE, ("en", "id")):
                        samples, rate = eng.say(text, lang, sid, pitch)
                        sf.write(out / f"voice-{sid}-pitch-{pitch:g}-{lang}.wav", samples, rate)
                samples, rate = eng.say(SAMPLE[2], "zh", pitch=pitch)
                sf.write(out / f"chinese-pitch-{pitch:g}.wav", samples, rate)
        except VoiceError as e:
            sys.exit(str(e))
        print(f"Listen to the files in {out}, then set speaker and pitch under voice in config.yaml.")
        return
    if what == "check":
        try:
            check(VoiceEngine(cfg.voice_dir, cfg.voice_speaker, cfg.voice_speed, cfg.voice_chinese_speed,
                              cfg.voice_threads, cfg.voice_pitch, cfg.voice_chinese_pitch))
        except VoiceError as e:
            sys.exit(str(e))
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
