"""Floating subtitles: frameless, always-on-top, click-through when locked.

Everything is painted manually (no child labels) so fades and slides cost
a single repaint, and the timer stops completely when nothing animates.
Fully transparent pixels of a layered window don't take mouse input, so even
unlocked the overlay only "exists" where the subtitle card is drawn.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import win32
from .theme import ICONS, T, font, icon_font
from .widgets import W600, flags

HOLD_S = 7.0          # line stays this long after the last update
FADE_S = 0.45


class _Line:
    __slots__ = ("id", "source", "speaker", "orig", "tr", "born", "tr_born", "dead_at", "hold")

    def __init__(self, uid, source, speaker, orig):
        self.id, self.source, self.speaker, self.orig = uid, source, speaker, orig
        self.tr = ""
        self.born = time.monotonic()
        self.tr_born = 0.0
        self.dead_at = 0.0
        self.hold = HOLD_S


class SubtitleOverlay(QWidget):
    geometry_changed = Signal()
    lock_changed = Signal(bool)
    closed = Signal()

    def __init__(self, settings):
        super().__init__(None)
        self.s = settings
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setWindowTitle("LinguaFlow Subtitles")
        self.lines: list[_Line] = []
        self.partials: dict[str, tuple[str, float]] = {}
        self.hovered = False
        self._drag: QPoint | None = None
        self._resize: tuple[int, int, int] | None = None
        self._card = QRectF()
        self._btns: dict[str, QRectF] = {}
        self._bg_alpha = 0.0
        self._t = time.monotonic()
        self.timer = QTimer(self, timeout=self._tick)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(16)
        self.top_timer = QTimer(self, timeout=lambda: win32.bring_topmost(self) if self.isVisible() else None)
        self.top_timer.start(1500)      # borderless games love to steal TOPMOST
        self._save_timer = QTimer(self, singleShot=True, timeout=self.geometry_changed.emit)
        self.apply_settings()
        QGuiApplication.instance().screenRemoved.connect(lambda *_: self._clamp_to_screens())
        QGuiApplication.instance().screenAdded.connect(lambda *_: self._clamp_to_screens())

    # ───────────────────────────────────────────── settings / geometry
    def apply_settings(self):
        s = self.s
        h = self._window_height()
        w = max(360, int(s.overlay_width))
        if s.overlay_x < 0 or s.overlay_y < 0:
            scr = QGuiApplication.primaryScreen().availableGeometry()
            x, y = scr.center().x() - w // 2, scr.bottom() - h - 60
        else:
            x, y = s.overlay_x, s.overlay_y
        self.setGeometry(x, y, w, h)
        self._clamp_to_screens()
        self.set_locked(s.overlay_locked, emit=False)
        self._kick()

    def _window_height(self) -> int:
        f = self.s.overlay_font
        per = f * (1.35 * 2 + (0.95 if self.s.overlay_show_original else 0) + 0.9)
        return int(per * max(1, self.s.overlay_max_lines) + 110)

    def _clamp_to_screens(self):
        """Keep the overlay reachable when monitors change (multi-monitor)."""
        g = self.frameGeometry()
        centre = g.center()
        screens = QGuiApplication.screens()
        if any(sc.availableGeometry().contains(centre) for sc in screens):
            return
        scr = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(scr.center().x() - g.width() // 2, scr.bottom() - g.height() - 60)
        self._remember_geometry()

    def _remember_geometry(self):
        g = self.geometry()
        self.s.overlay_x, self.s.overlay_y, self.s.overlay_width = g.x(), g.y(), g.width()
        scr = self.screen()
        self.s.overlay_screen = scr.name() if scr else ""
        self._save_timer.start(400)

    def reset_position(self):
        self.s.overlay_x = self.s.overlay_y = -1
        self.apply_settings()
        self._remember_geometry()

    def showEvent(self, e):
        win32.set_overlay_styles(self)
        win32.set_click_through(self, self.s.overlay_locked)
        win32.bring_topmost(self)
        self._kick()

    def set_locked(self, locked: bool, emit=True):
        self.s.overlay_locked = locked
        if self.isVisible():
            win32.set_click_through(self, locked)
        self.hovered = False
        self._kick()
        if emit:
            self.lock_changed.emit(locked)

    # ───────────────────────────────────────────── content API
    def on_recognized(self, uid, source, speaker, text, lang):
        self.partials.pop(source, None)
        ln = _Line(uid, source, speaker, text)
        self.lines.append(ln)
        self._trim()
        self._kick()

    def on_translated(self, t):
        for ln in self.lines:
            if ln.id == t.utt_id:
                ln.tr = t.translated
                ln.tr_born = time.monotonic()
                ln.born = ln.tr_born              # restart hold timer
                break
        else:
            ln = _Line(t.utt_id, t.source, t.speaker, t.original)
            ln.tr, ln.tr_born = t.translated, time.monotonic()
            self.lines.append(ln)
            self._trim()
        self._kick()

    def show_note(self, title: str, text: str):
        """Explanation / system note shown as a subtitle block."""
        ln = _Line(-int(time.monotonic() * 1000), "note", "", title)
        ln.tr, ln.tr_born = text, time.monotonic()
        ln.hold = 16.0                      # notes stay longer
        self.lines = [x for x in self.lines if x.source != "note"]
        self.lines.append(ln)
        self._trim()
        self._kick()

    def on_partial(self, source, text):
        if text:
            self.partials[source] = (text, time.monotonic())
        else:
            self.partials.pop(source, None)
        self._kick()

    def clear(self):
        self.lines.clear()
        self.partials.clear()
        self._kick()

    def _trim(self):
        alive = [ln for ln in self.lines if not ln.dead_at]
        extra = len(alive) - max(1, self.s.overlay_max_lines)
        now = time.monotonic()
        for ln in alive[:max(0, extra)]:
            ln.dead_at = now

    # ───────────────────────────────────────────── animation
    def _kick(self):
        if not self.timer.isActive():
            self._t = time.monotonic()
            self.timer.start()
        self.update()

    def _tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._t)
        self._t = now
        for ln in self.lines:
            if not ln.dead_at and now - ln.born > ln.hold:
                ln.dead_at = now
        self.lines = [ln for ln in self.lines if not ln.dead_at or now - ln.dead_at < FADE_S]
        for k, (_, ts) in list(self.partials.items()):
            if now - ts > 4.0:
                self.partials.pop(k)
        has_content = bool(self.lines or self.partials)
        # locked + nothing to say = fully invisible; unlocked always shows the card
        target_bg = 1.0 if (has_content or not self.s.overlay_locked) else 0.0
        k = 1 - pow(0.001, dt / 0.35) if T.animations else 1
        self._bg_alpha += (target_bg - self._bg_alpha) * k
        self.update()
        animating = any(now - ln.tr_born < FADE_S + 0.1 or now - ln.born < FADE_S + 0.1 or ln.dead_at
                        for ln in self.lines) or abs(self._bg_alpha - target_bg) > 0.01 or self.partials
        if not animating and not self.lines:
            self.timer.stop()
        elif not animating:
            self.timer.setInterval(200)           # only waiting for hold timeouts
        else:
            self.timer.setInterval(16)

    # ───────────────────────────────────────────── painting
    def _layout_blocks(self, width):
        s = self.s
        fs = s.overlay_font * (0.86 if s.overlay_compact else 1.0)
        f_tr = font(fs, W600)
        f_or = font(fs * 0.62)
        f_lb = font(max(9, fs * 0.38), W600, 2.0)
        fm_tr, fm_or = QFontMetrics(f_tr), QFontMetrics(f_or)
        wrap = flags(Qt.TextWordWrap, Qt.AlignHCenter)
        blocks = []
        now = time.monotonic()
        for ln in self.lines:
            orig_h = 0
            if s.overlay_show_original and ln.orig:
                orig_h = fm_or.boundingRect(QRect(0, 0, int(width), 10000), wrap, ln.orig).height()
            text = ln.tr or "…"
            tr_h = fm_tr.boundingRect(QRect(0, 0, int(width), 10000), wrap, text).height()
            alpha_in = min(1.0, (now - ln.born) / FADE_S) if T.animations else 1.0
            alpha_out = 1.0 - min(1.0, (now - ln.dead_at) / FADE_S) if ln.dead_at else 1.0
            tr_a = min(1.0, (now - ln.tr_born) / FADE_S) if ln.tr else 0.35
            blocks.append(dict(ln=ln, orig_h=orig_h, tr_h=tr_h, a=min(alpha_in, alpha_out), tr_a=tr_a,
                               text=text))
        for src, (text, _) in self.partials.items():
            if not any(not b["ln"].tr and b["ln"].source == src for b in blocks):
                h = fm_or.boundingRect(QRect(0, 0, int(width), 10000), wrap, text + " ▍").height()
                blocks.append(dict(partial=True, text=text, h=h, a=0.9, source=src))
        return blocks, f_tr, f_or, f_lb, wrap

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        s = self.s
        pad_x, pad_y = (22, 12) if s.overlay_compact else (30, 18)
        W = self.width()
        inner_w = W - pad_x * 2 - 8
        blocks, f_tr, f_or, f_lb, wrap = self._layout_blocks(inner_w)
        gap = 10 if s.overlay_compact else 14
        show_labels = s.overlay_show_original and not s.overlay_compact
        lb_h = QFontMetrics(f_lb).height() + 2 if show_labels else 0

        content_h = 0
        for b in blocks:
            if b.get("partial"):
                b["h_total"] = b["h"]
            else:
                oh = (b["orig_h"] + lb_h + 4) if b["orig_h"] else 0
                b["h_total"] = oh + lb_h + b["tr_h"]
            content_h += b["h_total"]
        content_h += gap * max(0, len(blocks) - 1)
        if not blocks:
            content_h = 40

        card_h = min(self.height() - 8, content_h + pad_y * 2)
        card = QRectF(4, self.height() - card_h - 4, W - 8, card_h)
        self._card = card
        bg_a = self._bg_alpha
        if bg_a < 0.01 and not blocks:
            return
        # card background
        rad = 18 if s.overlay_compact else 22
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(8, 10, 14, int(255 * s.overlay_opacity * bg_a)))
        p.drawRoundedRect(card, rad, rad)
        edge = QLinearGradient(card.topLeft(), card.topRight())
        edge.setColorAt(0, T.a(T.accent, 0))
        edge.setColorAt(0.5, T.a(T.accent, 150 * bg_a))
        edge.setColorAt(1, T.a(T.accent2, 0))
        p.setPen(QPen(edge, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)

        unlocked = not s.overlay_locked
        if not blocks and unlocked:
            p.setFont(font(13))
            p.setPen(T.a(T.muted, 220 * bg_a))
            p.drawText(card, Qt.AlignCenter, "Субтитры появятся здесь  ·  перетащите, чтобы переместить")

        # text, bottom-up so the newest line sits at the bottom
        y = card.bottom() - pad_y
        x = card.left() + pad_x
        for b in reversed(blocks):
            top = y - b["h_total"]
            a = b["a"]
            if b.get("partial"):
                p.setFont(f_or)
                p.setPen(T.a(T.muted, 200 * a))
                dots = "▍" if int(time.monotonic() * 2.5) % 2 else " "
                p.drawText(QRectF(x, top, inner_w, b["h"] + 4), wrap, b["text"] + " " + dots)
            else:
                ln = b["ln"]
                cy = top
                if b["orig_h"]:
                    if show_labels:
                        self._label(p, f_lb, x, cy, inner_w, "ORIGINAL" + (f" · {ln.speaker.upper()}" if ln.speaker else ""),
                                    T.a(T.muted, 170 * a))
                        cy += lb_h
                    p.setFont(f_or)
                    p.setPen(QColor(200, 205, 218, int(185 * a)))
                    p.drawText(QRectF(x, cy, inner_w, b["orig_h"] + 2), wrap, ln.orig)
                    cy += b["orig_h"] + 4
                if show_labels:
                    self._label(p, f_lb, x, cy, inner_w, "TRANSLATION", T.a(T.accent, 230 * a))
                    cy += lb_h
                rect = QRectF(x, cy, inner_w, b["tr_h"] + 2)
                p.setFont(f_tr)
                ta = a * (0.4 + 0.6 * b["tr_a"]) if ln.tr else a * 0.4
                p.setPen(QColor(0, 0, 0, int(160 * ta)))                 # legibility shadow
                p.drawText(rect.translated(0, 2), wrap, b["text"])
                p.setPen(QColor(255, 255, 255, int(255 * ta)))
                p.drawText(rect, wrap, b["text"])
            y = top - gap

        # hover toolbar (unlocked only)
        self._btns = {}
        if unlocked and self.hovered:
            names = [("lock", "Закрепить (сквозные клики)"), ("eye" if not s.overlay_show_original else "hide", ""),
                     ("minus", ""), ("plus", ""), ("close", "")]
            bx = card.right() - 12 - 30 * len(names)
            by = card.top() + 8
            for name, _ in names:
                r = QRectF(bx, by, 26, 26)
                self._btns[name] = r
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 30))
                p.drawRoundedRect(r, 8, 8)
                p.setFont(icon_font(11))
                p.setPen(QColor(255, 255, 255, 220))
                p.drawText(r, Qt.AlignCenter, ICONS[name])
                bx += 30
            # resize grip hint on the right edge
            p.setPen(QPen(QColor(255, 255, 255, 90), 2))
            gx = card.right() - 6
            p.drawLine(QPointF(gx, card.center().y() - 12), QPointF(gx, card.center().y() + 12))

    def _label(self, p, f, x, y, w, text, color):
        p.setFont(f)
        p.setPen(color)
        p.drawText(QRectF(x, y, w, 20), Qt.AlignHCenter | Qt.AlignTop, text)

    # ───────────────────────────────────────────── interaction (unlocked)
    def enterEvent(self, e):
        self.hovered = True
        self._kick()

    def leaveEvent(self, e):
        self.hovered = False
        self.setCursor(Qt.ArrowCursor)
        self._kick()

    def _edge(self, pos: QPointF) -> int:
        if not self._card.contains(pos):
            return 0
        if pos.x() > self._card.right() - 14:
            return 1
        if pos.x() < self._card.left() + 14:
            return -1
        return 0

    def mousePressEvent(self, e):
        if self.s.overlay_locked or e.button() != Qt.LeftButton:
            return
        pos = e.position()
        for name, r in self._btns.items():
            if r.contains(pos):
                self._button(name)
                return
        if not self._card.contains(pos):
            return
        edge = self._edge(pos)
        if edge:
            self._resize = (edge, int(e.globalPosition().x()), self.width(), self.x())
        else:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._resize:
            edge, gx0, w0, x0 = self._resize
            dx = int(e.globalPosition().x()) - gx0
            if edge > 0:
                self.resize(max(360, w0 + dx), self.height())
            else:
                nw = max(360, w0 - dx)
                self.setGeometry(x0 + (w0 - nw), self.y(), nw, self.height())
            self.update()
        elif self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)
        else:
            self.setCursor(Qt.SizeHorCursor if self._edge(pos) else
                           (Qt.PointingHandCursor if any(r.contains(pos) for r in self._btns.values())
                            else Qt.SizeAllCursor if self._card.contains(pos) else Qt.ArrowCursor))

    def mouseReleaseEvent(self, e):
        if self._drag is not None or self._resize:
            self._drag = None
            self._resize = None
            self._clamp_to_screens()
            self._remember_geometry()

    def wheelEvent(self, e):
        if self.s.overlay_locked:
            return
        if e.modifiers() & Qt.ControlModifier:
            self._font_step(2 if e.angleDelta().y() > 0 else -2)
        else:
            self.s.overlay_opacity = max(0.0, min(1.0, self.s.overlay_opacity + (0.05 if e.angleDelta().y() > 0 else -0.05)))
            self._kick()
            self._save_timer.start(400)

    def _font_step(self, d):
        self.s.overlay_font = max(14, min(64, self.s.overlay_font + d))
        bottom = self.geometry().bottom()
        h = self._window_height()
        self.setGeometry(self.x(), bottom - h, self.width(), h)
        self._remember_geometry()
        self._kick()

    def _button(self, name):
        if name == "lock":
            self.set_locked(True)
        elif name in ("eye", "hide"):
            self.s.overlay_show_original = not self.s.overlay_show_original
            self.apply_settings()
            self._save_timer.start(100)
        elif name == "plus":
            self._font_step(2)
        elif name == "minus":
            self._font_step(-2)
        elif name == "close":
            self.hide()
            self.closed.emit()
