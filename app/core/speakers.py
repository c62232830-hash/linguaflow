"""Lightweight online speaker clustering.

Not a neural diarizer: a compact voice fingerprint (log band energies of
voiced frames + pitch) compared by cosine similarity. Good enough to tell
2–4 clearly different voices apart in a call, at ~0 CPU cost.
"""
from __future__ import annotations

import numpy as np

SR = 16000
N_FFT = 512
_edges = np.geomspace(80, 7600, 25)
_freqs = np.fft.rfftfreq(N_FFT, 1 / SR)
_bands = [(np.searchsorted(_freqs, lo), np.searchsorted(_freqs, hi)) for lo, hi in zip(_edges[:-1], _edges[1:])]
_win = np.hanning(N_FFT).astype(np.float32)


def _pitch(frame: np.ndarray) -> float:
    f = frame - frame.mean()
    ac = np.correlate(f, f, "full")[len(f) - 1:]
    lo, hi = SR // 400, SR // 70
    if ac[0] <= 0 or hi >= len(ac):
        return 0.0
    k = lo + int(np.argmax(ac[lo:hi]))
    return SR / k if ac[k] > 0.3 * ac[0] else 0.0


def embed(audio: np.ndarray) -> np.ndarray | None:
    n = (len(audio) - N_FFT) // 256
    if n < 8:
        return None
    frames = np.stack([audio[i * 256:i * 256 + N_FFT] for i in range(n)])
    energy = (frames ** 2).mean(axis=1)
    voiced = frames[energy > np.percentile(energy, 60)]
    if len(voiced) < 4:
        return None
    spec = np.abs(np.fft.rfft(voiced * _win, axis=1)) ** 2
    bands = np.stack([spec[:, a:max(b, a + 1)].mean(axis=1) for a, b in _bands], axis=1)
    logb = np.log(bands + 1e-10)
    logb -= logb.mean(axis=1, keepdims=True)          # remove loudness
    feat = logb.mean(axis=0)
    pitches = [p for p in (_pitch(v) for v in voiced[:: max(1, len(voiced) // 12)]) if p > 0]
    pitch = np.median(pitches) if pitches else 150.0
    vec = np.concatenate([feat, [np.log(pitch) * 4.0]])
    vec = vec - vec.mean()
    return vec / (np.linalg.norm(vec) + 1e-9)


class SpeakerTracker:
    def __init__(self, threshold=0.86, max_speakers=6):
        self.threshold = threshold
        self.max_speakers = max_speakers
        self.centroids: list[np.ndarray] = []
        self.counts: list[int] = []

    def reset(self):
        self.centroids.clear()
        self.counts.clear()

    def identify(self, audio: np.ndarray) -> str:
        v = embed(audio)
        if v is None:
            return ""
        if self.centroids:
            sims = [float(c @ v) for c in self.centroids]
            best = int(np.argmax(sims))
            if sims[best] >= self.threshold or len(self.centroids) >= self.max_speakers:
                n = self.counts[best]
                c = (self.centroids[best] * n + v) / (n + 1)
                self.centroids[best] = c / (np.linalg.norm(c) + 1e-9)
                self.counts[best] = min(n + 1, 30)
                return f"Спикер {best + 1}"
        self.centroids.append(v)
        self.counts.append(1)
        return f"Спикер {len(self.centroids)}"
