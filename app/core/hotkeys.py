"""System-wide hotkeys via Win32 RegisterHotKey (works over games, no admin)."""
from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32
WM_HOTKEY = 0x0312
MODS = {"ctrl": 0x2, "control": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8, "meta": 0x8}
MOD_NOREPEAT = 0x4000
SPECIAL = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
           "insert": 0x2D, "ins": 0x2D, "del": 0x2E, "delete": 0x2E, "home": 0x24, "end": 0x23,
           "pgup": 0x21, "pgdown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
           "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE,
           ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC}


def parse(seq: str) -> tuple[int, int] | None:
    parts = [p.strip().lower() for p in seq.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mods, vk = 0, None
    for p in parts:
        if p in MODS:
            mods |= MODS[p]
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
            vk = 0x6F + int(p[1:])
        elif p.startswith("num") and p[3:].isdigit():
            vk = 0x60 + int(p[3:])
        elif p in SPECIAL:
            vk = SPECIAL[p]
    return (mods, vk) if vk is not None else None


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.owner._fire(int(msg.wParam))
                return True, 0
        return False, 0


class HotkeyManager(QObject):
    triggered = Signal(str)          # action name
    failed = Signal(str, str)        # action, sequence

    def __init__(self, app, hwnd: int):
        super().__init__()
        self.hwnd = hwnd
        self._ids: dict[int, str] = {}
        self._filter = _Filter(self)
        app.installNativeEventFilter(self._filter)
        # Qt keeps only a raw pointer to the filter: pin it to the app's lifetime.
        if not hasattr(app, "_lf_filters"):
            app._lf_filters = []
        app._lf_filters.append((self._filter, self))

    def _fire(self, hk_id: int):
        action = self._ids.get(hk_id)
        if action:
            self.triggered.emit(action)

    def unregister_all(self):
        for hk_id in list(self._ids):
            user32.UnregisterHotKey(wintypes.HWND(self.hwnd), hk_id)
        self._ids.clear()

    def register(self, mapping: dict[str, str]):
        """mapping: action -> 'Ctrl+Alt+T'"""
        self.unregister_all()
        for i, (action, seq) in enumerate(mapping.items(), start=1):
            parsed = parse(seq or "")
            if not parsed:
                continue
            mods, vk = parsed
            if user32.RegisterHotKey(wintypes.HWND(self.hwnd), i, mods | MOD_NOREPEAT, vk):
                self._ids[i] = action
            else:
                log.warning("hotkey %s busy: %s", action, seq)
                self.failed.emit(action, seq)
