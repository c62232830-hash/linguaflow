"""Palette, fonts, icon glyphs and the global stylesheet."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase


class _Theme:
    bg = QColor("#06070A")
    bg2 = QColor("#0D0F14")
    graphite = QColor("#15181F")
    glass = QColor(255, 255, 255, 12)
    glass_hi = QColor(255, 255, 255, 22)
    border = QColor(255, 255, 255, 26)
    text = QColor("#F3F5F9")
    muted = QColor("#8B91A1")
    faint = QColor("#555B6B")
    ok = QColor("#3BE0A0")
    warn = QColor("#FFC14D")
    err = QColor("#FF5C7A")
    accent = QColor("#3DA9FF")
    accent2 = QColor("#9B5CFF")
    animations = True
    font_family = "Segoe UI"
    icon_family = "Segoe MDL2 Assets"

    def set_accents(self, a: str, b: str):
        self.accent, self.accent2 = QColor(a), QColor(b)

    def a(self, color: QColor, alpha: int) -> QColor:
        c = QColor(color)
        c.setAlpha(max(0, min(255, int(alpha))))
        return c


T = _Theme()

ACCENT_PRESETS = [
    ("Electric", "#3DA9FF", "#9B5CFF"),
    ("Aurora", "#2EF2C8", "#4D7CFF"),
    ("Neon Rose", "#FF4FD8", "#7A5CFF"),
    ("Solar", "#FFB347", "#FF5C7A"),
    ("Ice", "#A8E6FF", "#6C8CFF"),
    ("Mono", "#E8ECF4", "#8B91A1"),
]

# Segoe Fluent Icons (Win 11) / Segoe MDL2 Assets (Win 10) share these code points.
ICONS = {
    "mic": "", "speaker": "", "settings": "", "history": "",
    "live": "", "play": "", "stop": "", "swap": "", "lock": "",
    "unlock": "", "close": "", "min": "", "copy": "", "help": "",
    "game": "", "chat": "", "people": "", "video": "", "subtitles": "",
    "send": "", "delete": "", "save": "", "search": "", "eye": "",
    "hide": "", "plus": "", "minus": "", "clock": "", "globe": "",
    "sparkle": "", "volume": "", "refresh": "", "keyboard": "",
}


def init_fonts():
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI"):
        if f in fams:
            T.font_family = f
            break
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            T.icon_family = f
            break


def font(size: float, weight: QFont.Weight = QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
    f = QFont(T.font_family)
    f.setPixelSize(max(6, int(size)))
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def icon_font(size: float) -> QFont:
    f = QFont(T.icon_family)
    f.setPixelSize(int(size))
    return f


def stylesheet() -> str:
    a, b = T.accent.name(), T.accent2.name()
    return f"""
    * {{ font-family: "{T.font_family}"; color: #F3F5F9; outline: none; }}
    QWidget {{ background: transparent; font-size: 13px; }}
    QToolTip {{ background: #15181F; color: #F3F5F9; border: 1px solid rgba(255,255,255,40);
               padding: 6px 8px; border-radius: 8px; }}
    QLabel#muted {{ color: #8B91A1; }}
    QLabel#section {{ color: #8B91A1; font-size: 11px; font-weight: 600; letter-spacing: 1.6px; }}
    QLabel#h1 {{ font-size: 22px; font-weight: 600; }}
    QLabel#h2 {{ font-size: 15px; font-weight: 600; }}

    QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {{
        background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,24);
        border-radius: 10px; padding: 7px 12px; min-height: 20px; selection-background-color: {a};
    }}
    QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border-color: rgba(255,255,255,48); }}
    QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border-color: {a}; background: rgba(255,255,255,14); }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox::down-arrow {{ image: none; width: 0; }}
    QComboBox QAbstractItemView {{
        background: #12151B; border: 1px solid rgba(255,255,255,30); border-radius: 10px;
        padding: 6px; selection-background-color: rgba(255,255,255,18); selection-color: #fff;
    }}
    QComboBox#pill {{ border-radius: 16px; padding: 8px 16px; font-size: 15px; font-weight: 600;
                     background: rgba(255,255,255,8); }}

    QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,22); border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {a}, stop:1 {b});
                                   border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 16px; height: 16px; margin: -6px 0; border-radius: 8px;
                                 background: #F3F5F9; border: 3px solid {a}; }}

    QScrollArea {{ border: none; }}
    QScrollBar:vertical {{ width: 8px; background: transparent; margin: 4px 2px; }}
    QScrollBar::handle:vertical {{ background: rgba(255,255,255,30); border-radius: 3px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,60); }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
    QScrollBar:horizontal {{ height: 0; }}

    QListWidget {{ background: transparent; border: none; }}
    QListWidget::item {{ padding: 10px 12px; border-radius: 10px; margin: 2px 0; }}
    QListWidget::item:hover {{ background: rgba(255,255,255,10); }}
    QListWidget::item:selected {{ background: rgba(255,255,255,18); color: #fff; }}
    QTextBrowser {{ background: transparent; border: none; }}

    QPushButton#flat {{ background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,22);
                       border-radius: 10px; padding: 8px 14px; }}
    QPushButton#flat:hover {{ background: rgba(255,255,255,18); }}
    QPushButton#flat:pressed {{ background: rgba(255,255,255,8); }}
    QMenu {{ background: #12151B; border: 1px solid rgba(255,255,255,30); border-radius: 10px; padding: 6px; }}
    QMenu::item {{ padding: 8px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: rgba(255,255,255,16); }}
    """
