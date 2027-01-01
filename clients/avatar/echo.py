"""Takes her own voice out of the microphone, so you can talk over her without headphones.

The speaker reports every sample it plays (Played). The canceller finds how late those samples
arrive at the microphone, learns how the room changes them, and subtracts the result.
"""
from __future__ import annotations

import threading

import numpy as np

RATE = 16000
BLOCK = 512
EARLY, LATE = int(0.15 * RATE), int(0.6 * RATE)     # her voice may arrive this much before/after we expect it
LEAD = 64               # aim a little early: a filter can only look back
PARTS = 6               # length of the learned echo, in blocks (0.19 s)


class Played:
    """The last seconds she played, at 16 kHz, addressed by time (sample number = seconds * RATE)."""

    def __init__(self, seconds: float = 8.0):
        self._buf = np.zeros(int(seconds * RATE), dtype=np.float32)
        self._end = 0
        self._lock = threading.Lock()

    def add(self, start: int, samples) -> None:
        with self._lock:
            n = len(self._buf)
            if start > self._end:                   # silence since the last sound
                gap = min(start - self._end, n)
                self._buf[np.arange(start - gap, start) % n] = 0
            self._buf[np.arange(start, start + len(samples)) % n] = samples
            self._end = start + len(samples)

    def get(self, start: int, count: int):
        out = np.zeros(count, dtype=np.float32)
        with self._lock:
            n = len(self._buf)
            a, b = max(start, self._end - n, 0), min(start + count, self._end)
            if b > a:
                out[a - start:b - start] = self._buf[np.arange(a, b) % n]
        return out


def find_delay(mic, played) -> int | None:
    """How many samples later than expected her voice arrives, or None when it isn't in there.

    `played` starts LATE samples before `mic` and ends EARLY samples after it."""
    n = 1 << (len(mic) + len(played)).bit_length()
    cross = np.fft.rfft(mic, n) * np.conj(np.fft.rfft(played, n))
    cross[:n * 100 // RATE] = 0                     # hum
    corr = np.abs(np.fft.irfft(cross / (np.abs(cross) + 1e-9), n)[-(LATE + EARLY):])
    k = int(np.argmax(corr))
    return k - EARLY if corr[k] > 8 * np.sqrt(np.mean(np.square(corr))) else None


class EchoCanceller:
    """A frequency-domain Kalman filter: unlike simpler ones it keeps what it learned while you both talk."""

    def __init__(self, played: Played):
        self.played = played
        self.offset: int | None = None      # add to a microphone sample number to get the played one
        self._mic = np.zeros(RATE, dtype=np.float32)
        self._guess = 0
        self._age = 0                       # blocks since the delay was measured
        self._before = self._after = 0.0    # recent loudness, to see whether it works
        self._reset()

    def _reset(self) -> None:
        bins = BLOCK + 1
        self.w = np.zeros((PARTS, bins), dtype=complex)
        self.p = np.ones((PARTS, bins))
        self.x = np.zeros((PARTS, bins), dtype=complex)
        self.noise = np.ones(bins) * 1e-2

    def clean(self, block, start: int):
        """One microphone block whose first sample was recorded at `start` -> the block without her voice."""
        self._mic = np.concatenate([self._mic[BLOCK:], block])
        self._age += 1
        works = self.offset is not None and self._after < 0.25 * self._before
        if self._age >= 16 and not works:
            self._align(start + BLOCK)
        if self.offset is None:
            return block
        ref = self.played.get(start + self.offset - BLOCK, 2 * BLOCK)
        self.x = np.roll(self.x, 1, axis=0)
        self.x[0] = np.fft.rfft(ref)
        power = np.abs(self.x) ** 2
        if power.sum() < 1e-3:
            return block
        echo = np.fft.irfft((self.x * self.w).sum(axis=0))[BLOCK:]
        err = block - echo
        e = np.fft.rfft(np.concatenate([np.zeros(BLOCK), err]))
        self.noise = 0.8 * self.noise + 0.2 * np.abs(e) ** 2
        gain = self.p / ((power * self.p).sum(axis=0) + 2 * self.noise + 1e-9)
        step = np.fft.irfft(gain * np.conj(self.x) * e, axis=1)
        step[:, BLOCK:] = 0
        self.w += np.fft.rfft(step, axis=1)
        keep = 0.999 ** 2
        self.p = keep * (1 - 0.5 * gain * power) * self.p + (1 - keep) * np.abs(self.w) ** 2
        before, after = float(np.square(block).sum()), float(np.square(err).sum())
        self._before, self._after = 0.95 * self._before + before, 0.95 * self._after + after
        if self._after > 1.5 * self._before:    # it makes things worse: start learning again
            self._reset()
            self._after = 0.0
        if after > before:
            return block
        return err.astype(np.float32)

    def _align(self, end: int) -> None:
        played = self.played.get(end - RATE - LATE, RATE + LATE + EARLY)
        if np.sqrt(np.mean(np.square(played))) < 0.005:
            return
        self._age = 0
        late = find_delay(self._mic, played)
        if late is None:
            return
        offset = LEAD - late
        before, self._guess = self._guess, offset
        if self.offset is None or abs(offset - self.offset) > LEAD and abs(offset - before) <= LEAD:  # seen twice
            self.offset = offset
            self._reset()
