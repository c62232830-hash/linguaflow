"""Energy VAD with adaptive noise floor: turns a stream into phrases.

Cheap (a few µs per 30 ms frame), so it runs on every source all the time.
Whisper's own Silero VAD then cleans each phrase before decoding.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from .dsp import TARGET_SR

FRAME = int(TARGET_SR * 0.03)  # 30 ms


class Segmenter:
    def __init__(self, sensitivity=0.5, silence_ms=550, max_phrase_s=9.0):
        self.configure(sensitivity, silence_ms, max_phrase_s)
        self.noise_db = -55.0
        self._pending = np.zeros(0, np.float32)
        self._pre = deque(maxlen=10)            # 300 ms pre-roll
        self._cur: list[np.ndarray] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._onset = 0
        self.active = False
        self.last_db = -100.0

    def configure(self, sensitivity, silence_ms, max_phrase_s):
        s = float(min(1.0, max(0.0, sensitivity)))
        self.margin_db = 16.0 - 11.0 * s          # 16 dB (strict) .. 5 dB (sensitive)
        self.abs_floor_db = -48.0 - 10.0 * s
        self.silence_frames_needed = max(5, int(silence_ms / 30))
        self.max_frames = int(max_phrase_s / 0.03)

    @property
    def threshold(self) -> float:
        return max(self.noise_db + self.margin_db, self.abs_floor_db)

    def current_audio(self) -> np.ndarray | None:
        if not self.active or not self._cur:
            return None
        return np.concatenate(self._cur)

    def reset(self):
        self._pending = np.zeros(0, np.float32)
        self._pre.clear()
        self._cur = []
        self.active = False
        self._speech_frames = self._silence_frames = self._onset = 0

    def feed(self, x: np.ndarray) -> list[np.ndarray]:
        """Feed audio, return finished phrases."""
        out: list[np.ndarray] = []
        buf = np.concatenate([self._pending, x]) if self._pending.size else x
        n = len(buf) // FRAME
        for i in range(n):
            fr = buf[i * FRAME:(i + 1) * FRAME]
            db = 20.0 * np.log10(float(np.sqrt(np.mean(fr * fr))) + 1e-9)
            self.last_db = db
            loud = db > self.threshold
            if not self.active:
                # track noise floor only outside speech (fast down, slow up)
                a = 0.15 if db < self.noise_db else 0.01
                self.noise_db = (1 - a) * self.noise_db + a * db
                self._pre.append(fr)
                self._onset = self._onset + 1 if loud else 0
                if self._onset >= 3:
                    self.active = True
                    self._cur = list(self._pre)
                    self._pre.clear()
                    self._speech_frames = self._onset
                    self._silence_frames = 0
            else:
                self._cur.append(fr)
                if loud:
                    self._speech_frames += 1
                    self._silence_frames = 0
                else:
                    self._silence_frames += 1
                if self._silence_frames >= self.silence_frames_needed:
                    out.extend(self._finish(trim=self._silence_frames - 4))
                elif len(self._cur) >= self.max_frames:
                    out.extend(self._cut_long())
        self._pending = buf[n * FRAME:].copy()
        return out

    def _finish(self, trim=0):
        frames = self._cur[:-trim] if trim > 0 else self._cur
        speech = self._speech_frames
        self._cur = []
        self.active = False
        self._onset = 0
        if speech < 10 or not frames:          # < 300 ms of voice: cough/click
            return []
        return [np.concatenate(frames)]

    def _cut_long(self):
        """Phrase too long: split at the quietest frame of the last 1.5 s."""
        tail = 50
        energies = [float(np.mean(f * f)) for f in self._cur[-tail:]]
        cut = len(self._cur) - tail + int(np.argmin(energies))
        head, rest = self._cur[:cut], self._cur[cut:]
        self._cur = rest
        self._speech_frames = max(1, len(rest))
        return [np.concatenate(head)] if head else []
