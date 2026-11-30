"""LinguaFlow — real-time AI translator for Windows.

Run:  python main.py      (see README.md)
"""
from __future__ import annotations

import logging
import os
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
import traceback
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app.config import APP_DIR, APP_NAME, HISTORY_PATH, Settings
from app.core.history import History
from app.core.hotkeys import HotkeyManager
from app.core.pipeline import Pipeline
from app.core.tts import TTSPlayer
from app.core.updater import Updater
from app.ui import win32
from app.ui.main_window import MainWindow
from app.ui.overlay import SubtitleOverlay
from app.ui.theme import T, init_fonts, stylesheet
from app.ui.widgets import LogoMark


def setup_logging():
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(APP_DIR / "linguaflow.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    handlers = [fh]
    if sys.stderr is not None:            # pythonw has no console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        handlers.append(sh)
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    for noisy in ("httpx", "httpx2", "httpcore", "faster_whisper", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        mark = LogoMark(size)
        mark.setAttribute(Qt.WA_TranslucentBackground)
        mark.render(pm)
        icon.addPixmap(pm)
    return icon


def make_tray(app, win, icon):
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("LinguaFlow — Live Translation AI")
    menu = QMenu()
    acts = [
        ("Открыть LinguaFlow", lambda: (win.showNormal(), win.activateWindow())),
        ("Старт / стоп перевода", win.toggle),
        ("Показать / скрыть субтитры", lambda: win.set_overlay_visible(not win.overlay.isVisible())),
        ("Закрепить / открепить субтитры", lambda: win.overlay.set_locked(not win.s.overlay_locked)),
        (None, None),
        ("Выход", win.close),
    ]
    for text, fn in acts:
        if text is None:
            menu.addSeparator()
            continue
        a = QAction(text, menu)
        a.triggered.connect(fn)
        menu.addAction(a)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: (win.showNormal(), win.activateWindow())
                           if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    tray._menu = menu
    return tray


def main():
    setup_logging()
    log = logging.getLogger("linguaflow")
    win32.set_app_id("LinguaFlow.LiveTranslationAI")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")

    init_fonts()
    s = Settings.load()
    T.set_accents(s.accent, s.accent2)
    T.animations = s.animations
    app.setStyleSheet(stylesheet())
    icon = app_icon()
    app.setWindowIcon(icon)

    history = History(HISTORY_PATH)
    tts = TTSPlayer(s)
    pipeline = Pipeline(s, history)
    overlay = SubtitleOverlay(s)
    win = MainWindow(s, pipeline, history, tts, overlay)

    def excepthook(et, ev, tb):  # never crash the UI on a stray error
        log.error("unhandled: %s", "".join(traceback.format_exception(et, ev, tb)))
        try:
            win.toast.show_msg(f"Ошибка: {ev}", "error")
        except Exception:
            pass
    sys.excepthook = excepthook

    win.show()
    if s.overlay_visible:
        overlay.show()
    win.attach_hotkeys(HotkeyManager(app, int(win.winId())))
    win._tray = make_tray(app, win, icon)
    pipeline.preload()                      # load Whisper in the background right away
    updater = Updater(s)
    win.attach_updater(updater)
    updater.start()                         # checks GitHub releases 6 s after start, then every 6 h
    QTimer.singleShot(1500, lambda: win.live.update_backend_chip(pipeline.translator.status()))
    log.info("LinguaFlow started")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
