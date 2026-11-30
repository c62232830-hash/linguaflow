"""Win32 window tweaks for the overlay (no-ops on other platforms)."""
from __future__ import annotations

import sys

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000
    WS_EX_TOPMOST = 0x00000008
    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_FLAGS = 0x0002 | 0x0001 | 0x0010 | 0x0200  # NOMOVE | NOSIZE | NOACTIVATE | NOOWNERZORDER

    _get = user32.GetWindowLongPtrW
    _get.restype = ctypes.c_ssize_t
    _get.argtypes = [wintypes.HWND, ctypes.c_int]
    _set = user32.SetWindowLongPtrW
    _set.restype = ctypes.c_ssize_t
    _set.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]

    def _hwnd(widget) -> wintypes.HWND:
        return wintypes.HWND(int(widget.winId()))

    def set_overlay_styles(widget):
        """Never steal focus from the game, no taskbar button."""
        h = _hwnd(widget)
        ex = _get(h, GWL_EXSTYLE)
        _set(h, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST)

    def set_click_through(widget, enabled: bool):
        h = _hwnd(widget)
        ex = _get(h, GWL_EXSTYLE)
        ex = (ex | WS_EX_TRANSPARENT | WS_EX_LAYERED) if enabled else (ex & ~WS_EX_TRANSPARENT)
        _set(h, GWL_EXSTYLE, ex)

    def bring_topmost(widget):
        user32.SetWindowPos(_hwnd(widget), HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)

    def set_app_id(app_id: str):
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception:
            pass
else:  # pragma: no cover
    def set_overlay_styles(widget): ...
    def set_click_through(widget, enabled): ...
    def bring_topmost(widget): ...
    def set_app_id(app_id): ...
