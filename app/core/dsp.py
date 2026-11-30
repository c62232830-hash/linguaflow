"""Tiny DSP helpers: int16 interleaved -> float32 mono 16 kHz, levels."""
from __future__ import annotations

import numpy as np

TARGET_SR = 16000

try:
    import soxr  # high quality streaming resampler
except Exception:  # pragma: no cover
    soxr = None


class StreamResampler:
    """Stateful resampler so chunk borders do not click."""

    def __init__(self, in_rate: int, channels: int):
        self.in_rate = int(in_rate)
        self.channels = max(1, int(channels))
        self._rs = None
        if soxr is not None and self.in_rate != TARGET_SR:
            self._rs = soxr.ResampleStream(self.in_rate, TARGET_SR, 1, dtype="float32", quality="HQ")

    def process(self, raw: bytes) -> np.ndarray:
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
        if self.channels > 1:
            usable = len(x) - (len(x) % self.channels)
            x = x[:usable].reshape(-1, self.channels).mean(axis=1)
        if self.in_rate == TARGET_SR:
            return x
        if self._rs is not None:
            return self._rs.resample_chunk(x)
        # fallback: linear interpolation (ok for speech)
        n_out = int(round(len(x) * TARGET_SR / self.in_rate))
        if n_out <= 0:
            return np.zeros(0, np.float32)
        return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)


def rms_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -100.0
    r = float(np.sqrt(np.mean(x * x)) + 1e-9)
    return 20.0 * np.log10(r)


def level01(db: float) -> float:
    """Map dBFS to a perceptual 0..1 for the UI."""
    return float(min(1.0, max(0.0, (db + 60.0) / 50.0)))
