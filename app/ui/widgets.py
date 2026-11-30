"""Custom-painted widgets: glass cards, the listening orb, live waveform, buttons…

Every animated widget runs its own timer only while visible, and drops to a
slow tick when nothing happens, so the UI costs ~0% CPU at rest.
"""
from __future__ import annotations

import math
import time
from collections import deque

from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from .theme import ICONS, T, font, icon_font

W600 = QFont.Weight.DemiBold
W700 = QFont.Weight.Bold


def flags(*fs) -> int:
    v = 0
    for f in fs:
        v |= int(getattr(f, "value", f))
    return v


def anim(parent, start, end, ms, on_value, curve=QEasingCurve.OutCubic, finished=None):
    a = QVariantAnimation(parent)
    a.setStartValue(float(start))
    a.setEndValue(float(end))
    a.setDuration(ms if T.animations else 1)
    a.setEasingCurve(curve)
    a.valueChanged.connect(on_value)
    if finished:
        a.finished.connect(finished)
    a.start(QVariantAnimation.DeleteWhenStopped)
    return a


def mix(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(int(c1.red() + (c2.red() - c1.red()) * t), int(c1.green() + (c2.green() - c1.green()) * t),
                  int(c1.blue() + (c2.blue() - c1.blue()) * t), int(c1.alpha() + (c2.alpha() - c1.alpha()) * t))


def fade_in(w: QWidget, ms=380):
    if not T.animations:
        return
    eff = QGraphicsOpacityEffect(w)
    eff.setOpacity(0.0)
    w.setGraphicsEffect(eff)
    anim(w, 0, 1, ms, eff.setOpacity, finished=lambda: w.setGraphicsEffect(None))


class AnimTimer(QTimer):
    """Timer that pauses while its widget is hidden."""

    def __init__(self, widget: QWidget, ms: int, cb):
        super().__init__(widget)
        self.setTimerType(Qt.PreciseTimer)
        self.timeout.connect(cb)
        self.fast_ms = ms
        self.setInterval(ms)


# ════════════════════════════════════════════════════════════════ glass
class GlassCard(QFrame):
    def __init__(self, parent=None, radius=20, tint: QColor | None = None):
        super().__init__(parent)
        self.radius = radius
        self.tint = tint
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, self.radius, self.radius)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(255, 255, 255, 17))
        g.setColorAt(1, QColor(255, 255, 255, 6))
        p.fillPath(path, g)
        if self.tint is not None:
            rg = QRadialGradient(r.topRight(), r.width() * 0.8)
            rg.setColorAt(0, T.a(self.tint, 26))
            rg.setColorAt(1, T.a(self.tint, 0))
            p.fillPath(path, rg)
        p.setPen(QPen(QColor(255, 255, 255, 24), 1))
        p.drawPath(path)
        # specular top edge
        hl = QLinearGradient(r.left(), 0, r.right(), 0)
        hl.setColorAt(0, QColor(255, 255, 255, 0))
        hl.setColorAt(0.5, QColor(255, 255, 255, 46))
        hl.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(QPen(QBrush(hl), 1))
        p.drawLine(QPointF(r.left() + self.radius, r.top() + 0.5), QPointF(r.right() - self.radius, r.top() + 0.5))


def section_label(text: str) -> QLabel:
    lb = QLabel(text.upper())
    lb.setObjectName("section")
    return lb


class Glyph(QLabel):
    def __init__(self, name: str, size=16, color: QColor | None = None):
        super().__init__(ICONS.get(name, name))
        self.setFont(icon_font(size))
        c = color or T.muted
        self.setStyleSheet(f"color: {c.name()};")


# ════════════════════════════════════════════════════════════════ orb
class Orb(QWidget):
    """Big animated listening indicator. Click toggles translation."""
    clicked = Signal()

    STATE_ACT = {"idle": 0.12, "loading": 0.35, "listening": 0.45, "speech": 1.0,
                 "processing": 0.7, "error": 0.3}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)
        self.state = "idle"
        self._target = 0.0
        self.level = 0.0
        self.act = 0.12
        self.phase = 0.0
        self.hover = 0.0
        self._t = time.perf_counter()
        self.timer = AnimTimer(self, 16, self._tick)
        self.timer.start()

    def sizeHint(self):
        return QSize(300, 300)

    def set_level(self, v: float):
        self._target = max(0.0, min(1.0, v))

    def set_state(self, s: str):
        self.state = s
        self.update()

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.05, now - self._t)
        self._t = now
        k = 1 - math.exp(-dt * (18 if self._target > self.level else 6))
        self.level += (self._target - self.level) * k
        goal = self.STATE_ACT.get(self.state, 0.3)
        self.act += (goal - self.act) * (1 - math.exp(-dt * 4))
        speed = {"processing": 2.4, "speech": 1.6, "loading": 1.2}.get(self.state, 0.6)
        self.phase += dt * speed
        # throttle when idle and nothing moves
        idle = self.state == "idle" and self.level < 0.01
        want = 33 if idle or not T.animations else 16
        if self.timer.interval() != want:
            self.timer.setInterval(want)
        self.update()

    def showEvent(self, e):
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()

    def enterEvent(self, e):
        anim(self, self.hover, 1, 220, self._set_hover)

    def leaveEvent(self, e):
        anim(self, self.hover, 0, 320, self._set_hover)

    def _set_hover(self, v):
        self.hover = v

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        c = QPointF(w / 2, h / 2)
        R = min(w, h) * 0.30 * (1 + 0.03 * self.hover)
        lv, act, ph = self.level, self.act, self.phase
        a1, a2 = T.accent, T.accent2
        if self.state == "error":
            a1, a2 = T.err, QColor("#FF9A5C")

        # 1. ambient glow
        gr = R * (1.55 + 0.45 * lv)
        g = QRadialGradient(c, gr)
        g.setColorAt(0.0, T.a(mix(a1, a2, 0.5 + 0.5 * math.sin(ph * 0.7)), 90 * act + 20))
        g.setColorAt(0.55, T.a(a2, 34 * act + 6))
        g.setColorAt(1.0, T.a(a2, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(c, gr, gr)

        # 2. ripples while speech
        if self.state == "speech" or lv > 0.25:
            for i in range(3):
                t = (ph * 0.55 + i / 3) % 1.0
                rr = R * (1.0 + 0.75 * t)
                p.setPen(QPen(T.a(a1, 120 * (1 - t) * max(lv, 0.3)), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(c, rr, rr)

        # 3. rotating conic ring
        ring = QConicalGradient(c, -ph * 90)
        ring.setColorAt(0.0, a1)
        ring.setColorAt(0.33, a2)
        ring.setColorAt(0.66, T.a(a1, 60))
        ring.setColorAt(1.0, a1)
        p.setPen(QPen(QBrush(ring), 2.5 + 4.5 * lv * act + 1.5 * self.hover))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, R * 1.04, R * 1.04)

        # processing / loading: sweeping arc + orbiting satellites
        if self.state in ("processing", "loading"):
            rect = QRectF(c.x() - R * 1.18, c.y() - R * 1.18, R * 2.36, R * 2.36)
            pen = QPen(T.a(a2, 220), 3)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(rect, int(-ph * 200 * 16) % (360 * 16), 90 * 16)
            p.setPen(Qt.NoPen)
            for i in range(3):
                ang = ph * 2.2 + i * 2.094
                pt = QPointF(c.x() + math.cos(ang) * R * 1.18, c.y() + math.sin(ang) * R * 1.18)
                p.setBrush(T.a(a1, 230 - i * 50))
                p.drawEllipse(pt, 3.2 - i * 0.6, 3.2 - i * 0.6)

        # 4. glass core
        core = QRadialGradient(QPointF(c.x() - R * 0.35, c.y() - R * 0.45), R * 1.4)
        core.setColorAt(0, QColor(46, 52, 66))
        core.setColorAt(0.6, QColor(14, 16, 22))
        core.setColorAt(1, QColor(8, 9, 12))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(core)
        p.drawEllipse(c, R * 0.94, R * 0.94)

        # 5. liquid blob reacting to voice
        n = 72
        blob = QPainterPath()
        base = R * (0.42 + 0.16 * lv * act + 0.03 * math.sin(ph * 1.3))
        for k in range(n + 1):
            th = k / n * math.tau
            wob = (math.sin(3 * th + ph * 2.1) * 0.5 + math.sin(5 * th - ph * 1.7) * 0.3
                   + math.sin(7 * th + ph * 2.9) * 0.2)
            r = base * (1 + (0.04 + 0.22 * lv) * act * wob)
            pt = QPointF(c.x() + math.cos(th) * r, c.y() + math.sin(th) * r)
            blob.moveTo(pt) if k == 0 else blob.lineTo(pt)
        bg = QRadialGradient(QPointF(c.x(), c.y() - base * 0.4), base * 1.6)
        bg.setColorAt(0, T.a(QColor(255, 255, 255), 120 * act + 30))
        bg.setColorAt(0.35, T.a(a1, 150 * act + 50))
        bg.setColorAt(1, T.a(a2, 70 * act + 20))
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawPath(blob)

        # 6. glyph
        glyph = ICONS["play"] if self.state == "idle" else ICONS["mic"]
        p.setFont(icon_font(R * 0.36))
        p.setPen(QColor(255, 255, 255, int(150 + 100 * max(act, self.hover))))
        p.drawText(QRectF(c.x() - R, c.y() - R, 2 * R, 2 * R), Qt.AlignCenter, glyph)


# ════════════════════════════════════════════════════════════════ waveform
class Waveform(QWidget):
    """Scrolling mirrored wave for mic (accent) and system audio (accent2)."""
    N = 110

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(96)
        self.mic = deque([0.0] * self.N, maxlen=self.N)
        self.sys = deque([0.0] * self.N, maxlen=self.N)
        self._cur = [0.0, 0.0]
        self.state = "idle"
        self.phase = 0.0
        self.timer = AnimTimer(self, 33, self._tick)
        self.timer.start()

    def push(self, mic: float, sys_: float):
        self._cur = [mic, sys_]

    def set_state(self, s):
        self.state = s

    def _tick(self):
        self.mic.append(self._cur[0])
        self.sys.append(self._cur[1])
        self.phase += 0.12 if self.state in ("processing", "loading") else 0.05
        self.update()

    def showEvent(self, e):
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()

    def _series(self, p, data, color, h, y0, wscale):
        w = self.width()
        step = w / (self.N - 1)
        pts = []
        for i, v in enumerate(data):
            age = i / (self.N - 1)                      # 0 old .. 1 newest
            shape = 0.65 + 0.35 * math.sin(i * 0.55 + self.phase * 3)
            amp = v * (h / 2 - 6) * shape * wscale * (0.35 + 0.65 * age)
            idle = 1.2 + 1.2 * math.sin(i * 0.18 + self.phase * 2)
            pts.append((i * step, max(amp, idle)))
        top = QPainterPath(QPointF(0, y0 - pts[0][1]))
        for (x0, a0), (x1, a1) in zip(pts, pts[1:]):
            mx = (x0 + x1) / 2
            top.quadTo(QPointF(x0, y0 - a0), QPointF(mx, y0 - (a0 + a1) / 2))
        top.lineTo(QPointF(w, y0 - pts[-1][1]))
        for x, a in reversed(pts):
            top.lineTo(QPointF(x, y0 + a))
        top.closeSubpath()
        g = QLinearGradient(0, 0, w, 0)
        g.setColorAt(0, T.a(color, 0))
        g.setColorAt(0.6, T.a(color, 90))
        g.setColorAt(1, T.a(color, 200))
        p.setBrush(g)
        p.setPen(Qt.NoPen)
        p.drawPath(top)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        y0 = h / 2
        # center line
        g = QLinearGradient(0, 0, self.width(), 0)
        g.setColorAt(0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, 28))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(QPen(QBrush(g), 1))
        p.drawLine(QPointF(0, y0), QPointF(self.width(), y0))
        self._series(p, self.sys, T.accent2, h, y0, 1.0)
        self._series(p, self.mic, T.accent, h, y0, 0.85)
        if self.state in ("processing", "loading"):     # shimmer sweep
            x = (self.phase * 0.25 % 1.0) * (self.width() + 200) - 100
            sg = QLinearGradient(x - 100, 0, x + 100, 0)
            sg.setColorAt(0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, 40))
            sg.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillRect(self.rect(), sg)


# ════════════════════════════════════════════════════════════════ buttons
class GlowButton(QAbstractButton):
    """Primary action. Checked = running (shows Stop)."""

    def __init__(self, text_on="Остановить", text_off="Начать перевод", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.text_on, self.text_off = text_on, text_off
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(64)
        self.hover = 0.0
        self.pulse = 0.0
        self._timer = AnimTimer(self, 33, self._tick)
        self.toggled.connect(lambda on: self._timer.start() if on else self._timer.stop())

    def sizeHint(self):
        return QSize(260, 64)

    def _tick(self):
        self.pulse = (self.pulse + 0.04) % (math.tau)
        self.update()

    def enterEvent(self, e):
        anim(self, self.hover, 1, 200, self._h)

    def leaveEvent(self, e):
        anim(self, self.hover, 0, 300, self._h)

    def _h(self, v):
        self.hover = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        rad = r.height() / 2
        on = self.isChecked()
        glow = 0.35 + 0.35 * self.hover + (0.25 * (0.5 + 0.5 * math.sin(self.pulse)) if on else 0)
        for i in range(6, 0, -1):          # cheap soft glow
            gr = r.adjusted(-i * 1.3, -i * 1.3, i * 1.3, i * 1.3)
            p.setPen(Qt.NoPen)
            p.setBrush(T.a(T.accent2 if on else T.accent, 10 * glow * (7 - i) / 6 * 2))
            p.drawRoundedRect(gr, rad + i, rad + i)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        if on:
            p.fillPath(path, QColor(18, 20, 27, 235))
            pg = QLinearGradient(r.topLeft(), r.topRight())
            pg.setColorAt(0, T.accent)
            pg.setColorAt(1, T.accent2)
            p.setPen(QPen(QBrush(pg), 1.6))
            p.drawPath(path)
        else:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, T.accent.lighter(100 + int(12 * self.hover)))
            g.setColorAt(1, T.accent2.lighter(100 + int(12 * self.hover)))
            p.fillPath(path, g)
            hl = QLinearGradient(r.topLeft(), r.bottomLeft())
            hl.setColorAt(0, QColor(255, 255, 255, 70))
            hl.setColorAt(0.5, QColor(255, 255, 255, 0))
            p.fillPath(path, hl)
        glyph = ICONS["stop"] if on else ICONS["play"]
        text = self.text_on if on else self.text_off
        f = font(15, W600)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(text)
        total = tw + 30
        x0 = r.center().x() - total / 2
        p.setPen(QColor("#FFFFFF"))
        p.setFont(icon_font(15))
        p.drawText(QRectF(x0, r.top(), 20, r.height()), Qt.AlignVCenter | Qt.AlignLeft, glyph)
        p.setFont(f)
        p.drawText(QRectF(x0 + 30, r.top(), tw + 4, r.height()), Qt.AlignVCenter | Qt.AlignLeft, text)


class IconButton(QAbstractButton):
    def __init__(self, glyph: str, tip: str = "", size=34, glyph_size=15, checkable=False,
                 checked_glyph: str | None = None, parent=None):
        super().__init__(parent)
        self.glyph = ICONS.get(glyph, glyph)
        self.checked_glyph = ICONS.get(checked_glyph, checked_glyph) if checked_glyph else None
        self.setToolTip(tip)
        self.setCheckable(checkable)
        self.setFixedSize(size, size)
        self.gsize = glyph_size
        self.setCursor(Qt.PointingHandCursor)
        self.hover = 0.0
        self.danger = False

    def enterEvent(self, e):
        anim(self, self.hover, 1, 150, self._h)

    def leaveEvent(self, e):
        anim(self, self.hover, 0, 250, self._h)

    def _h(self, v):
        self.hover = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bgc = T.err if self.danger else QColor(255, 255, 255)
        if self.isChecked():
            p.setBrush(T.a(T.accent, 46))
            p.setPen(QPen(T.a(T.accent, 120), 1))
        else:
            p.setBrush(T.a(bgc, 22 * self.hover if not self.danger else 160 * self.hover))
            p.setPen(Qt.NoPen)
        p.drawRoundedRect(r, r.height() * 0.32, r.height() * 0.32)
        p.setFont(icon_font(self.gsize))
        col = T.accent if self.isChecked() else mix(T.muted, T.text, self.hover)
        p.setPen(col if self.isEnabled() else T.faint)
        g = self.checked_glyph if (self.isChecked() and self.checked_glyph) else self.glyph
        p.drawText(r, Qt.AlignCenter, g)


class Toggle(QAbstractButton):
    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.pos_ = 1.0 if checked else 0.0
        self.toggled.connect(lambda on: anim(self, self.pos_, 1.0 if on else 0.0, 220, self._p,
                                             QEasingCurve.OutBack))

    def setCheckedSilent(self, v: bool):
        self.blockSignals(True)
        self.setChecked(v)
        self.blockSignals(False)
        self.pos_ = 1.0 if v else 0.0
        self.update()

    def _p(self, v):
        self.pos_ = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        t = max(0.0, min(1.0, self.pos_))
        g = QLinearGradient(r.topLeft(), r.topRight())
        g.setColorAt(0, mix(QColor(255, 255, 255, 26), T.accent, t))
        g.setColorAt(1, mix(QColor(255, 255, 255, 26), T.accent2, t))
        p.setPen(QPen(QColor(255, 255, 255, int(40 * (1 - t))), 1))
        p.setBrush(g)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + (r.width() - d - 6) * self.pos_
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 140 + int(115 * t)))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


# ════════════════════════════════════════════════════════════════ mode selector
class ModeSelector(QWidget):
    changed = Signal(str)

    def __init__(self, modes: list[tuple[str, str, str, str]], parent=None):
        """modes: (key, glyph, title, subtitle)"""
        super().__init__(parent)
        self.modes = modes
        self.index = 0
        self.pos_ = 0.0
        self.hover_i = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(92)
        self.setCursor(Qt.PointingHandCursor)

    def set_mode(self, key: str, animate=True):
        for i, m in enumerate(self.modes):
            if m[0] == key:
                old = self.pos_
                self.index = i
                if animate:
                    anim(self, old, i, 420, self._p, QEasingCurve.OutQuint)
                else:
                    self._p(i)

    def _p(self, v):
        self.pos_ = v
        self.update()

    def _rects(self):
        n = len(self.modes)
        gap = 10
        w = (self.width() - gap * (n - 1)) / n
        return [QRectF(i * (w + gap), 0, w, self.height()) for i in range(n)]

    def mouseMoveEvent(self, e):
        x = e.position().x()
        hi = next((i for i, r in enumerate(self._rects()) if r.left() <= x <= r.right()), -1)
        if hi != self.hover_i:
            self.hover_i = hi
            self.update()

    def leaveEvent(self, e):
        self.hover_i = -1
        self.update()

    def mouseReleaseEvent(self, e):
        for i, r in enumerate(self._rects()):
            if r.contains(e.position()) and i != self.index:
                self.set_mode(self.modes[i][0])
                self.changed.emit(self.modes[i][0])

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rects = self._rects()
        for i, r in enumerate(rects):
            p.setPen(QPen(QColor(255, 255, 255, 22), 1))
            p.setBrush(QColor(255, 255, 255, 14 if i == self.hover_i else 7))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        # sliding highlight
        i0 = int(math.floor(self.pos_))
        i1 = min(i0 + 1, len(rects) - 1)
        t = self.pos_ - i0
        a, b = rects[i0], rects[i1]
        hr = QRectF(a.left() + (b.left() - a.left()) * t, 0, a.width(), self.height()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QLinearGradient(hr.topLeft(), hr.bottomRight())
        g.setColorAt(0, T.a(T.accent, 70))
        g.setColorAt(1, T.a(T.accent2, 70))
        p.setBrush(g)
        pg = QLinearGradient(hr.topLeft(), hr.topRight())
        pg.setColorAt(0, T.a(T.accent, 230))
        pg.setColorAt(1, T.a(T.accent2, 230))
        p.setPen(QPen(QBrush(pg), 1.4))
        p.drawRoundedRect(hr, 16, 16)
        for i, (key, glyph, title, sub) in enumerate(self.modes):
            r = rects[i]
            sel = 1.0 - min(1.0, abs(self.pos_ - i))
            p.setFont(icon_font(20))
            p.setPen(mix(T.muted, QColor("#FFFFFF"), sel))
            p.drawText(QRectF(r.left() + 14, r.top() + 12, 30, 28), Qt.AlignLeft | Qt.AlignVCenter, ICONS[glyph])
            p.setFont(font(14, W600))
            p.setPen(mix(T.text, QColor("#FFFFFF"), sel))
            p.drawText(QRectF(r.left() + 14, r.top() + 44, r.width() - 20, 20), Qt.AlignLeft | Qt.AlignVCenter, title)
            p.setFont(font(11))
            p.setPen(mix(T.faint, T.muted, sel))
            fm = p.fontMetrics()
            p.drawText(QRectF(r.left() + 14, r.top() + 64, r.width() - 20, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(sub, Qt.ElideRight, int(r.width() - 24)))


# ════════════════════════════════════════════════════════════════ status chips
class StatChip(QWidget):
    clicked = Signal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def __init__(self, title: str, glyph: str, parent=None):
        super().__init__(parent)
        self.title, self.glyph = title.upper(), ICONS.get(glyph, glyph)
        self.value = "—"
        self.color = T.faint
        self.live = False
        self.ph = 0.0
        self.setMinimumSize(110, 62)
        self._timer = AnimTimer(self, 50, self._tick)

    def set(self, value: str, color: QColor | None = None, live: bool = False):
        self.value = value
        self.color = color or T.faint
        if live != self.live:
            self.live = live
            self._timer.start() if live else self._timer.stop()
        self.update()

    def _tick(self):
        self.ph += 0.15
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.setBrush(QColor(255, 255, 255, 8))
        p.drawRoundedRect(r, 14, 14)
        p.setFont(icon_font(12))
        p.setPen(T.muted)
        p.drawText(QRectF(r.left() + 12, r.top() + 9, 16, 16), Qt.AlignCenter, self.glyph)
        p.setFont(font(10, W600, 1.2))
        p.drawText(QRectF(r.left() + 32, r.top() + 9, r.width() - 40, 16), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        # status dot
        pulse = (0.5 + 0.5 * math.sin(self.ph)) if self.live else 0.0
        dc = QPointF(r.right() - 14, r.top() + 17)
        if self.live:
            p.setPen(Qt.NoPen)
            p.setBrush(T.a(self.color, 70 * pulse))
            p.drawEllipse(dc, 4 + 4 * pulse, 4 + 4 * pulse)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(dc, 3.5, 3.5)
        p.setFont(font(15, W600))
        p.setPen(T.text)
        fm = p.fontMetrics()
        p.drawText(QRectF(r.left() + 12, r.top() + 30, r.width() - 20, 24), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self.value, Qt.ElideRight, int(r.width() - 22)))


# ════════════════════════════════════════════════════════════════ title bar + nav
class LogoMark(QWidget):
    def __init__(self, size=30, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, T.accent)
        g.setColorAt(1, T.accent2)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, r.width() * 0.3, r.width() * 0.3)
        pen = QPen(QColor(255, 255, 255, 235), r.width() * 0.08)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        cx, cy = r.center().x(), r.center().y()
        for i, hgt in enumerate((0.22, 0.42, 0.62, 0.38, 0.2)):
            x = cx + (i - 2) * r.width() * 0.15
            hh = r.height() * hgt / 2
            p.drawLine(QPointF(x, cy - hh), QPointF(x, cy + hh))


class TitleBar(QWidget):
    minimize = Signal()
    close = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 10, 0)
        lay.setSpacing(10)
        lay.addWidget(LogoMark(28))
        name = QLabel("LinguaFlow")
        name.setFont(font(16, W700))
        lay.addWidget(name)
        badge = QLabel("AI")
        badge.setFont(font(10, W700, 1))
        badge.setStyleSheet(f"color: white; padding: 2px 7px; border-radius: 8px;"
                            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {T.accent.name()}, stop:1 {T.accent2.name()});")
        badge.setFixedHeight(18)
        self.badge = badge
        lay.addWidget(badge, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        self.update_btn = QPushButton("")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.hide()
        self.refresh_update_style()
        lay.addWidget(self.update_btn)
        lay.addSpacing(10)
        self.mode_label = QLabel("")
        self.mode_label.setObjectName("muted")
        self.mode_label.setFont(font(12))
        lay.addWidget(self.mode_label)
        lay.addSpacing(12)
        b_min = IconButton("min", "Свернуть", 36, 11)
        b_close = IconButton("close", "Закрыть", 36, 11)
        b_close.danger = True
        b_min.clicked.connect(self.minimize)
        b_close.clicked.connect(self.close)
        lay.addWidget(b_min)
        lay.addWidget(b_close)

    def refresh_update_style(self):
        self.update_btn.setStyleSheet(
            "QPushButton{color:white;font-weight:600;font-size:12px;padding:5px 14px;border:none;"
            "border-radius:13px;background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 {T.accent.name()},stop:1 {T.accent2.name()});}}"
            "QPushButton:disabled{background:rgba(255,255,255,30);color:#C9CEDA;}")

    def refresh_accent(self):
        self.refresh_update_style()
        self.badge.setStyleSheet(f"color: white; padding: 2px 7px; border-radius: 8px;"
                                 f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {T.accent.name()}, stop:1 {T.accent2.name()});")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e):
        w = self.window()
        w.showNormal() if w.isMaximized() else w.showMaximized()


class NavRail(QWidget):
    changed = Signal(int)

    def __init__(self, items: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.items = items
        self.index = 0
        self.pos_ = 0.0
        self.hover_i = -1
        self.setFixedWidth(84)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.item_h = 72

    def set_index(self, i):
        old = self.pos_
        self.index = i
        anim(self, old, i, 380, self._p, QEasingCurve.OutQuint)

    def _p(self, v):
        self.pos_ = v
        self.update()

    def _hit(self, y):
        i = int((y - 10) // self.item_h)
        return i if 0 <= i < len(self.items) else -1

    def mouseMoveEvent(self, e):
        hi = self._hit(e.position().y())
        if hi != self.hover_i:
            self.hover_i = hi
            self.update()

    def leaveEvent(self, e):
        self.hover_i = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._hit(e.position().y())
        if i >= 0 and i != self.index:
            self.set_index(i)
            self.changed.emit(i)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = 10 + self.pos_ * self.item_h
        hr = QRectF(12, y + 4, self.width() - 24, self.item_h - 8)
        g = QLinearGradient(hr.topLeft(), hr.bottomRight())
        g.setColorAt(0, T.a(T.accent, 50))
        g.setColorAt(1, T.a(T.accent2, 50))
        p.setPen(QPen(T.a(T.accent, 110), 1))
        p.setBrush(g)
        p.drawRoundedRect(hr, 16, 16)
        bar = QLinearGradient(0, hr.top(), 0, hr.bottom())
        bar.setColorAt(0, T.accent)
        bar.setColorAt(1, T.accent2)
        p.setPen(Qt.NoPen)
        p.setBrush(bar)
        p.drawRoundedRect(QRectF(2, hr.top() + 16, 3, hr.height() - 32), 1.5, 1.5)
        for i, (glyph, label) in enumerate(self.items):
            r = QRectF(12, 10 + i * self.item_h + 4, self.width() - 24, self.item_h - 8)
            sel = 1.0 - min(1.0, abs(self.pos_ - i))
            if i == self.hover_i and sel < 0.5:
                p.setBrush(QColor(255, 255, 255, 12))
                p.drawRoundedRect(r, 16, 16)
            p.setFont(icon_font(19))
            p.setPen(mix(T.muted, QColor("#FFFFFF"), max(sel, 0.4 if i == self.hover_i else 0)))
            p.drawText(QRectF(r.left(), r.top() + 10, r.width(), 26), Qt.AlignCenter, ICONS[glyph])
            p.setFont(font(11, W600))
            p.drawText(QRectF(r.left(), r.top() + 38, r.width(), 18), Qt.AlignCenter, label)


# ════════════════════════════════════════════════════════════════ toast
class Toast(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text = ""
        self.kind = "info"
        self.opacity = 0.0
        self.hide()
        self._hide = QTimer(self, singleShot=True, timeout=self._out)

    def show_msg(self, text: str, kind="info", ms=3800):
        self.text, self.kind = text, kind
        fm = self.fontMetrics()
        self.setFont(font(13))
        w = min(self.parent().width() - 80, max(260, self.fontMetrics().horizontalAdvance(text) + 70))
        self.resize(int(w), 48)
        self.move((self.parent().width() - self.width()) // 2, self.parent().height() - 80)
        self.show()
        self.raise_()
        anim(self, self.opacity, 1, 240, self._o)
        self._hide.start(ms)

    def _out(self):
        anim(self, self.opacity, 0, 400, self._o, finished=lambda: self.hide() if self.opacity < 0.05 else None)

    def _o(self, v):
        self.opacity = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        col = {"error": T.err, "warn": T.warn, "ok": T.ok}.get(self.kind, T.accent)
        p.setPen(QPen(T.a(col, 140), 1))
        p.setBrush(QColor(16, 18, 24, 240))
        p.drawRoundedRect(r, 14, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(r.left() + 22, r.center().y()), 4, 4)
        p.setPen(T.text)
        p.setFont(font(13))
        p.drawText(r.adjusted(38, 0, -14, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(self.text, Qt.ElideRight, int(r.width() - 54)))


# ════════════════════════════════════════════════════════════════ transcript feed
SPEAKER_COLORS = ["#3DA9FF", "#9B5CFF", "#2EF2C8", "#FF4FD8", "#FFB347", "#A8E6FF"]


def speaker_color(name: str, source: str) -> QColor:
    if source == "mic":
        return T.accent
    if not name or name == "Собеседник":
        return T.accent2
    return QColor(SPEAKER_COLORS[(sum(map(ord, name)) + 1) % len(SPEAKER_COLORS)])


class FeedCard(QFrame):
    speak = Signal(str, str)                # text, lang
    explain = Signal(int, str, str, str)    # id, text, src, dst

    def __init__(self, utt_id, source, speaker, text, lang, parent=None):
        super().__init__(parent)
        self.utt_id, self.source, self.lang = utt_id, source, lang
        self.dst = ""
        self.original_text = text
        self.translated_text = ""
        col = speaker_color(speaker, source)
        self.col = col
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 12, 12)
        v.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        who = QLabel(speaker)
        who.setFont(font(11, W700, 0.6))
        who.setStyleSheet(f"color: {col.name()};")
        head.addWidget(who)
        self.langs = QLabel(lang.upper())
        self.langs.setFont(font(10, W600, 1))
        self.langs.setStyleSheet("color:#8B91A1; padding:1px 6px; border-radius:6px; background: rgba(255,255,255,12);")
        head.addWidget(self.langs)
        self.lat = QLabel("")
        self.lat.setFont(font(10))
        self.lat.setStyleSheet("color:#555B6B;")
        head.addWidget(self.lat)
        head.addStretch(1)
        self.b_speak = IconButton("volume", "Озвучить перевод", 26, 12)
        self.b_explain = IconButton("help", "Объяснить фразу", 26, 12)
        self.b_copy = IconButton("copy", "Копировать", 26, 12)
        for b in (self.b_speak, self.b_explain, self.b_copy):
            b.setEnabled(False)
            head.addWidget(b)
        self.b_speak.clicked.connect(lambda: self.speak.emit(self.translated_text, self.dst))
        self.b_explain.clicked.connect(self._explain)
        self.b_copy.clicked.connect(lambda: QApplication.clipboard().setText(
            f"{self.original_text}\n{self.translated_text}"))
        v.addLayout(head)
        self.orig = QLabel(text)
        self.orig.setWordWrap(True)
        self.orig.setFont(font(13))
        self.orig.setStyleSheet("color:#8B91A1;")
        self.orig.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.orig)
        self.tr = QLabel("•••")
        self.tr.setWordWrap(True)
        self.tr.setFont(font(17, W600))
        self.tr.setStyleSheet(f"color: {T.faint.name()};")
        self.tr.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.tr)
        self.extra = QLabel("")
        self.extra.setWordWrap(True)
        self.extra.setFont(font(12))
        self.extra.setStyleSheet(f"color: {T.accent2.lighter(140).name()};")
        self.extra.hide()
        v.addWidget(self.extra)
        self.expl = QLabel("")
        self.expl.setWordWrap(True)
        self.expl.setFont(font(12))
        self.expl.setStyleSheet("color:#C9CEDA; background: rgba(255,255,255,8); border-radius: 10px; padding: 10px;")
        self.expl.hide()
        v.addWidget(self.expl)

    def _explain(self):
        self.expl.setText("✦ Думаю…")
        self.expl.show()
        self.explain.emit(self.utt_id, self.original_text, self.lang, self.dst or "ru")

    def set_translation(self, t):
        self.translated_text = t.translated
        self.dst = t.dst_lang
        self.langs.setText(f"{t.src_lang.upper()} → {t.dst_lang.upper()}")
        self.lat.setText(f"{t.latency_ms} ms · {t.backend}")
        self.tr.setText(t.translated)
        self.tr.setStyleSheet("color: #FFFFFF;")
        fade_in(self.tr, 300)
        bits = []
        if t.corrected and t.corrected.strip().lower() != t.original.strip().lower():
            bits.append(f"✎ Правильнее: {t.corrected}")
        if t.notes:
            bits.append(f"✦ {t.notes}")
        if bits:
            self.extra.setText("\n".join(bits))
            self.extra.show()
        for b in (self.b_speak, self.b_explain, self.b_copy):
            b.setEnabled(True)

    def set_failed(self, err):
        self.tr.setText("Перевод не удался — " + err[:120])
        self.tr.setStyleSheet(f"color: {T.err.name()}; font-size: 12px;")

    def set_explanation(self, text):
        self.expl.setText(text)
        self.expl.show()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        p.setBrush(QColor(255, 255, 255, 7))
        p.drawRoundedRect(r, 14, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(self.col)
        p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 14, 3, r.height() - 28), 1.5, 1.5)


class Feed(QScrollArea):
    speak = Signal(str, str)
    explain = Signal(int, str, str, str)
    MAX = 150

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        self.v = QVBoxLayout(host)
        self.v.setContentsMargins(0, 0, 6, 0)
        self.v.setSpacing(8)
        self.empty = QLabel("Здесь появится живой транскрипт.\nНажмите «Начать перевод» или на сферу.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("muted")
        self.empty.setFont(font(13))
        self.empty.setMinimumHeight(200)
        self.v.addWidget(self.empty)
        self.v.addStretch(1)
        self.setWidget(host)
        self.cards: dict[int, FeedCard] = {}
        self.verticalScrollBar().rangeChanged.connect(self._autoscroll)
        self._stick = True
        self.verticalScrollBar().valueChanged.connect(
            lambda v: setattr(self, "_stick", v >= self.verticalScrollBar().maximum() - 40))

    def _autoscroll(self, lo, hi):
        if self._stick:
            self.verticalScrollBar().setValue(hi)

    def add(self, utt_id, source, speaker, text, lang):
        self.empty.hide()
        card = FeedCard(utt_id, source, speaker, text, lang)
        card.speak.connect(self.speak)
        card.explain.connect(self.explain)
        self.v.insertWidget(self.v.count() - 1, card)
        self.cards[utt_id] = card
        fade_in(card, 420)
        if len(self.cards) > self.MAX:
            oldest = min(self.cards)
            self.cards.pop(oldest).deleteLater()

    def translated(self, t):
        c = self.cards.get(t.utt_id)
        if c:
            c.set_translation(t)

    def failed(self, utt_id, err):
        c = self.cards.get(utt_id)
        if c:
            c.set_failed(err)

    def explained(self, utt_id, text):
        c = self.cards.get(utt_id)
        if c:
            c.set_explanation(text)

    def last_card(self) -> FeedCard | None:
        return self.cards[max(self.cards)] if self.cards else None

    def clear(self):
        for c in self.cards.values():
            c.deleteLater()
        self.cards.clear()
        self.empty.show()
