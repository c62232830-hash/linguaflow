"""Live / History / Settings pages."""
from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import languages as L
from ..config import APP_VERSION, MODE_TITLES
from .theme import ACCENT_PRESETS, T, font
from .widgets import (W600, Feed, GlassCard, GlowButton, IconButton, ModeSelector, Orb, StatChip,
                      Toggle, Waveform, section_label)

MODE_GLYPHS = {"gaming": "game", "conversation": "chat", "meeting": "people", "video": "video"}
STATE_TEXT = {
    "idle": ("Готов к работе", "Нажмите на сферу, чтобы начать"),
    "loading": ("Загрузка моделей…", "Первый запуск скачивает модель распознавания"),
    "listening": ("Слушаю", "Говорите — перевод появится мгновенно"),
    "speech": ("Слышу речь", "Распознаю…"),
    "processing": ("Перевожу", "AI обрабатывает фразу"),
    "error": ("Ошибка", "Подробности — в уведомлении"),
}


def lang_items(with_auto=False):
    items = [("Автоопределение", L.AUTO)] if with_auto else []
    return items + [(f"{v[0]}", k) for k, v in L.LANGUAGES.items()]


def fill_combo(cb: QComboBox, items, value):
    cb.blockSignals(True)
    cb.clear()
    for label, val in items:
        cb.addItem(label, val)
    i = cb.findData(value)
    cb.setCurrentIndex(max(0, i))
    cb.blockSignals(False)


# ════════════════════════════════════════════════════════════════ LIVE
class LivePage(QWidget):
    toggle_requested = Signal()
    mode_changed = Signal(str)
    langs_changed = Signal()
    manual_translate = Signal(str)
    overlay_toggled = Signal(bool)
    lock_toggled = Signal(bool)
    source_toggled = Signal(str)        # "mic" | "system"

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        root = QHBoxLayout(self)
        root.setContentsMargins(22, 6, 22, 22)
        root.setSpacing(18)

        # ── left column
        left = QVBoxLayout()
        left.setSpacing(14)
        hero = GlassCard(tint=T.accent)
        hv = QVBoxLayout(hero)
        hv.setContentsMargins(20, 18, 20, 18)
        hv.setSpacing(4)
        self.orb = Orb()
        self.orb.clicked.connect(self.toggle_requested)
        hv.addWidget(self.orb, 1)
        self.state_title = QLabel(STATE_TEXT["idle"][0])
        self.state_title.setObjectName("h1")
        self.state_title.setAlignment(Qt.AlignCenter)
        self.state_sub = QLabel(STATE_TEXT["idle"][1])
        self.state_sub.setObjectName("muted")
        self.state_sub.setAlignment(Qt.AlignCenter)
        hv.addWidget(self.state_title)
        hv.addWidget(self.state_sub)
        hv.addSpacing(8)
        self.btn = GlowButton()
        self.btn.clicked.connect(lambda: (self.btn.setChecked(not self.btn.isChecked()), self.toggle_requested.emit()))
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(self.btn)
        brow.addStretch(1)
        hv.addLayout(brow)
        left.addWidget(hero, 5)

        wave_card = GlassCard()
        wv = QVBoxLayout(wave_card)
        wv.setContentsMargins(18, 14, 18, 12)
        head = QHBoxLayout()
        head.addWidget(section_label("Аудио в реальном времени"))
        head.addStretch(1)
        for name, col in (("Микрофон", T.accent), ("Система", T.accent2)):
            dot = QLabel("●")
            dot.setStyleSheet(f"color:{col.name()}; font-size:10px;")
            head.addWidget(dot)
            lb = QLabel(name)
            lb.setObjectName("muted")
            lb.setFont(font(11))
            head.addWidget(lb)
            head.addSpacing(6)
        self._legend_dots = head
        wv.addLayout(head)
        self.wave = Waveform()
        wv.addWidget(self.wave)
        left.addWidget(wave_card, 2)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.chip_latency = StatChip("Задержка", "clock")
        self.chip_lang = StatChip("Язык речи", "globe")
        self.chip_mic = StatChip("Микрофон", "mic")
        self.chip_sys = StatChip("Системный звук", "speaker")
        for chip, name in ((self.chip_mic, "mic"), (self.chip_sys, "system")):
            chip.setCursor(Qt.PointingHandCursor)
            chip.setToolTip("Нажмите, чтобы включить или выключить")
            chip.clicked.connect(lambda n=name: self.source_toggled.emit(n))
        self.chip_model = StatChip("Распознавание", "sparkle")
        self.chip_backend = StatChip("Перевод", "subtitles")
        for i, c in enumerate((self.chip_latency, self.chip_lang, self.chip_mic, self.chip_sys,
                               self.chip_model, self.chip_backend)):
            grid.addWidget(c, i // 2, i % 2)
        left.addLayout(grid)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(440)
        root.addWidget(lw)

        # ── right column
        right = QVBoxLayout()
        right.setSpacing(14)
        lang_card = GlassCard()
        lh = QHBoxLayout(lang_card)
        lh.setContentsMargins(18, 12, 18, 12)
        lh.setSpacing(10)
        col_src = QVBoxLayout()
        col_src.setSpacing(4)
        col_src.addWidget(section_label("Оригинал"))
        self.cb_src = QComboBox()
        self.cb_src.setObjectName("pill")
        self.cb_src.setMinimumWidth(170)
        col_src.addWidget(self.cb_src)
        lh.addLayout(col_src)
        self.b_swap = IconButton("swap", "Поменять языки местами", 40, 15)
        self.b_swap.clicked.connect(self._swap)
        lh.addWidget(self.b_swap, 0, Qt.AlignBottom)
        col_dst = QVBoxLayout()
        col_dst.setSpacing(4)
        col_dst.addWidget(section_label("Мой язык / перевод"))
        self.cb_dst = QComboBox()
        self.cb_dst.setObjectName("pill")
        self.cb_dst.setMinimumWidth(170)
        col_dst.addWidget(self.cb_dst)
        lh.addLayout(col_dst)
        lh.addStretch(1)
        self.t_auto = Toggle(self.s.auto_detect)
        self.t_two = Toggle(self.s.two_way)
        for t, text, tip in ((self.t_auto, "Авто", "Автоматическое определение языка"),
                             (self.t_two, "Двусторонний", "Ваша речь переводится на язык собеседника")):
            box = QVBoxLayout()
            box.setSpacing(6)
            lb = QLabel(text)
            lb.setObjectName("muted")
            lb.setFont(font(11, W600))
            lb.setToolTip(tip)
            box.addWidget(lb, 0, Qt.AlignHCenter)
            box.addWidget(t, 0, Qt.AlignHCenter)
            lh.addLayout(box)
        self.cb_src.currentIndexChanged.connect(self._langs)
        self.cb_dst.currentIndexChanged.connect(self._langs)
        self.t_auto.toggled.connect(self._langs)
        self.t_two.toggled.connect(self._langs)
        right.addWidget(lang_card)

        self.modes = ModeSelector([(k, MODE_GLYPHS[k], *MODE_TITLES[k]) for k in MODE_TITLES])
        self.modes.changed.connect(self.mode_changed)
        right.addWidget(self.modes)

        feed_card = GlassCard()
        fv = QVBoxLayout(feed_card)
        fv.setContentsMargins(18, 14, 14, 14)
        fv.setSpacing(10)
        fh = QHBoxLayout()
        fh.addWidget(section_label("Живой транскрипт"))
        fh.addStretch(1)
        self.b_overlay = IconButton("subtitles", "Плавающие субтитры", 32, 14, checkable=True)
        self.b_lock = IconButton("unlock", "Закрепить субтитры (клики проходят сквозь)", 32, 14,
                                 checkable=True, checked_glyph="lock")
        self.b_clear = IconButton("delete", "Очистить ленту", 32, 13)
        self.b_overlay.toggled.connect(self.overlay_toggled)
        self.b_lock.toggled.connect(self.lock_toggled)
        for b in (self.b_overlay, self.b_lock, self.b_clear):
            fh.addWidget(b)
        fv.addLayout(fh)
        self.feed = Feed()
        self.b_clear.clicked.connect(self.feed.clear)
        fv.addWidget(self.feed, 1)
        irow = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Напишите фразу — переведу на язык собеседника…")
        self.input.returnPressed.connect(self._manual)
        b_send = IconButton("send", "Перевести", 38, 14)
        b_send.clicked.connect(self._manual)
        irow.addWidget(self.input, 1)
        irow.addWidget(b_send)
        fv.addLayout(irow)
        right.addWidget(feed_card, 1)
        root.addLayout(right, 1)
        self.reload()

    # ── sync with settings
    def reload(self):
        fill_combo(self.cb_src, lang_items(True), self.s.source_lang)
        fill_combo(self.cb_dst, lang_items(), self.s.target_lang)
        self.t_auto.setCheckedSilent(self.s.auto_detect)
        self.t_two.setCheckedSilent(self.s.two_way)
        self.modes.set_mode(self.s.mode, animate=False)
        self.b_overlay.blockSignals(True)
        self.b_overlay.setChecked(self.s.overlay_visible)
        self.b_overlay.blockSignals(False)
        self.b_lock.blockSignals(True)
        self.b_lock.setChecked(self.s.overlay_locked)
        self.b_lock.blockSignals(False)
        self.update_backend_chip()

    def update_backend_chip(self, extra=""):
        names = {"local": "NLLB офлайн", "google": "Google", "claude": "Claude", "openai": "Локальная LLM"}
        self.chip_backend.set(names.get(self.s.backend, self.s.backend) + (f" · {extra}" if extra else ""),
                              T.accent2)

    def _langs(self, *_):
        self.s.source_lang = self.cb_src.currentData()
        self.s.target_lang = self.cb_dst.currentData()
        self.s.auto_detect = self.t_auto.isChecked()
        self.s.two_way = self.t_two.isChecked()
        self.langs_changed.emit()

    def _swap(self):
        src, dst = self.cb_src.currentData(), self.cb_dst.currentData()
        if src == L.AUTO:
            return
        self.cb_src.blockSignals(True)
        self.cb_dst.blockSignals(True)
        self.cb_src.setCurrentIndex(self.cb_src.findData(dst))
        self.cb_dst.setCurrentIndex(self.cb_dst.findData(src))
        self.cb_src.blockSignals(False)
        self.cb_dst.blockSignals(False)
        self._langs()

    def _manual(self):
        text = self.input.text().strip()
        if text:
            self.manual_translate.emit(text)
            self.input.clear()

    # ── live updates
    def set_running(self, on: bool):
        self.btn.blockSignals(True)
        self.btn.setChecked(on)
        self.btn.blockSignals(False)

    def set_state(self, st: str):
        self.orb.set_state(st)
        self.wave.set_state(st)
        t, sub = STATE_TEXT.get(st, (st, ""))
        self.state_title.setText(t)
        self.state_sub.setText(sub)

    def set_levels(self, mic, sys_):
        self.wave.push(mic, sys_)
        self.orb.set_level(max(mic, sys_))

    def show_source_switches(self):
        """State of the mic / system switches while translation is stopped."""
        for on, chip in ((self.s.capture_mic, self.chip_mic), (self.s.capture_system, self.chip_sys)):
            chip.set("Включён" if on else "Выключен", T.accent if on else T.faint)

    def set_sources(self, d: dict):
        for name, chip in (("mic", self.chip_mic), ("system", self.chip_sys)):
            info = d.get(name, {})
            if not info.get("enabled"):
                chip.set("Выключен", T.faint)
            elif info.get("connected"):
                chip.set(info.get("device") or "Подключён", T.ok, live=True)
            else:
                chip.set("Нет устройства", T.err)
                chip.setToolTip(info.get("error", ""))

    def set_latency(self, ms: int):
        col = T.ok if ms < 1200 else T.warn if ms < 2500 else T.err
        self.chip_latency.set(f"{ms} ms", col)

    def set_language(self, lang, prob):
        self.chip_lang.set(f"{L.name(lang)} · {int(prob * 100)}%", T.accent)

    def set_model(self, label, ready):
        self.chip_model.set(label, T.ok if ready else T.warn, live=not ready)


# ════════════════════════════════════════════════════════════════ HISTORY
class HistoryPage(QWidget):
    def __init__(self, history, parent=None):
        super().__init__(parent)
        self.h = history
        root = QHBoxLayout(self)
        root.setContentsMargins(22, 6, 22, 22)
        root.setSpacing(18)
        left = GlassCard()
        left.setFixedWidth(360)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(16, 16, 16, 16)
        lv.addWidget(section_label("Сессии"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по истории…")
        self._debounce = QTimer(self, singleShot=True, interval=250, timeout=self.refresh)
        self.search.textChanged.connect(lambda *_: self._debounce.start())
        lv.addWidget(self.search)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._open)
        lv.addWidget(self.list, 1)
        root.addWidget(left)

        right = GlassCard()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(22, 16, 16, 16)
        hh = QHBoxLayout()
        self.title = QLabel("Выберите сессию")
        self.title.setObjectName("h2")
        hh.addWidget(self.title)
        hh.addStretch(1)
        self.b_export = IconButton("save", "Экспорт в Markdown", 34, 14)
        self.b_delete = IconButton("delete", "Удалить сессию", 34, 14)
        self.b_export.clicked.connect(self._export)
        self.b_delete.clicked.connect(self._delete)
        hh.addWidget(self.b_export)
        hh.addWidget(self.b_delete)
        rv.addLayout(hh)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        rv.addWidget(self.view, 1)
        root.addWidget(right, 1)
        self.current = None

    def showEvent(self, e):
        self.refresh()

    def refresh(self):
        q = self.search.text().strip()
        self.list.blockSignals(True)
        self.list.clear()
        for sid, started, mode, n, preview in self.h.sessions(q):
            when = datetime.fromtimestamp(started).strftime("%d.%m %H:%M")
            it = QListWidgetItem(f"{when}  ·  {MODE_TITLES.get(mode, (mode,))[0]}  ·  {n} фраз\n{(preview or '')[:60]}")
            it.setData(Qt.UserRole, sid)
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.view.setHtml("<p style='color:#8B91A1'>История пуста. Начните перевод — фразы сохранятся здесь.</p>")
            self.title.setText("История")
            self.current = None

    def _open(self, item, _prev=None):
        if not item:
            return
        self.current = item.data(Qt.UserRole)
        rows = self.h.lines(self.current)
        self.title.setText(item.text().split("\n")[0])
        q = self.search.text().strip().lower()
        a, b = T.accent.name(), T.accent2.name()
        parts = []
        for ts, source, speaker, sl, dl, orig, tr, notes in rows:
            who = speaker or ("Вы" if source == "mic" else "Собеседник")
            col = a if source == "mic" else b
            hl = "background: rgba(255,255,255,0.08);" if q and (q in orig.lower() or q in tr.lower()) else ""
            parts.append(
                f"<div style='margin:0 0 14px 0; {hl}'>"
                f"<span style='color:{col}; font-weight:600; font-size:11px'>{html.escape(who.upper())}</span>"
                f"<span style='color:#555B6B; font-size:11px'>  {datetime.fromtimestamp(ts):%H:%M:%S} · {sl}→{dl}</span><br>"
                f"<span style='color:#8B91A1; font-size:13px'>{html.escape(orig)}</span><br>"
                f"<span style='color:#FFFFFF; font-size:16px; font-weight:600'>{html.escape(tr)}</span>"
                + (f"<br><span style='color:#C3A6FF; font-size:12px'>✦ {html.escape(notes)}</span>" if notes else "")
                + "</div>")
        self.view.setHtml("".join(parts))

    def _export(self):
        if self.current is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт", f"linguaflow_{self.current}.md", "Markdown (*.md)")
        if path:
            self.h.export_markdown(self.current, path)

    def _delete(self):
        if self.current is not None:
            self.h.delete_session(self.current)
            self.refresh()


# ════════════════════════════════════════════════════════════════ SETTINGS
class SettingsPage(QWidget):
    changed = Signal(str)
    test_voice = Signal()
    reset_overlay = Signal()
    check_updates = Signal()
    install_update = Signal()
    open_release = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self._sync: list = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 6, 12, 22)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        self.grid = QGridLayout(host)
        self.grid.setContentsMargins(0, 0, 10, 0)
        self.grid.setSpacing(16)
        scroll.setWidget(host)
        outer.addWidget(scroll)
        self._cards = 0
        self._build()

    # ── builders
    def _card(self, title, glyph_hint=""):
        card = GlassCard()
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 16, 20, 16)
        v.setSpacing(12)
        h = QLabel(title)
        h.setObjectName("h2")
        v.addWidget(h)
        self.grid.addWidget(card, self._cards // 2, self._cards % 2, Qt.AlignTop)
        self._cards += 1
        return v

    def _row(self, v, title, widget, hint=""):
        row = QHBoxLayout()
        lab = QVBoxLayout()
        lab.setSpacing(1)
        t = QLabel(title)
        lab.addWidget(t)
        if hint:
            hl = QLabel(hint)
            hl.setObjectName("muted")
            hl.setFont(font(11))
            hl.setWordWrap(True)
            lab.addWidget(hl)
        row.addLayout(lab, 1)
        row.addWidget(widget, 0, Qt.AlignRight | Qt.AlignVCenter)
        v.addLayout(row)

    def _emit(self, key):
        self.changed.emit(key)

    def toggle(self, v, key, title, hint=""):
        t = Toggle(getattr(self.s, key))
        t.toggled.connect(lambda on: (setattr(self.s, key, on), self._emit(key)))
        self._sync.append(lambda: t.setCheckedSilent(getattr(self.s, key)))
        self._row(v, title, t, hint)
        return t

    def combo(self, v, key, title, items, hint="", width=220):
        get_items = items if callable(items) else (lambda: items)
        cb = QComboBox()
        cb.setMinimumWidth(width)
        fill_combo(cb, get_items(), getattr(self.s, key))
        cb.currentIndexChanged.connect(lambda *_: (setattr(self.s, key, cb.currentData()), self._emit(key)))
        self._sync.append(lambda: fill_combo(cb, get_items(), getattr(self.s, key)))
        self._row(v, title, cb, hint)
        return cb

    def slider(self, v, key, title, lo, hi, scale=1.0, fmt="{}", hint=""):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setFixedWidth(170)
        val = QLabel()
        val.setFixedWidth(64)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        val.setObjectName("muted")
        to_int = lambda x: int(round(x / scale))
        sl.setValue(to_int(getattr(self.s, key)))
        val.setText(fmt.format(getattr(self.s, key)))

        def on(i):
            x = i * scale
            x = int(x) if scale == 1 else round(x, 3)
            setattr(self.s, key, x)
            val.setText(fmt.format(x))
            self._emit(key)
        sl.valueChanged.connect(on)

        def sync():
            sl.blockSignals(True)
            sl.setValue(to_int(getattr(self.s, key)))
            sl.blockSignals(False)
            val.setText(fmt.format(getattr(self.s, key)))
        self._sync.append(sync)
        h.addWidget(sl)
        h.addWidget(val)
        self._row(v, title, w, hint)
        return sl

    def line(self, v, key, title, hint="", password=False, width=240):
        e = QLineEdit(getattr(self.s, key))
        e.setMinimumWidth(width)
        if password:
            e.setEchoMode(QLineEdit.Password)
            e.setPlaceholderText("не задан")
        e.editingFinished.connect(lambda: (setattr(self.s, key, e.text().strip()), self._emit(key)))
        self._sync.append(lambda: e.setText(getattr(self.s, key)))
        self._row(v, title, e, hint)
        return e

    def keyseq(self, v, key, title):
        e = QKeySequenceEdit(QKeySequence(getattr(self.s, key)))
        try:
            e.setMaximumSequenceLength(1)
        except AttributeError:
            pass
        e.setMinimumWidth(170)
        e.editingFinished.connect(lambda: (setattr(self.s, key, e.keySequence().toString(QKeySequence.PortableText)),
                                           self._emit(key)))
        self._sync.append(lambda: e.setKeySequence(QKeySequence(getattr(self.s, key))))
        self._row(v, title, e)

    def button(self, v, text, cb, title="", hint=""):
        b = QPushButton(text)
        b.setObjectName("flat")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(cb)
        self._row(v, title, b, hint)
        return b

    def reload(self):
        for f in self._sync:
            f()

    # ── content
    def _build(self):
        from ..core.audio_capture import list_devices
        self._devices = list_devices()

        v = self._card("Языки")
        self.combo(v, "source_lang", "Язык собеседника", lang_items(True))
        self.combo(v, "target_lang", "Мой язык (перевод)", lang_items())
        self.toggle(v, "auto_detect", "Автоопределение языка", "Whisper определяет язык каждой фразы")
        self.toggle(v, "two_way", "Двусторонний перевод", "Ваша речь → на язык собеседника, его речь → на ваш")

        v = self._card("Перевод и AI")
        self.combo(v, "backend", "Движок перевода", [
            ("NLLB-200 · офлайн, GPU", "local"), ("Google (онлайн)", "google"),
            ("Claude · контекст и сленг", "claude"), ("Локальная LLM (Ollama / LM Studio)", "openai")],
            "При сбое автоматически используется следующий доступный движок")
        self.combo(v, "claude_model", "Модель Claude", [
            ("Claude Opus 5.5 — лучшее качество", "claude-opus-5-5"),
            ("Claude Sonnet 5.5 — быстрее", "claude-sonnet-5-5"),
            ("Claude Haiku 5.5 — минимальная задержка", "claude-haiku-5-5")])
        self.line(v, "claude_api_key", "Ключ Anthropic API", "Пусто = ANTHROPIC_API_KEY из окружения", password=True)
        self.line(v, "openai_base_url", "Адрес LLM-сервера", "OpenAI-совместимый /v1")
        self.line(v, "openai_model", "Модель LLM")
        self.slider(v, "context_size", "Контекст разговора", 0, 12, 1, "{} фраз", "Сколько прошлых фраз видит AI")
        self.toggle(v, "explain_slang", "Пояснять сленг и идиомы", "Только для Claude / LLM")
        self.toggle(v, "fix_grammar", "Исправлять грамматику моей речи", "Подсказка «Правильнее: …» под фразой")

        v = self._card("Аудио")
        self.toggle(v, "capture_mic", "Микрофон")
        self.combo(v, "mic_device", "Устройство микрофона",
                   [("По умолчанию", "")] + [(n, n) for n in self._devices["inputs"]], width=240)
        self.toggle(v, "capture_system", "Системный звук (WASAPI)", "Видео, игры, Discord, Zoom")
        self.toggle(v, "mic_duplex_guard", "Не слушать микрофон, пока говорит собеседник",
                    "Защита от эха из колонок. В наушниках можно выключить")
        self.combo(v, "output_device", "Источник системного звука",
                   [("По умолчанию", "")] + [(n, n) for n in self._devices["outputs"]], width=240)
        self.slider(v, "vad_sensitivity", "Чувствительность", 0, 100, 0.01, "{:.0%}",
                    "Выше — ловит тихую речь, ниже — игнорирует шум")
        self.slider(v, "silence_ms", "Пауза конца фразы", 250, 1500, 1, "{} ms", "Меньше — быстрее, больше — целее фразы")
        self.slider(v, "max_phrase_s", "Макс. длина фразы", 4, 20, 1, "{} с")

        v = self._card("Распознавание речи")
        self.combo(v, "asr_model", "Модель Whisper", [
            ("tiny — мгновенно, базовое качество", "tiny"), ("base — быстро", "base"),
            ("small — баланс (рекомендуется)", "small"), ("medium — точнее", "medium"),
            ("large-v3-turbo — максимум на GPU", "large-v3-turbo"), ("large-v3 — максимум, медленно", "large-v3")],
            "Модель скачивается при первом использовании", width=260)
        self.combo(v, "asr_device", "Вычисления", [("Авто (GPU → CPU)", "auto"), ("GPU (CUDA)", "cuda"), ("CPU", "cpu")])
        self.toggle(v, "live_partials", "Живой предпросмотр", "Показывает речь ещё до конца фразы")
        self.slider(v, "beam_size", "Точность декодирования", 1, 5, 1, "beam {}", "Выше — точнее, но медленнее")
        self.toggle(v, "diarization", "Различать собеседников", "Метки «Спикер 1/2/3» по тембру голоса")

        v = self._card("Плавающие субтитры")
        self.toggle(v, "overlay_visible", "Показывать субтитры")
        self.toggle(v, "overlay_locked", "Закрепить (сквозные клики)", "Мышь и клавиатура проходят в игру")
        self.toggle(v, "overlay_show_original", "Показывать оригинал")
        self.toggle(v, "overlay_compact", "Компактный вид", "Для игр: меньше отступов, без подписей")
        self.slider(v, "overlay_font", "Размер текста", 14, 64, 1, "{} px")
        self.slider(v, "overlay_opacity", "Прозрачность фона", 0, 100, 0.01, "{:.0%}")
        self.slider(v, "overlay_width", "Ширина", 400, 2400, 1, "{} px")
        self.slider(v, "overlay_max_lines", "Строк на экране", 1, 5, 1, "{}")
        self.button(v, "Сбросить позицию", self.reset_overlay.emit, "Положение", "Вернуть субтитры вниз по центру")

        v = self._card("Озвучка перевода")
        self.toggle(v, "tts_enabled", "Озвучивать перевод", "Microsoft Edge Neural voices")
        self.combo(v, "tts_scope", "Что озвучивать", [("Речь собеседника", "theirs"), ("Мою речь", "mine"), ("Всё", "all")])
        self.combo(v, "tts_voice", "Голос", self._voice_items, width=240)
        self.slider(v, "tts_rate", "Скорость", -50, 100, 1, "{:+d}%")
        self.slider(v, "tts_volume", "Громкость", 0, 100, 1, "{}%")
        self.toggle(v, "mute_during_tts", "Защита от эха", "Не слушать звук, пока звучит озвучка")
        self.button(v, "▶  Проверить голос", self.test_voice.emit)

        v = self._card("Внешний вид")
        sw = QWidget()
        sh = QHBoxLayout(sw)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(8)
        for name, a, b in ACCENT_PRESETS:
            btn = QPushButton()
            btn.setFixedSize(30, 30)
            btn.setToolTip(name)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(f"border-radius: 15px; border: 2px solid rgba(255,255,255,40);"
                              f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {a}, stop:1 {b});")
            btn.clicked.connect(lambda _=False, a=a, b=b: self._set_accent(a, b))
            sh.addWidget(btn)
        self._row(v, "Акцентные цвета", sw)
        self.button(v, "Свой цвет…", self._custom_accent, "Пользовательский акцент")
        self.toggle(v, "animations", "Анимации", "Отключите на слабом ПК")
        self.slider(v, "window_opacity", "Непрозрачность окна", 70, 100, 0.01, "{:.0%}")
        self.toggle(v, "history_enabled", "Сохранять историю разговоров")

        v = self._card("Обновления")
        self.l_version = QLabel(f"Установлена версия {APP_VERSION}")
        v.addWidget(self.l_version)
        self.l_update = QLabel("Обновления ещё не проверялись")
        self.l_update.setObjectName("muted")
        self.l_update.setWordWrap(True)
        v.addWidget(self.l_update)
        self.update_bar = QProgressBar()
        self.update_bar.setRange(0, 1000)
        self.update_bar.setTextVisible(False)
        self.update_bar.setFixedHeight(6)
        self.update_bar.setStyleSheet(
            "QProgressBar{background:rgba(255,255,255,20);border:none;border-radius:3px;}"
            f"QProgressBar::chunk{{border-radius:3px;background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 {T.accent.name()},stop:1 {T.accent2.name()});}}")
        self.update_bar.hide()
        v.addWidget(self.update_bar)
        brow = QHBoxLayout()
        self.b_check = QPushButton("Проверить обновления")
        self.b_install = QPushButton("Обновить")
        self.b_notes = QPushButton("Что нового")
        for b in (self.b_check, self.b_install, self.b_notes):
            b.setObjectName("flat")
            b.setCursor(Qt.PointingHandCursor)
            brow.addWidget(b)
        brow.addStretch(1)
        self.b_install.hide()
        self.b_check.clicked.connect(lambda: (self.set_update_status("Проверяю…"), self.check_updates.emit()))
        self.b_install.clicked.connect(self.install_update.emit)
        self.b_notes.clicked.connect(self.open_release.emit)
        v.addLayout(brow)
        self.toggle(v, "auto_update", "Проверять автоматически", "При запуске и каждые 6 часов")

        v = self._card("Горячие клавиши")
        hint = QLabel("Работают глобально, в том числе поверх игр в оконном режиме без рамки.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.keyseq(v, "hk_toggle", "Старт / стоп перевода")
        self.keyseq(v, "hk_overlay", "Показать / скрыть субтитры")
        self.keyseq(v, "hk_lock", "Закрепить / открепить субтитры")
        self.keyseq(v, "hk_mode", "Следующий режим")
        self.keyseq(v, "hk_explain", "Объяснить последнюю фразу")
        self.grid.setRowStretch(self.grid.rowCount(), 1)

    # ── updates ──
    def set_update_status(self, text: str, kind: str = "muted"):
        color = {"ok": T.ok, "warn": T.warn, "error": T.err}.get(kind, T.muted)
        self.l_update.setStyleSheet(f"color: {color.name()};")
        self.l_update.setText(text)

    def set_update_available(self, info: dict, can_install: bool):
        notes = info.get("notes", "").replace("\r", "")
        first = next((ln.strip(" -*#") for ln in notes.split("\n") if ln.strip(" -*#")), "")
        self.set_update_status(f"Доступна версия {info['version']}" + (f": {first[:140]}" if first else ""), "ok")
        self.b_install.setText(f"Обновить до {info['version']}" if can_install else "Скачать с GitHub")
        self.b_install.show()

    def set_update_progress(self, p: float | None):
        if p is None:
            self.update_bar.hide()
            self.b_install.setEnabled(True)
            return
        self.update_bar.show()
        self.update_bar.setValue(int(p * 1000))
        self.b_install.setEnabled(False)
        self.set_update_status(f"Скачиваю обновление… {int(p * 100)}%")

    def _voice_items(self):
        langs = [self.s.target_lang] + ([self.s.source_lang] if self.s.source_lang not in (L.AUTO, self.s.target_lang) else [])
        items = [("Авто (по языку)", "")]
        for lg in langs:
            items += [(v_, v_) for v_ in L.voices_for(lg)]
        return items

    def _set_accent(self, a, b):
        self.s.accent, self.s.accent2 = a, b
        self._emit("accent")

    def _custom_accent(self):
        c = QColorDialog.getColor(QColor(self.s.accent), self, "Основной акцент")
        if not c.isValid():
            return
        c2 = QColorDialog.getColor(QColor(self.s.accent2), self, "Второй акцент")
        self._set_accent(c.name(), (c2 if c2.isValid() else c).name())
