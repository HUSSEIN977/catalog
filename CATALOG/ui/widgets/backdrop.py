"""The window's background: the glow of the chosen album, fading over when another one is picked."""
from __future__ import annotations

import ctypes
import random

from PySide6.QtCore import QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from ui import theme


def animations_on() -> bool:
    """What Windows says under Accessibility, Visual effects, Animation effects."""
    try:
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        return bool(on.value)
    except (AttributeError, OSError):
        return True


def _grain() -> QPixmap:
    """Barely visible noise. Without it a wide dark gradient shows stripes."""
    image, source = QImage(128, 128, QImage.Format.Format_ARGB32), random.Random(1)
    for x in range(128):
        for y in range(128):
            image.setPixelColor(x, y, QColor(*([255 if source.random() < .5 else 0] * 3), source.randrange(5)))
    return QPixmap.fromImage(image)


class Backdrop(QWidget):
    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.now: QPixmap | None = None
        self.before: QPixmap | None = None
        self.fades = True                      # the setting; Windows has the last word
        self.grain = _grain()
        self.fade = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=320)
        self.fade.valueChanged.connect(lambda _: self.update())
        self.fade.finished.connect(self._faded)

    def show_glow(self, image: QImage) -> None:
        self.before, self.image = self.now, image
        self.now = self._fit()
        self.fade.stop()
        if self.before is not None and self.isVisible() and self.fades and animations_on():
            self.fade.start()
        else:
            self._faded()

    def _faded(self) -> None:
        self.before = None
        self.update()

    def _fit(self) -> QPixmap:
        scale = self.devicePixelRatioF()
        size = QSize(max(1, int(self.width() * scale)), max(1, int(self.height() * scale)))
        result = QPixmap(size)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(result.rect(), self.image)
        painter.drawTiledPixmap(result.rect(), self.grain)
        painter.end()
        result.setDevicePixelRatio(scale)
        return result

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.image is not None:
            self.now, self.before = self._fit(), None
            self.fade.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setClipRect(event.rect())
        painter.fillRect(event.rect(), QColor(theme.INK))
        if self.before is not None:
            painter.drawPixmap(0, 0, self.before)
            painter.setOpacity(self.fade.currentValue())
        if self.now is not None:
            painter.drawPixmap(0, 0, self.now)
