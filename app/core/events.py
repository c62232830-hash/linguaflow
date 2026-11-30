"""Plain data passed between pipeline stages."""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

import numpy as np

_ids = itertools.count(1)


def next_id() -> int:
    return next(_ids)


@dataclass
class Utterance:
    source: str                      # "mic" | "system"
    audio: np.ndarray                # float32 mono 16 kHz
    t_end: float = field(default_factory=time.monotonic)   # when speech ended
    id: int = field(default_factory=next_id)
    text: str = ""
    lang: str = ""
    lang_prob: float = 0.0
    speaker: str = ""


@dataclass
class Translation:
    utt_id: int
    source: str
    speaker: str
    original: str
    translated: str
    src_lang: str
    dst_lang: str
    latency_ms: int = 0
    notes: str = ""                  # slang / idioms explanation
    corrected: str = ""              # grammar-corrected original (my own speech)
    backend: str = ""
    ts: float = field(default_factory=time.time)
