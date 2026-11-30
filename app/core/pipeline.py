"""Orchestrator: audio sources -> VAD -> Whisper -> translator -> Qt signals.

GUI never blocks: every heavy step lives in its own thread, results reach
widgets only through queued Qt signals.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, Signal

from ..config import MODELS_DIR
from .asr import WhisperEngine
from .audio_capture import LoopbackSource, MicSource
from .dsp import TARGET_SR, level01, rms_db
from .events import Translation, Utterance
from .segmenter import Segmenter
from .speakers import SpeakerTracker
from .translator import Translator

log = logging.getLogger(__name__)

SCRIPTS = {"ru": "cyr", "uk": "cyr", "kk": "cyr", "be": "cyr", "ja": "cjk", "zh": "cjk", "ko": "hangul",
           "ar": "arabic", "hi": "deva"}          # everything else: latin


def script_of(text: str) -> str:
    counts = {"cyr": 0, "latin": 0, "cjk": 0, "hangul": 0, "arabic": 0, "deva": 0}
    for ch in text:
        o = ord(ch)
        if 0x400 <= o <= 0x4FF:
            counts["cyr"] += 1
        elif ch.isascii() and ch.isalpha() or 0xC0 <= o <= 0x24F:
            counts["latin"] += 1
        elif 0x3040 <= o <= 0x30FF or 0x4E00 <= o <= 0x9FFF:
            counts["cjk"] += 1
        elif 0xAC00 <= o <= 0xD7AF:
            counts["hangul"] += 1
        elif 0x600 <= o <= 0x6FF:
            counts["arabic"] += 1
        elif 0x900 <= o <= 0x97F:
            counts["deva"] += 1
    best = max(counts, key=counts.get)
    return best if counts[best] else "latin"


class Pipeline(QObject):
    levels = Signal(float, float)                 # mic, system  (0..1)
    state = Signal(str)                           # idle/loading/listening/speech/processing/error
    partial = Signal(str, str)                    # source, text (live preview)
    recognized = Signal(int, str, str, str, str)  # utt_id, source, speaker, text, lang
    translated = Signal(object)                   # Translation
    failed = Signal(int, str)                     # utt_id, error
    explained = Signal(int, str)                  # utt_id, explanation
    status = Signal(str, str)                     # message, kind(info/warn/error)
    model_state = Signal(str, bool)               # label, ready
    sources = Signal(dict)                        # per-source health
    language = Signal(str, float)                 # detected language, probability

    def __init__(self, settings, history=None):
        super().__init__()
        self.s = settings
        self.history = history
        self.translator = Translator(settings)
        self.engine = WhisperEngine()
        self.speakers = SpeakerTracker()
        self.running = False
        self._sources: dict[str, object] = {}
        self._segs = {"mic": self._new_seg(), "system": self._new_seg()}
        self._asr_q: queue.Queue = queue.Queue()
        self._asr_busy = False
        self._pending_tr = 0
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="translate")
        self._context: deque[str] = deque(maxlen=12)
        self._last_foreign = "en"
        self._last_lang = {"mic": None, "system": None}
        self._last_partial = 0.0
        self._mute_until = 0.0
        self._tts_busy = False
        self._model_key = None
        self._state = "idle"
        self._session_started = False
        threading.Thread(target=self._asr_loop, name="asr", daemon=True).start()

    # ------------------------------------------------------------ control
    def _new_seg(self):
        return Segmenter(self.s.vad_sensitivity, self.s.silence_ms, self.s.max_phrase_s)

    def start(self):
        if self.running:
            return
        self.running = True
        self._session_started = False
        self.speakers.reset()
        self._ensure_model()
        self._open_sources()
        self._pump_stop = threading.Event()
        threading.Thread(target=self._pump, name="pump", daemon=True).start()
        self._set_state("loading" if self.engine.model is None else "listening")

    def stop(self):
        if not self.running:
            return
        self.running = False
        self._pump_stop.set()
        for src in self._sources.values():
            src.stop()
        self._sources.clear()
        for seg in self._segs.values():
            seg.reset()
        self.partial.emit("system", "")
        self.partial.emit("mic", "")
        self.levels.emit(0.0, 0.0)
        self._set_state("idle")

    def toggle(self):
        self.stop() if self.running else self.start()

    def reconfigure(self, audio_changed=False):
        """Settings changed in the UI."""
        for seg in self._segs.values():
            seg.configure(self.s.vad_sensitivity, self.s.silence_ms, self.s.max_phrase_s)
        self.translator.configure(self.s)
        if self.running:
            if audio_changed:
                for src in self._sources.values():
                    src.stop()
                self._sources.clear()
                self._open_sources()
            self._ensure_model()

    def preload(self):
        self._ensure_model()

    def set_tts_busy(self, busy: bool):
        self._tts_busy = busy
        if not busy:
            self._mute_until = time.monotonic() + 0.35

    def explain(self, utt_id: int, text: str, src: str, dst: str):
        ctx = list(self._context)

        def job():
            try:
                self.explained.emit(utt_id, self.translator.explain(text, src, dst, ctx))
            except Exception as e:
                self.explained.emit(utt_id, f"⚠ {e}")
        self._pool.submit(job)

    def translate_typed(self, text: str):
        """Manual input box: my text -> companion's language; their text -> mine.
        The language is told apart by its alphabet (ru vs en, ja, ar…)."""
        me, other = self.s.target_lang, self.companion_lang()
        sc = script_of(text)
        if sc == SCRIPTS.get(other, "latin") and sc != SCRIPTS.get(me, "latin"):
            src, dst, who = other, me, "Собеседник"
        else:
            src, dst, who = me, other, "Вы"
        u = Utterance(source="mic", audio=np.zeros(1, np.float32))
        u.text, u.lang, u.speaker = text, src, who
        self.recognized.emit(u.id, "mic", u.speaker, text, src)
        self._submit_translation(u, dst)

    # ------------------------------------------------------------ internals
    def _set_state(self, st):
        if st != self._state:
            self._state = st
            self.state.emit(st)

    def _ensure_model(self):
        key = (self.s.asr_model, self.s.asr_device)
        if key != self._model_key:
            self._model_key = key
            self._asr_q.put(("load", key))

    def _open_sources(self):
        if self.s.capture_mic:
            self._sources["mic"] = MicSource(self.s.mic_device)
        if self.s.capture_system:
            self._sources["system"] = LoopbackSource(self.s.output_device)
        for src in self._sources.values():
            src.start()
        if not self._sources:
            self.status.emit("Не выбран ни один источник звука", "warn")

    def _muted(self) -> bool:
        return self.s.mute_during_tts and (self._tts_busy or time.monotonic() < self._mute_until)

    def _pump(self):
        lv = {"mic": 0.0, "system": 0.0}
        last_health = 0.0
        stop = self._pump_stop
        sys_busy_until = 0.0
        while not stop.wait(0.03):
            muted = self._muted()
            # system first: while the companion speaks, the mic is ignored (speaker echo)
            for name, src in sorted(self._sources.items(), key=lambda kv: kv[0] != "system"):
                chunks = src.drain()
                seg = self._segs[name]
                if not chunks:
                    lv[name] *= 0.85
                    continue
                x = np.concatenate(chunks)
                target = level01(rms_db(x))
                lv[name] = max(target, lv[name] * 0.8)
                echo = (name == "mic" and self.s.mic_duplex_guard and "system" in self._sources
                        and time.monotonic() < sys_busy_until)
                if muted or echo:
                    seg.reset()
                    continue
                if name == "system" and seg.active:
                    sys_busy_until = time.monotonic() + 0.4
                for phrase in seg.feed(x):
                    self._asr_q.put(("final", Utterance(source=name, audio=phrase)))
            for name in ("mic", "system"):
                if name not in self._sources:
                    lv[name] *= 0.8
            self.levels.emit(lv["mic"], lv["system"])

            # live partial preview: only when the recogniser is idle
            now = time.monotonic()
            if (self.s.live_partials and self.engine.model is not None and not self._asr_busy
                    and self._asr_q.empty() and now - self._last_partial > 0.7):
                for name, seg in self._segs.items():
                    audio = seg.current_audio()
                    if audio is not None and len(audio) > TARGET_SR:
                        self._last_partial = now
                        self._asr_q.put(("partial", (name, audio[-TARGET_SR * 6:].copy())))
                        break

            if self.engine.model is None:
                self._set_state("loading")
            elif any(seg.active for seg in self._segs.values()):
                self._set_state("speech")
            elif self._asr_busy or self._pending_tr > 0 or not self._asr_q.empty():
                self._set_state("processing")
            else:
                self._set_state("listening")

            if now - last_health > 1.0:
                last_health = now
                self.sources.emit({
                    n: {"enabled": n in self._sources,
                        "connected": getattr(self._sources.get(n), "connected", False),
                        "device": getattr(self._sources.get(n), "device_label", ""),
                        "error": getattr(self._sources.get(n), "error", "")}
                    for n in ("mic", "system")})

    def _asr_loop(self):
        while True:
            kind, payload = self._asr_q.get()
            if kind == "load":
                if payload != self._model_key:
                    continue  # superseded by a newer request
                self.model_state.emit(f"Загрузка {payload[0]}…", False)
                try:
                    label = self.engine.load(payload[0], payload[1], str(MODELS_DIR))
                    self.model_state.emit(f"{payload[0]} · {label}", True)
                except Exception as e:
                    self.model_state.emit("Ошибка модели", False)
                    self.status.emit(str(e), "error")
                    self._set_state("error")
                continue
            if self.engine.model is None:
                continue
            self._asr_busy = True
            try:
                if kind == "partial":
                    name, audio = payload
                    hint = self._lang_hint(name)
                    text, _, _ = self.engine.transcribe(audio, language=hint, fast=True)
                    if self.running and self._segs[name].active:
                        self.partial.emit(name, text)
                else:
                    self._final(payload)
            except Exception as e:
                log.exception("asr error")
                self.status.emit(f"Распознавание: {e}", "error")
            finally:
                self._asr_busy = False

    def companion_lang(self) -> str:
        """Language of the person I talk to: chosen in settings, else the last one heard."""
        s = self.s
        if s.source_lang not in ("auto", s.target_lang):
            return s.source_lang
        if self._last_foreign and self._last_foreign != s.target_lang:
            return self._last_foreign
        return "en" if s.target_lang != "en" else "ru"

    def _mic_is_shared(self) -> bool:
        """One microphone for both people (in-person talk without system audio)."""
        return self.s.two_way and not self.s.capture_system

    def _lang_hint(self, source: str):
        s = self.s
        if source == "mic" and not self._mic_is_shared():
            return s.target_lang
        if not s.auto_detect and s.source_lang != "auto":
            return s.source_lang
        return self._last_lang.get(source)

    def _final(self, u: Utterance):
        s = self.s
        me, other = s.target_lang, self.companion_lang()
        language = None
        source_fixed = False
        if u.source == "mic" and not self._mic_is_shared():
            language, source_fixed = me, True          # the microphone is me: no guessing
        elif u.source == "mic":
            language, _ = self.engine.detect(u.audio, [me, other])
            language = language or None
        elif not s.auto_detect and s.source_lang != "auto":
            language, source_fixed = s.source_lang, True
        text, lang, prob = self.engine.transcribe(u.audio, language=language, beam_size=s.beam_size)
        self.partial.emit(u.source, "")
        if not text:
            return
        u.text, u.lang, u.lang_prob = text, lang, prob
        self._last_lang[u.source] = lang if prob > 0.6 or source_fixed else None
        self.language.emit(lang, prob)

        if u.source == "mic":
            u.speaker = "Вы" if lang == me or not self._mic_is_shared() else "Собеседник"
        else:
            u.speaker = (self.speakers.identify(u.audio) if s.diarization else "") or "Собеседник"

        if lang == me:
            dst = other                                 # my speech -> companion's language
        else:
            dst = me                                    # their speech -> my language
            self._last_foreign = lang
        self.recognized.emit(u.id, u.source, u.speaker, text, lang)
        self._submit_translation(u, dst)

    def _submit_translation(self, u: Utterance, dst: str):
        ctx = list(self._context)[-self.s.context_size:]
        self._context.append(f"{u.speaker}: {u.text}")
        self._pending_tr += 1

        def job():
            try:
                r = self.translator.translate(u.text, u.lang, dst, ctx, grammar=(u.source == "mic"))
                t = Translation(utt_id=u.id, source=u.source, speaker=u.speaker, original=u.text,
                                translated=r.text, src_lang=u.lang, dst_lang=dst,
                                latency_ms=int((time.monotonic() - u.t_end) * 1000),
                                notes=r.notes, corrected=r.corrected, backend=r.backend)
                self.translated.emit(t)
                if self.history is not None and self.s.history_enabled:
                    if not self._session_started:
                        self.history.start_session(self.s.mode)
                        self._session_started = True
                    self.history.add(t)
            except Exception as e:
                self.failed.emit(u.id, str(e))
                self.status.emit(str(e), "error")
            finally:
                self._pending_tr -= 1
        self._pool.submit(job)
