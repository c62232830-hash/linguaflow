"""Frameless glass main window + wiring between pipeline, pages, overlay, TTS."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QSizeGrip, QStackedWidget, QVBoxLayout,
                               QWidget)

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ..config import APP_VERSION, MODE_TITLES, MODES
from ..core.updater import RELEASES_PAGE
from .pages import HistoryPage, LivePage, SettingsPage
from .theme import T, stylesheet
from .widgets import NavRail, TitleBar, Toast, anim, fade_in

AUDIO_KEYS = {"capture_mic", "capture_system", "mic_device", "output_device"}
PIPE_KEYS = AUDIO_KEYS | {"asr_model", "asr_device", "vad_sensitivity", "silence_ms", "max_phrase_s",
                          "backend", "claude_model", "claude_api_key", "openai_base_url", "openai_model",
                          "openai_api_key", "explain_slang", "fix_grammar"}
SAMPLE = {"ru": "Привет! Так будет звучать перевод.", "en": "Hi! This is how the translation will sound.",
          "de": "Hallo! So klingt die Übersetzung.", "es": "¡Hola! Así sonará la traducción.",
          "fr": "Salut ! Voici la voix de la traduction.", "uk": "Привіт! Так звучатиме переклад."}


class MainWindow(QWidget):
    def __init__(self, settings, pipeline, history, tts, overlay):
        super().__init__()
        self.s, self.pipe, self.history, self.tts, self.overlay = settings, pipeline, history, tts, overlay
        self.hotkeys = None
        self.setWindowTitle("LinguaFlow — Live Translation AI")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(1120, 720)
        if len(self.s.win_geometry) == 4:
            self.setGeometry(*self.s.win_geometry)
        else:
            self.resize(1280, 820)
        self.phase = 0.0
        self._t0 = time.perf_counter()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.title = TitleBar()
        self.title.minimize.connect(self.showMinimized)
        self.title.close.connect(self.close)
        root.addWidget(self.title)
        body = QHBoxLayout()
        body.setContentsMargins(6, 0, 0, 0)
        body.setSpacing(0)
        self.nav = NavRail([("live", "Live"), ("history", "История"), ("settings", "Настройки")])
        self.nav.changed.connect(self._goto)
        body.addWidget(self.nav)
        self.stack = QStackedWidget()
        self.live = LivePage(settings)
        self.hist = HistoryPage(history)
        self.sett = SettingsPage(settings)
        for p in (self.live, self.hist, self.sett):
            self.stack.addWidget(p)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        self._grip = grip
        self.toast = Toast(self)

        # ambient background animation (slow, cheap)
        self._bg_timer = QTimer(self, timeout=self._bg_tick, interval=50)
        self._bg_timer.start()
        self._save = QTimer(self, singleShot=True, interval=600, timeout=self._persist)

        self._wire()
        self._update_title()
        self.setWindowOpacity(0.0)

    # ───────────────────────────────────────────── wiring
    def _wire(self):
        p, live = self.pipe, self.live
        p.levels.connect(live.set_levels)
        p.state.connect(self._on_state)
        p.partial.connect(self.overlay.on_partial)
        p.recognized.connect(live.feed.add)
        p.recognized.connect(self.overlay.on_recognized)
        p.translated.connect(self._on_translated)
        p.failed.connect(live.feed.failed)
        p.explained.connect(self._on_explained)
        p.status.connect(lambda m, k: self.toast.show_msg(m, k))
        p.model_state.connect(live.set_model)
        p.sources.connect(live.set_sources)
        p.language.connect(live.set_language)
        self.tts.playing.connect(p.set_tts_busy)
        self.tts.error.connect(lambda m: self.toast.show_msg(m, "warn"))

        live.toggle_requested.connect(self.toggle)
        live.mode_changed.connect(self.apply_mode)
        live.langs_changed.connect(lambda: self._setting_changed("langs", source="live"))
        live.manual_translate.connect(self._manual)
        live.overlay_toggled.connect(self.set_overlay_visible)
        live.lock_toggled.connect(lambda on: self.overlay.set_locked(on))
        live.source_toggled.connect(self._toggle_source)
        live.show_source_switches()
        live.feed.speak.connect(self.tts.speak)
        live.feed.explain.connect(p.explain)

        self.sett.changed.connect(lambda k: self._setting_changed(k, source="settings"))
        self.sett.test_voice.connect(lambda: self.tts.speak(SAMPLE.get(self.s.target_lang, SAMPLE["en"]),
                                                            self.s.target_lang if self.s.target_lang in SAMPLE else "en"))
        self.sett.reset_overlay.connect(self.overlay.reset_position)

        self.overlay.lock_changed.connect(lambda _: self._sync_views())
        self.overlay.geometry_changed.connect(self._save.start)
        self.overlay.closed.connect(lambda: self.set_overlay_visible(False))
        self._explain_for_overlay: int | None = None

    # ───────────────────────────────────────────── updates
    def attach_updater(self, upd):
        self.updater = upd
        upd.available.connect(self._update_available)
        upd.uptodate.connect(lambda: (self.sett.set_update_status(f"У вас последняя версия {APP_VERSION}", "ok"),
                                      self.toast.show_msg("Установлена последняя версия", "ok", 2200)))
        upd.progress.connect(self._update_progress)
        upd.ready.connect(self._update_ready)
        upd.error.connect(self._update_error)
        self.title.update_btn.clicked.connect(self.start_update)
        self.sett.check_updates.connect(lambda: upd.check(manual=True))
        self.sett.install_update.connect(self.start_update)
        self.sett.open_release.connect(
            lambda: QDesktopServices.openUrl(QUrl((upd.latest or {}).get("page") or RELEASES_PAGE)))

    def _update_available(self, info):
        v = info["version"]
        self.title.update_btn.setText(f"↑  Обновить до {v}")
        self.title.update_btn.setEnabled(True)
        self.title.update_btn.show()
        self.sett.set_update_available(info, self.updater.can_self_update)
        self.toast.show_msg(f"Доступна версия {v}: нажмите «Обновить» в заголовке окна", "ok", 6000)

    def start_update(self):
        upd = self.updater
        info = upd.latest or {}
        if not upd.can_self_update or not info.get("url"):
            # source checkout or no installer asset: let the user download it
            QDesktopServices.openUrl(QUrl(info.get("page") or RELEASES_PAGE))
            return
        if self.pipe.running:
            self.toggle()
        self.title.update_btn.setEnabled(False)
        self.title.update_btn.setText("Загрузка 0%")
        upd.download()

    def _update_progress(self, p):
        self.title.update_btn.setText(f"Загрузка {int(p * 100)}%")
        self.sett.set_update_progress(p)

    def _update_ready(self, path):
        self.sett.set_update_progress(None)
        self.title.update_btn.setText("Устанавливаю…")
        if self.updater.apply(path):
            self.toast.show_msg("Устанавливаю обновление: LinguaFlow перезапустится сам", "ok", 3000)
            QTimer.singleShot(900, self.close)
        else:
            self._update_error("Это копия из исходников: запустите скачанный установщик вручную")

    def _update_error(self, msg):
        self.toast.show_msg(msg, "warn", 5000)
        self.sett.set_update_progress(None)
        self.sett.set_update_status(msg, "error")
        if self.updater.latest:
            self.title.update_btn.setEnabled(True)
            self.title.update_btn.setText(f"↑  Обновить до {self.updater.latest['version']}")

    def attach_hotkeys(self, hk):
        self.hotkeys = hk
        hk.triggered.connect(self._hotkey)
        hk.failed.connect(lambda a, seq: self.toast.show_msg(f"Сочетание {seq} занято другой программой", "warn"))
        self._register_hotkeys()

    def _register_hotkeys(self):
        if self.hotkeys:
            s = self.s
            self.hotkeys.register({"toggle": s.hk_toggle, "overlay": s.hk_overlay, "lock": s.hk_lock,
                                   "mode": s.hk_mode, "explain": s.hk_explain})

    # ───────────────────────────────────────────── actions
    def toggle(self):
        self.pipe.toggle()
        self.live.set_running(self.pipe.running)
        if self.pipe.running and self.s.overlay_visible and not self.overlay.isVisible():
            self.overlay.show()

    def set_overlay_visible(self, on: bool):
        self.s.overlay_visible = on
        self.overlay.setVisible(on)
        self._sync_views()
        self._save.start()

    def apply_mode(self, mode: str):
        self.s.apply_mode(mode)
        self.overlay.apply_settings()
        self.pipe.reconfigure(audio_changed=True)
        self._sync_views()
        self._update_title()
        title, sub = MODE_TITLES[mode]
        self.toast.show_msg(f"Режим {title} — {sub.lower()}", "ok", 2600)
        self._save.start()

    def cycle_mode(self):
        i = (MODES.index(self.s.mode) + 1) % len(MODES)
        self.apply_mode(MODES[i])
        self.live.modes.set_mode(self.s.mode)

    def _manual(self, text):
        self.pipe.translate_typed(text)

    def _hotkey(self, action):
        if action == "toggle":
            self.toggle()
            self.toast.show_msg("Перевод запущен" if self.pipe.running else "Перевод остановлен", "ok", 1500)
        elif action == "overlay":
            self.set_overlay_visible(not self.overlay.isVisible())
        elif action == "lock":
            self.overlay.set_locked(not self.s.overlay_locked)
        elif action == "mode":
            self.cycle_mode()
        elif action == "explain":
            card = self.live.feed.last_card()
            if card and card.translated_text:
                self._explain_for_overlay = card.utt_id
                card._explain()
                self.overlay.show_note("✦ Объясняю фразу…", card.original_text)

    # ───────────────────────────────────────────── pipeline events
    def _toggle_source(self, name: str):
        key = "capture_mic" if name == "mic" else "capture_system"
        setattr(self.s, key, not getattr(self.s, key))
        on = getattr(self.s, key)
        self._setting_changed(key, source="live")
        if not self.pipe.running:
            self.live.show_source_switches()
        what = "Микрофон" if name == "mic" else "Системный звук"
        self.toast.show_msg(f"{what} {'включён' if on else 'выключен'}", "ok", 1600)

    def _on_state(self, st):
        self.live.set_state(st)
        self.live.set_running(self.pipe.running)
        if st == "idle":
            self.live.show_source_switches()

    def _on_translated(self, t):
        self.live.feed.translated(t)
        self.overlay.on_translated(t)
        self.live.set_latency(t.latency_ms)
        scope = self.s.tts_scope
        if self.s.tts_enabled and (scope == "all" or (scope == "mine") == (t.source == "mic")):
            self.tts.speak(t.translated, t.dst_lang)

    def _on_explained(self, utt_id, text):
        self.live.feed.explained(utt_id, text)
        if utt_id == self._explain_for_overlay:
            self._explain_for_overlay = None
            self.overlay.show_note("✦ Объяснение", text)

    # ───────────────────────────────────────────── settings
    def _setting_changed(self, key, source):
        s = self.s
        if key in PIPE_KEYS:
            self.pipe.reconfigure(audio_changed=key in AUDIO_KEYS)
            if key == "backend":
                self.live.update_backend_chip()
        if key.startswith("overlay_"):
            if key == "overlay_visible":
                self.overlay.setVisible(s.overlay_visible)
            elif key == "overlay_locked":
                self.overlay.set_locked(s.overlay_locked, emit=False)
            else:
                self.overlay.apply_settings()
        if key == "accent":
            T.set_accents(s.accent, s.accent2)
            QApplication.instance().setStyleSheet(stylesheet())
            self.title.refresh_accent()
            self.update()
            for w in self.findChildren(QWidget):
                w.update()
            self.overlay.update()
        if key == "animations":
            T.animations = s.animations
        if key == "window_opacity":
            self.setWindowOpacity(s.window_opacity)
        if key.startswith("hk_"):
            self._register_hotkeys()
        if key == "auto_update" and getattr(self, "updater", None):
            self.updater.set_auto(s.auto_update)
        if key in ("langs", "target_lang", "source_lang", "two_way", "auto_detect"):
            self._update_title()
        if source == "settings":
            self.live.reload()
        else:
            self.sett.reload()
        self._save.start()

    def _sync_views(self):
        self.live.reload()
        self.sett.reload()

    def _update_title(self):
        from .. import languages as L
        src = L.name(self.s.source_lang)
        arrow = "⇄" if self.s.two_way else "→"
        self.title.mode_label.setText(f"{MODE_TITLES[self.s.mode][0]} Mode   ·   {src} {arrow} {L.name(self.s.target_lang)}")

    def _persist(self):
        g = self.geometry()
        if not self.isMaximized():
            self.s.win_geometry = [g.x(), g.y(), g.width(), g.height()]
        self.s.save()

    # ───────────────────────────────────────────── navigation / visuals
    def _goto(self, i):
        page = self.stack.widget(i)
        self.stack.setCurrentIndex(i)
        fade_in(page, 320)
        if T.animations:
            end = page.pos()
            anim(page, 18, 0, 380, lambda v: page.move(end.x(), end.y() + int(v)))

    def showEvent(self, e):
        anim(self, 0, self.s.window_opacity, 520, self.setWindowOpacity)

    def resizeEvent(self, e):
        self._grip.move(self.width() - 18, self.height() - 18)

    def _bg_tick(self):
        if self.isMinimized() or not self.isVisible():
            return
        self.phase = time.perf_counter() - self._t0
        if T.animations:
            self.update(QRectF(0, 0, self.width(), self.height()).toRect())

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        rad = 0 if self.isMaximized() else 22
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(13, 15, 20, 250))
        g.setColorAt(0.55, QColor(7, 8, 11, 250))
        g.setColorAt(1, QColor(10, 10, 16, 250))
        p.fillPath(path, g)
        p.save()
        p.setClipPath(path)
        ph = self.phase
        for cx, cy, rr, col, sp in ((0.18, 0.12, 0.55, T.accent, 0.11), (0.88, 0.85, 0.6, T.accent2, 0.08),
                                    (0.65, 0.05, 0.35, T.accent2, 0.13)):
            x = r.width() * (cx + 0.05 * math.sin(ph * sp * 6))
            y = r.height() * (cy + 0.05 * math.cos(ph * sp * 5))
            rg = QRadialGradient(QPointF(x, y), r.width() * rr)
            rg.setColorAt(0, T.a(col, 34))
            rg.setColorAt(1, T.a(col, 0))
            p.fillRect(r, rg)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawPath(path)

    def closeEvent(self, e):
        self.pipe.stop()
        self._persist()
        if self.hotkeys:
            self.hotkeys.unregister_all()
        self.overlay.close()
        QApplication.instance().quit()
