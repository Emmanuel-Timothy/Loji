"""Voice helper:  python -m loji.voice install | samples"""
from __future__ import annotations

import sys
import threading

from loji.config import load_config

from .engine import VoiceEngine
from .models import Installer, VoiceError

SAMPLE = ("Hi Timothy, it's me, Loji. So, is this the voice you want to hear every day?",
          "Hai Timothy, ini aku, Loji. Gimana, suka suaraku yang ini?")


def main() -> None:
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
            for sid in range(5):                # 0-4 are the female voices, 5-9 the male ones
                for text, lang in zip(SAMPLE, ("en", "id")):
                    samples, rate = eng.say(text, lang, sid)
                    sf.write(out / f"voice-{sid}-{lang}.wav", samples, rate)
        except VoiceError as e:
            sys.exit(str(e))
        print(f"Listen to the files in {out}, then set voice.speaker in config.yaml.")
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
