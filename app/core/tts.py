"""Text-to-speech: Edge TTS synthesis in a worker thread, Qt playback."""
from __future__ import annotations

import asyncio
import logging
import queue
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from ..languages import default_voice

log = logging.getLogger(__name__)
_TMP = Path(tempfile.gettempdir()) / "linguaflow_tts"
_TMP.mkdir(exist_ok=True)


class TTSPlayer(QObject):
    """Edge neural voices first; if the service is unreachable, falls back to
    the offline Windows voices (QtTextToSpeech / WinRT / SAPI)."""
    ready = Signal(str)          # synthesized file path (worker -> GUI thread)
    fallback = Signal(str, str)  # text, lang (worker -> GUI thread)
    playing = Signal(bool)
    error = Signal(str)
    EDGE_BENCH_S = 300

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self._q: queue.Queue = queue.Queue()
        self._pending: list[str] = []
        self._n = 0
        self._edge_bad_until = 0.0
        self._warned_langs: set[str] = set()
        self._local = None
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.ready.connect(self._enqueue_file)
        self.fallback.connect(self._speak_local)
        threading.Thread(target=self._worker, name="tts", daemon=True).start()

    # public ----------------------------------------------------------
    def speak(self, text: str, lang: str):
        if not text.strip():
            return
        if time.monotonic() < self._edge_bad_until:
            self._speak_local(text, lang)
            return
        # real-time: never let more than two phrases pile up
        while self._q.qsize() >= 2:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        voice = self.s.tts_voice if self.s.tts_voice and self.s.tts_voice.startswith(lang) else default_voice(lang)
        self._q.put((text, voice, self.s.tts_rate, lang))

    def stop(self):
        self._pending.clear()
        self.player.stop()
        if self._local is not None:
            self._local.stop()

    # worker ----------------------------------------------------------
    def _worker(self):
        import edge_tts
        loop = asyncio.new_event_loop()
        while True:
            text, voice, rate, lang = self._q.get()
            if time.monotonic() < self._edge_bad_until:
                self.fallback.emit(text, lang)
                continue
            self._n = (self._n + 1) % 16
            path = _TMP / f"tts_{self._n}.mp3"
            try:
                comm = edge_tts.Communicate(text, voice, rate=f"{int(rate):+d}%", volume="+0%")
                loop.run_until_complete(asyncio.wait_for(comm.save(str(path)), timeout=8))
                self.ready.emit(str(path))
            except Exception as e:
                log.warning("edge tts failed, using Windows voices: %s", e)
                self._edge_bad_until = time.monotonic() + self.EDGE_BENCH_S
                self.fallback.emit(text, lang)

    # offline fallback (GUI thread) -------------------------------------
    def _speak_local(self, text: str, lang: str):
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
        except Exception as e:
            self.error.emit(f"Озвучка недоступна: {e}")
            return
        if self._local is None:
            self._local = QTextToSpeech(self)
            self._local.stateChanged.connect(
                lambda st: self.playing.emit(st == QTextToSpeech.State.Speaking))
        voices = [v for v in self._local.availableVoices() if v.locale().name().startswith(lang)]
        if not voices:
            if lang not in self._warned_langs:
                self._warned_langs.add(lang)
                self.error.emit(f"Нет голоса Windows для «{lang}». Edge TTS недоступен — установите "
                                f"языковой пакет речи в Параметрах Windows → Время и язык → Речь.")
            return
        self._local.setVoice(voices[0])
        self._local.setRate(max(-1.0, min(1.0, self.s.tts_rate / 100)))
        self._local.setVolume(max(0.0, min(1.0, self.s.tts_volume / 100)))
        self._local.say(text)

    # GUI thread ------------------------------------------------------
    def _enqueue_file(self, path: str):
        self._pending.append(path)
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._play_next()

    def _play_next(self):
        if not self._pending:
            self.playing.emit(False)
            return
        path = self._pending.pop(0)
        self.audio.setVolume(max(0.0, min(1.0, self.s.tts_volume / 100)))
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()
        self.playing.emit(True)

    def _on_status(self, st):
        if st in (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia):
            self._play_next()
