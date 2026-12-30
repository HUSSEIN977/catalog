"""Albums as record spines on shelves, coloured from their covers. Wider spines hold more songs."""
from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ui import theme
from utils.text import normalize, plural


def spine_width(album: dict, thin: bool) -> float:
    songs = min(album["track_count"], 20)
    return 9 + songs * .5 if thin else 21 + songs * 1.1


class Spines(QWidget):
    """One shelf that shows what fits, one endless shelf to scroll along, or a bookcase with room for a panel
    under the opened row."""
    chosen = Signal(int)
    closed = Signal()
    asked = Signal(int, QPoint)            # right-click on an album
    unwanted = Signal(int)                 # the Delete key on an album
    BOARD, LIFT, HEAD = 5, 9, 46

    def __init__(self, single: bool = False, height: int = 96, endless: bool = False):
        super().__init__()
        self.single, self.tall, self.endless, self.scale = single, height, endless, 1.0
        if endless:
            self.LIFT, self.HEAD, self.BOARD = 14, 30, 0
        self.albums: list[dict] = []
        self.rows: list[tuple[int, list[float]]] = []         # first album, left edges plus the last right edge
        self.parts: dict[int, str] = {}                       # first album of a labelled part -> its name
        self.tops: list[int] = []
        self.hovered = self.current = self.opened = -1
        self.panel: QWidget | None = None
        self.pause = QTimer(self, singleShot=True, interval=140)      # while an arrow is held, only the last album opens
        self.pause.timeout.connect(self._browse)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Albums on a shelf")
        self._arrange()

    # What is shown ----------------------------------------------------------
    @property
    def step(self) -> int:
        return self.tall + self.LIFT + self.BOARD + (0 if self.single or self.endless else 8)

    @property
    def fits(self) -> int:
        return sum(len(edges) - 1 for _, edges in self.rows)

    def set_albums(self, albums: list[dict], parts: list[tuple[int, str]] = ()) -> None:
        opened = self.albums[self.opened]["id"] if 0 <= self.opened < len(self.albums) else None
        self.albums, self.hovered, self.current, self.parts = albums, -1, -1, dict(parts)
        self.opened = next((i for i, a in enumerate(albums) if a["id"] == opened), -1)
        self._arrange()

    def open(self, place: int, panel: QWidget | None = None) -> None:
        self.opened = self.current = place
        if panel is not None:
            self.panel = panel
        self._arrange()

    def place_of(self, album_id: int) -> int:
        return next((i for i, a in enumerate(self.albums) if a["id"] == album_id), -1)

    def top_of(self, place: int) -> int:
        """Where an album's shelf starts."""
        return self._row_top(self._row_of(place))

    def first_with(self, letter: str) -> int:
        """The first album filed under a letter; '#' is everything that does not start with a to z."""
        for index, album in enumerate(self.albums):
            start = normalize(album["artist"])[:1]
            if start == letter.lower() or (letter == "#" and not ("a" <= start <= "z")):
                return index
        return -1

    # Layout -------------------------------------------------------------------
    def _arrange_endless(self) -> None:
        """Every album side by side. A labelled part starts after a gap, and leaves room for its own name."""
        font, edges, start, name = QFontMetricsF(theme.heading(15)), [0.0], 0.0, 0.0
        for place, album in enumerate(self.albums):
            if place in self.parts and place:
                edges[-1] = start = max(edges[-1] + 26, start + name)
            if place in self.parts:
                name = font.horizontalAdvance(self.parts[place]) + 110
            edges.append(edges[-1] + self._wide(album))
        self.rows, self.tops = [(0, edges)] if self.albums else [], [self.HEAD if self.parts else 0]
        self.setFixedSize(int(edges[-1]) + 2, self.step + self.tops[0])
        self.update()

    def _wide(self, album: dict) -> float:
        return (spine_width(album, False) + 5) * self.scale

    def _arrange(self) -> None:
        if self.endless:
            return self._arrange_endless()
        width, self.rows = max(80, self.width()), []
        index, total = 0, len(self.albums)
        while index < total:
            first, edges = index, [0.0]
            while index < total and (index == first or index not in self.parts):
                more = spine_width(self.albums[index], self.single) * self.scale
                if edges[-1] + more > width and len(edges) > 1:
                    break
                edges.append(edges[-1] + more)
                index += 1
            broken = index < total and index not in self.parts
            if broken or edges[-1] > width * .85:                # full shelves reach the edge
                edges = [e * width / edges[-1] for e in edges]
            self.rows.append((first, edges))
            if self.single:
                break
        space, top, self.tops = self._panel_space(), 0, []
        opened = self._row_of(self.opened) if self.opened >= 0 else -1
        for number, (first, _) in enumerate(self.rows):
            top += self.HEAD if first in self.parts else 0
            self.tops.append(top)
            top += self.step + (space if number == opened else 0)
        self.setFixedHeight(max(top, self.step))
        if self.panel is not None:
            self.panel.setVisible(space > 0)
            if space:
                self.panel.setGeometry(0, self._row_top(self._row_of(self.opened)) + self.step, self.width(), space - 18)
        self.update()

    def _panel_space(self) -> int:
        return self.panel.sizeHint().height() + 18 if self.panel is not None and self.opened >= 0 else 0

    def _row_of(self, place: int) -> int:
        return next((n for n in range(len(self.rows) - 1, -1, -1) if self.rows[n][0] <= place), 0)

    def _row_top(self, row: int) -> int:
        return self.tops[row] if row < len(self.tops) else 0

    def sizeHint(self):
        return QSize(600, self.height())

    def resizeEvent(self, event):
        if event.size().width() != event.oldSize().width() and not self.endless:
            self._arrange()

    def rect_of(self, place: int) -> QRectF:
        row = self._row_of(place)
        first, edges = self.rows[row]
        # Record sleeves are never quite the same height; the id keeps each one's height the same every time.
        short = (self.albums[place]["id"] * 7 % 5) * self.tall * .035
        left, right = edges[place - first], edges[place - first + 1]
        if self.endless:
            right = left + self._wide(self.albums[place])
        return QRectF(left, self._row_top(row) + self.LIFT + short, right - left - 1, self.tall - short)

    # Painting -----------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = theme.body(12 if self.endless else 11, theme.QFont.Weight.DemiBold)
        metrics, area = QFontMetricsF(font), event.rect()
        painter.setFont(font)
        for row, (first, edges) in enumerate(self.rows):
            top = self._row_top(row)
            if top - self.HEAD > area.bottom() or top + self.step < area.top():
                continue
            start, end = first, first + len(edges) - 1
            if self.endless:                                   # only what can be seen; there may be thousands
                start = max(first, first + bisect_right(edges, area.left()) - 2)
                end = min(end, first + bisect_right(edges, area.right()) + 1)
            for part in self.parts if self.endless else (first,) if first in self.parts else ():
                left = edges[part - first]
                if left - 400 < area.right() and left + 400 > area.left():
                    self._heading(painter, part, top, left)
            painter.setFont(font)
            for place in range(start, end):
                self._spine(painter, metrics, place)
            painter.fillRect(QRectF(0, top + self.LIFT + self.tall, self.width(), self.BOARD), QColor(255, 255, 255, 60))

    def _heading(self, painter: QPainter, first: int, top: int, left: float = 0) -> None:
        later = [p for p in self.parts if p > first]
        count = (min(later) if later else len(self.albums)) - first
        large, small = theme.heading(15 if self.endless else 17), theme.body(12)
        name, base = self.parts[first], top - 6
        painter.setFont(large)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(int(left), base, name)
        painter.setFont(small)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(int(left + QFontMetricsF(large).horizontalAdvance(name)) + 12, base, plural(count, "album"))

    def _spine(self, painter: QPainter, metrics: QFontMetricsF, place: int) -> None:
        album, rect = self.albums[place], self.rect_of(place)
        out = place in (self.hovered, self.opened) or (place == self.current and self.hasFocus())
        if out:
            rect = rect.translated(0, -self.LIFT + 2)
        color = QColor(album.get("vinyl_color") or album["color"] or theme.LINE)
        if color.lightness() < 42:                       # very dark sleeves still have to show on a dark glow
            color = color.lighter(100 + (42 - color.lightness()) * 7) if color.lightness() > 6 else QColor("#2f2a33")
        painter.fillRect(rect, color)
        painter.fillRect(QRectF(rect.right() - 1.5, rect.top(), 1.5, rect.height()), color.darker(150))
        if not self.single and rect.width() >= 15:
            painter.save()
            painter.translate(rect.center().x(), rect.top() + 8)
            painter.rotate(90)
            light = theme.contrast(color, "#ffffff") >= theme.contrast(color, "#141014")
            painter.setPen(QColor("#ffffff" if light else "#141014"))
            text = metrics.elidedText(album["title"], Qt.TextElideMode.ElideRight, rect.height() - 14)
            painter.drawText(QRectF(0, -metrics.height() / 2, rect.height() - 12, metrics.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter, text)
            painter.restore()
        if place == self.opened or (place == self.current and self.hasFocus()):
            painter.setPen(QPen(QColor(theme.TEXT), 2))
            painter.drawRect(rect.adjusted(1, 1, -1, 0))

    # Mouse and keyboard ---------------------------------------------------------
    def _at(self, point) -> int:
        for row, (first, edges) in enumerate(self.rows):
            top = self._row_top(row)
            if top <= point.y() < top + self.step:
                return next((first + i for i in range(len(edges) - 1) if edges[i] <= point.x() < edges[i + 1]), -1)
        return -1

    def mouseMoveEvent(self, event):
        place = self._at(event.position())
        if place != self.hovered:
            self.hovered = place
            self.update()

    def leaveEvent(self, _):
        self.hovered = -1
        self.update()

    def mouseReleaseEvent(self, event):
        place = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and place >= 0:
            self._choose(place)

    def contextMenuEvent(self, event):
        place = self._at(event.pos())
        if place >= 0:
            self.asked.emit(self.albums[place]["id"], event.globalPos())

    def _choose(self, place: int) -> None:
        self.current = place
        if place == self.opened:
            self.closed.emit()
        else:
            self.chosen.emit(self.albums[place]["id"])

    def keyPressEvent(self, event):
        key, last = event.key(), self.fits - 1
        place = max(0, self.current)
        if last < 0:
            return super().keyPressEvent(event)
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            place += (1 if key == Qt.Key.Key_Right else -1) if self.current >= 0 else 0
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and not self.single:
            row = self._row_of(place) + (1 if key == Qt.Key.Key_Down else -1)
            if 0 <= row < len(self.rows):
                middle, (first, edges) = self.rect_of(place).center().x(), self.rows[row]
                place = first + min(range(len(edges) - 1), key=lambda i: abs((edges[i] + edges[i + 1]) / 2 - middle))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.current >= 0:
            return self._choose(self.current)
        elif key == Qt.Key.Key_Delete and event.isAutoRepeat():
            return None
        elif key == Qt.Key.Key_Delete and self.current >= 0:
            return self.unwanted.emit(self.albums[self.current]["id"])
        elif key == Qt.Key.Key_Escape and self.opened >= 0:
            self.pause.stop()
            return self.closed.emit()
        else:
            return super().keyPressEvent(event)
        self.current = min(last, max(0, place))
        self.update()
        self._reveal(self.current)
        if not self.single:                                    # the arrows open what they reach
            self.pause.start() if event.isAutoRepeat() else self._browse()

    def _browse(self) -> None:
        self.pause.stop()
        if 0 <= self.current < len(self.albums) and self.current != self.opened:
            self.chosen.emit(self.albums[self.current]["id"])

    def _reveal(self, place: int) -> None:
        area = self.parentWidget()
        while area is not None and not hasattr(area, "ensureVisible"):
            area = area.parentWidget()
        if area is not None:
            spot = self.mapTo(area.widget(), self.rect_of(place).center().toPoint())
            area.ensureVisible(spot.x(), spot.y(), 120 if self.endless else 0, 0 if self.endless else self.tall)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            place = self._at(event.pos())
            if place >= 0:
                album = self.albums[place]
                year = f", {album['year']}" if album["year"] else ""
                QToolTip.showText(event.globalPos(), f"{album['title']}\n{album['artist']}{year}\n"
                                  f"{plural(album['track_count'], 'song')}", self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)
