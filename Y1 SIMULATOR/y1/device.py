"""The front of the Y1: screen, wheel and buttons, measured from a photo of the real one."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF, QRadialGradient, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from y1.screens import System

BODY = QSize(614, 1000)
BEZEL, SCREEN = QRectF(28, 33, 558, 418), QRectF(67, 62, 480, 360)
MIDDLE, OUTER, INNER = QPointF(307, 726), 184, 81
COLORS = {"Blue": "#1787a6", "Yellow": "#e9c22f", "Black": "#25262a", "White": "#e8e8ea", "Pink": "#ef8fb4"}
KEYS = {Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down", Qt.Key.Key_Return: "center", Qt.Key.Key_Enter: "center",
        Qt.Key.Key_Escape: "back", Qt.Key.Key_Backspace: "back", Qt.Key.Key_Space: "play",
        Qt.Key.Key_Left: "previous", Qt.Key.Key_Right: "next"}
STEP = 18                                            # degrees of the wheel for one line


class Device(QWidget):
    def __init__(self, system: System):
        super().__init__()
        self.system, self.down, self.angle, self.turned, self.held = system, "", 0.0, 0.0, False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(307, 500)
        self.setAccessibleName("Innioasis Y1 with Rockbox")
        system.changed.connect(self.update)
        self.tick = QTimer(self, interval=50)        # for sliding names, the time and the lyrics
        self.tick.timeout.connect(self._tick)
        self.tick.start()
        self.hold = QTimer(self, singleShot=True, interval=600)
        self.hold.timeout.connect(self._long)
        self.wheel_rest, self.by_keyboard = 0, False

    def focusInEvent(self, event) -> None:
        self.by_keyboard = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        self.by_keyboard = False
        super().focusOutEvent(event)
        self.update()

    def _tick(self) -> None:
        if self.isVisible() and not self.system.asleep:
            self.update(self._place().mapRect(BEZEL).toAlignedRect())

    def _place(self):
        scale = min(self.width() / (BODY.width() + 24), self.height() / (BODY.height() + 24))
        return QTransform().translate((self.width() - BODY.width() * scale) / 2, (self.height() - BODY.height() * scale) / 2).scale(scale, scale)

    # Drawing ------------------------------------------------------------------------------
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.setTransform(self._place())
        case = QColor(COLORS[self.system.options["case"]])
        body = QRectF(0, 0, BODY.width(), BODY.height())
        shade = QLinearGradient(0, 0, BODY.width(), 0)
        for at, color in ((0, case.darker(135)), (0.05, case.lighter(112)), (0.5, case), (0.95, case.lighter(106)), (1, case.darker(145))):
            shade.setColorAt(at, color)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shade)
        p.drawRoundedRect(body, 42, 42)
        p.setBrush(QColor("#08080a"))
        p.drawRoundedRect(BEZEL, 22, 22)
        p.drawImage(SCREEN, self.system.picture())
        light = case.lightnessF() < 0.75
        ring = QColor("#eef0f1") if light else QColor("#fbfbfc")
        p.setPen(QPen(case.darker(125), 3))
        p.setBrush(ring)
        p.drawEllipse(MIDDLE, OUTER, OUTER)
        if self.down in ("back", "next", "previous", "play"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 22))
            start = {"next": -45, "back": 45, "previous": 135, "play": 225}[self.down]
            p.drawPie(QRectF(MIDDLE.x() - OUTER, MIDDLE.y() - OUTER, 2 * OUTER, 2 * OUTER), start * 16, 90 * 16)
        glow = QRadialGradient(MIDDLE, INNER)
        tone = case.darker(118) if self.down == "center" else case
        glow.setColorAt(0, tone.lighter(104))
        glow.setColorAt(1, tone.darker(108))
        p.setPen(QPen(case.darker(125), 3))
        p.setBrush(glow)
        p.drawEllipse(MIDDLE, INNER, INNER)
        self._marks(p)
        if self.by_keyboard:
            p.setPen(QPen(QColor("#ff5fa2"), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(body.adjusted(-6, -6, 6, 6), 47, 47)

    def _marks(self, p: QPainter) -> None:
        dark = QColor("#3a3f46")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dark)
        def tri(x, y, way, size=11):
            p.drawPolygon(QPolygonF([QPointF(x, y - size), QPointF(x + way * size * 1.5, y), QPointF(x, y + size)]))
        x, y = MIDDLE.x(), MIDDLE.y()
        for way in (-1, 1):                          # previous and next
            at = x + way * 132 - way * 17
            tri(at, y, way)
            tri(at + way * 16, y, way)
            p.drawRect(QRectF(at + way * 32 - (4 if way < 0 else 0), y - 11, 4, 22))
        low = y + 122                                # play, pause / stop
        tri(x - 38, low, 1)
        p.drawRect(QRectF(x - 17, low - 11, 5, 22))
        p.drawRect(QRectF(x - 8, low - 11, 5, 22))
        p.drawRect(QRectF(x + 20, low - 10, 20, 20))
        high = y - 122                               # back / menu
        for a in (0, 1):
            for b in (0, 1):
                p.drawRoundedRect(QRectF(x + 16 + a * 14, high - 13 + b * 14, 11, 11), 3, 3)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(dark, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x + 7, high - 13), QPointF(x - 1, high + 13))
        p.drawLine(QPointF(x + 7, low - 13), QPointF(x - 1 + 4, low + 13))
        p.drawLine(QPointF(x - 38, high - 5), QPointF(x - 20, high - 5))
        p.drawArc(QRectF(x - 28, high - 5, 14, 14), -90 * 16, 180 * 16)
        p.drawLine(QPointF(x - 36, high + 9), QPointF(x - 21, high + 9))
        p.drawLine(QPointF(x - 38, high - 5), QPointF(x - 32, high - 11))
        p.drawLine(QPointF(x - 38, high - 5), QPointF(x - 32, high + 1))

    # Fingers -------------------------------------------------------------------------------------
    def _part(self, point) -> tuple[str, float]:
        spot = self._place().inverted()[0].map(QPointF(point)) - MIDDLE
        far, angle = math.hypot(spot.x(), spot.y()), math.degrees(math.atan2(spot.y(), spot.x()))
        if far <= INNER:
            return "center", angle
        if far > OUTER:
            return "", angle
        return ("next" if -45 <= angle < 45 else "play" if 45 <= angle < 135 else "back" if -135 <= angle < -45 else "previous"), angle

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            self.down, self.angle = self._part(event.position())
            self.turned, self.held = 0.0, False
            if self.down:
                self.hold.start(600)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self.down or self.down == "center":
            return
        angle = self._part(event.position())[1]
        change = (angle - self.angle + 180) % 360 - 180
        self.angle = angle
        self.turned += change
        if self.down != "wheel" and abs(self.turned) > 10:
            self.down = "wheel"                      # a finger that slides is not pressing a button
            self.hold.stop()
        while self.down == "wheel" and abs(self.turned) >= STEP:
            self.system.press("down" if self.turned > 0 else "up")
            self.turned -= math.copysign(STEP, self.turned)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.hold.stop()
        down, self.down = self.down, ""
        if down not in ("", "wheel") and not self.held:
            self.system.press(down)
        self.update()

    def _long(self) -> None:
        self.held = True
        if self.down in ("next", "previous"):
            self.system.press("forward" if self.down == "next" else "rewind")
            self.hold.start(250)
        elif self.down:
            self.system.press({"center": "sleep", "play": "stop", "back": "back"}[self.down])

    def wheelEvent(self, event) -> None:
        self.wheel_rest += event.angleDelta().y()
        while abs(self.wheel_rest) >= 120:
            self.system.press("up" if self.wheel_rest > 0 else "down")
            self.wheel_rest -= int(math.copysign(120, self.wheel_rest))
        event.accept()

    def keyPressEvent(self, event) -> None:
        name = KEYS.get(Qt.Key(event.key()))
        if name is None:
            super().keyPressEvent(event)
        elif name in ("up", "down") or not event.isAutoRepeat():
            self.system.press(name)
