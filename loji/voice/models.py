"""The speech models: what they are, where they live, and the one-time download."""
from __future__ import annotations

import logging
import os
import shutil
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import httpx

log = logging.getLogger("uvicorn.error")
TRIES = 6       # stalls in a row, without a single new byte, before giving up
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class Model:
    title: str
    url: str
    files: tuple[str, ...]              # must exist for the model to work
    keep: tuple[str, ...] | None = None  # extract only these (None = everything)

    @property
    def folder(self) -> str:
        return self.url.rsplit("/", 1)[1].removesuffix(".tar.bz2").removesuffix(".onnx")


MODELS = {
    # English and Indonesian (Supertonic 3 has no Chinese)
    "main": Model("English and Indonesian voice",
                  f"{RELEASES}/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2",
                  ("duration_predictor.int8.onnx", "text_encoder.int8.onnx", "vector_estimator.int8.onnx",
                   "vocoder.int8.onnx", "tts.json", "unicode_indexer.bin", "voice.bin")),
    # Matcha: as good as instant on a CPU. Kokoro sounds a little clearer, but takes longer to make than to play.
    "chinese": Model("Chinese voice", f"{RELEASES}/tts-models/matcha-icefall-zh-en.tar.bz2",
                     ("model-steps-3.onnx", "tokens.txt", "lexicon.txt")),
    "vocoder": Model("Chinese voice, part 2", f"{RELEASES}/vocoder-models/vocos-16khz-univ.onnx",
                     ("vocos-16khz-univ.onnx",)),
    "listen": Model("Listening", f"{RELEASES}/asr-models/sherpa-onnx-whisper-small.tar.bz2",
                    ("small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt"),
                    keep=("small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt")),
    "vad": Model("Speech detector", f"{RELEASES}/asr-models/silero_vad.onnx", ("silero_vad.onnx",)),
}

# Only for hands-free listening; the voice works without them. Both run in the chat window.
HANDSFREE = {
    "wake": Model("Wake word", f"{RELEASES}/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2",
                  ("encoder-epoch-13-avg-2-chunk-8-left-64.int8.onnx", "decoder-epoch-13-avg-2-chunk-8-left-64.onnx",
                   "joiner-epoch-13-avg-2-chunk-8-left-64.int8.onnx", "tokens.txt"),
                  keep=("encoder-epoch-13-avg-2-chunk-8-left-64.int8.onnx",
                        "decoder-epoch-13-avg-2-chunk-8-left-64.onnx",
                        "joiner-epoch-13-avg-2-chunk-8-left-64.int8.onnx", "tokens.txt")),
    "who": Model("Voice ID", f"{RELEASES}/speaker-recongition-models/"   # spelled like that there
                 "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
                 ("3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",)),
}


class VoiceError(Exception):
    pass


def _model(key: str) -> Model:
    return MODELS[key] if key in MODELS else HANDSFREE[key]


def model_dir(base: Path, key: str) -> Path:
    return Path(base) / _model(key).folder


def installed(base: Path, key: str) -> bool:
    d = model_dir(base, key)
    return all((d / f).exists() for f in _model(key).files)


def all_installed(base: Path) -> bool:
    return all(installed(base, k) for k in MODELS)


def handsfree_installed(base: Path) -> bool:
    return all(installed(base, k) for k in HANDSFREE)


def missing(base: Path) -> dict[str, Model]:
    return {k: m for k, m in {**MODELS, **HANDSFREE}.items() if not installed(base, k)}


def _extract(archive: Path, model: Model, dest: Path) -> None:
    """Unpack next to the final folder, then rename, so a half-unpacked model never looks finished."""
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        _unpack(archive, model, tmp)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)


def _unpack(archive: Path, model: Model, tmp: Path) -> None:
    if archive.name.endswith(".tar.bz2.part"):
        with tarfile.open(archive, "r:bz2") as tar:
            for m in tar:
                parts = PurePosixPath(m.name).parts[1:]   # drop the archive's own top folder
                if not parts or (model.keep and parts[-1] not in model.keep):
                    continue
                m = m.replace(name="/".join(parts), deep=False)
                tar.extract(m, tmp, filter="data")
    else:
        shutil.copyfile(archive, tmp / model.files[0])
    missing = [f for f in model.files if not (tmp / f).exists()]
    if missing:
        raise VoiceError(f"{model.title}: the download has no {missing[0]}")


class Installer:
    """Downloads whatever is missing, on one background thread. Stopped halfway, it continues where it was."""

    def __init__(self, base: Path, client: httpx.Client | None = None):
        self.base = Path(base)
        self._http = client
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._mb: dict[tuple, int] = {}
        self.progress = ""
        self.error = ""
        self.pause = 3.0        # seconds before trying again

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(follow_redirects=True, timeout=30)
        return self._http

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self, size: bool = False) -> dict:
        ready = all_installed(self.base)
        hands = handsfree_installed(self.base)
        out = {"installed": ready, "handsfree": hands, "installing": self.running, "progress": self.progress if self.running else "",
               "error": self.error}
        if size and not (ready and hands):
            out["download_mb"] = self.download_mb()
        return out

    def download_mb(self) -> int | None:
        """Size of what's missing, asked from the server. None if it can't be reached."""
        todo = tuple(missing(self.base))
        if todo not in self._mb:
            try:
                total = 0
                for m in missing(self.base).values():
                    r = self._client().head(m.url, timeout=8)
                    r.raise_for_status()
                    total += int(r.headers["content-length"])
                self._mb[todo] = round(total / 1e6)
            except (httpx.HTTPError, KeyError, ValueError):
                return None
        return self._mb[todo]

    def start(self) -> None:
        with self._lock:
            if self.running or not missing(self.base):
                return
            self.error, self.progress = "", "starting"
            self._thread = threading.Thread(target=self.run, daemon=True)
            self._thread.start()

    def run(self) -> None:
        try:
            for m in missing(self.base).values():
                self._one(m)
            self.progress = ""
        except (httpx.HTTPError, OSError, EOFError, tarfile.TarError, VoiceError, ValueError) as e:
            self.error = f"The voice download stopped: {e or type(e).__name__}"
            log.warning(self.error)

    def _one(self, m: Model) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        part = self.base / (m.url.rsplit("/", 1)[1] + ".part")
        stalls, size = 0, -1
        while True:
            try:
                self._fetch(m, part)
                break
            except (httpx.TransportError, VoiceError) as e:     # a slow or shaky connection: carry on from here
                now = part.stat().st_size if part.exists() else 0
                stalls, size = (stalls + 1 if now <= size else 1), now
                if stalls >= TRIES:
                    raise
                log.info("%s: connection stalled (%s), continuing at %.0f MB", m.title, e, now / 1e6)
                time.sleep(self.pause)
        self.progress = f"{m.title}: unpacking"
        try:
            _extract(part, m, self.base / m.folder)
        finally:                                # a broken file must not be resumed forever
            part.unlink(missing_ok=True)

    def _fetch(self, m: Model, part: Path) -> None:
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with self._client().stream("GET", m.url, headers=headers) as r:
            if r.status_code == 416:            # already complete, or not ours: start over if it won't unpack
                total = have
            else:
                r.raise_for_status()
                if r.status_code != 206:
                    have = 0
                total = have + int(r.headers.get("content-length", 0))
                with open(part, "ab" if have else "wb") as f:
                    for block in r.iter_bytes(1 << 18):
                        f.write(block)
                        have += len(block)
                        self.progress = f"{m.title} {100 * have // max(total, have, 1)}%"
        if have < total:
            raise VoiceError(f"{m.title}: connection lost, try again to continue")
