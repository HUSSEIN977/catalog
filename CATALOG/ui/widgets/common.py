from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ui import theme


def label(text: str = "", name: str = "", size: int = 0, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)     # tags and file names are never markup
    if name:
        widget.setObjectName(name)
    if size:
        widget.setFont(theme.body(size))
        widget.setProperty("letters", size)        # for theme.refit
    widget.setWordWrap(wrap)
    return widget


def title(text: str, size: int = 28) -> QLabel:
    widget = label(text)
    widget.setFont(theme.heading(size))
    widget.setProperty("letters", size)
    widget.setProperty("strong", True)
    return widget


def button(text: str, action=None, name: str = "", tip: str = "", enabled: bool = True) -> QPushButton:
    widget = QPushButton(text)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if name:
        widget.setObjectName(name)
    if tip:
        widget.setToolTip(tip)
    if action:
        widget.clicked.connect(lambda _=False: action())
    widget.setEnabled(enabled)
    return widget


def row(*items, spacing: int = 8) -> QHBoxLayout:
    """Lay out widgets left to right; None adds stretch."""
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(parent: QWidget | None = None, margins=(28, 22, 28, 18), spacing: int = 12) -> QVBoxLayout:
    layout = QVBoxLayout(parent) if parent is not None else QVBoxLayout()
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def paint_cover(painter: QPainter, rect: QRectF, pixmap: QPixmap | None, color: str | None, radius: float = 5) -> None:
    """A square cover, or a plain sleeve with a disc when there is no picture to show."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)
    painter.fillRect(rect, QColor(color or theme.RAISED))
    if pixmap is not None and not pixmap.isNull():
        side = min(pixmap.width(), pixmap.height())
        painter.drawPixmap(rect, pixmap, QRectF((pixmap.width() - side) / 2, (pixmap.height() - side) / 2, side, side))
    elif not color:
        painter.setPen(Qt.PenStyle.NoPen)
        for fill, scale in ((theme.INK, .32), (theme.LINE, .1), (theme.INK, .02)):
            painter.setBrush(QColor(fill))
            painter.drawEllipse(rect.center(), rect.width() * scale, rect.width() * scale)
    painter.restore()


class Cover(QWidget):
    """One cover at a fixed size."""

    def __init__(self, size: int):
        super().__init__()
        self.pixmap: QPixmap | None = None
        self.color: str | None = None
        self.setFixedSize(size, size)

    def set(self, pixmap: QPixmap | None, color: str | None = None) -> None:
        self.pixmap, self.color = pixmap, color
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        paint_cover(painter, QRectF(self.rect()), self.pixmap, self.color, 6)


class Empty(QWidget):
    """What an empty screen says, with the action that fills it."""

    def __init__(self, heading: str, text: str, action: str = "", callback=None):
        super().__init__()
        layout = column(self, (0, 0, 0, 0), 10)
        layout.addStretch(1)
        self.heading, self.text = title(heading, 24), label(text, "muted", wrap=True)
        self.text.setMaximumWidth(520)
        layout.addWidget(self.heading)
        layout.addWidget(self.text)
        self.button = button(action, callback, "primary") if action else None
        if self.button:
            layout.addLayout(row(self.button, None))
        layout.addStretch(2)


class Progress(QWidget):
    """A bar, a line of text and a Stop button for one background task."""

    def __init__(self):
        super().__init__()
        self.task = None
        self.bar, self.text = QProgressBar(), label("", "muted")
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(200)
        self.stop = button("Stop", self._stop, "flat")
        self.setLayout(row(self.bar, self.text, None, self.stop, spacing=12))
        self.hide()

    def begin(self, task, text: str) -> None:
        self.task = task
        self.bar.setRange(0, 0)
        self.text.setText(text)
        self.stop.setEnabled(True)
        self.show()

    def step(self, done: int, total: int, text: str) -> None:
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.text.setText(f"{done:,} of {total:,}   {text}")

    def end(self) -> None:
        self.task = None
        self.hide()

    def _stop(self) -> None:
        if self.task:
            self.task.cancel()
            self.stop.setEnabled(False)
            self.text.setText("Stopping")
