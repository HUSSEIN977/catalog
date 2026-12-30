"""Cover images to choose from: online candidates or the ones saved for an album."""
from __future__ import annotations

from bisect import insort
from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from services.artwork_providers.base import Candidate
from ui import theme
from utils.text import plural

TILE = Qt.ItemDataRole.UserRole


@dataclass(order=True)
class Tile:
    order: tuple
    lines: tuple[str, str] = field(compare=False, default=("", ""))
    candidate: Candidate | None = field(compare=False, default=None)
    item: dict | None = field(compare=False, default=None)       # a saved album_artwork row
    pixmap: QPixmap | None = field(compare=False, default=None)
    digest: str = field(compare=False, default="")
    failed: bool = field(compare=False, default=False)
    current: bool = field(compare=False, default=False)
    details: dict | None = field(compare=False, default=None)


class TileModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.tiles: list[Tile] = []

    def clear(self, tiles: list[Tile] | None = None) -> None:
        self.beginResetModel()
        self.tiles = tiles or []
        self.endResetModel()

    def add(self, tile: Tile) -> None:
        ordered = list(self.tiles)
        insort(ordered, tile)
        place = next(i for i, t in enumerate(ordered) if t is tile)
        self.beginInsertRows(QModelIndex(), place, place)
        self.tiles = ordered
        self.endInsertRows()

    def place(self, tile: Tile) -> int:
        return next((i for i, t in enumerate(self.tiles) if t is tile), -1)

    def changed(self, tile: Tile) -> None:
        index = self.index(self.place(tile))
        self.dataChanged.emit(index, index)

    def remove(self, tile: Tile) -> None:
        place = self.place(tile)
        if place >= 0:
            self.beginRemoveRows(QModelIndex(), place, place)
            del self.tiles[place]
            self.endRemoveRows()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tiles)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        tile = self.tiles[index.row()]
        if role == TILE:
            return tile
        if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
            lines = list(tile.lines)
            if tile.candidate:
                lines.append(f"{tile.candidate.release.artist}: {tile.candidate.release.title}")
                if tile.candidate.also_on:
                    lines.append(f"Same picture on {plural(len(tile.candidate.also_on), 'other release')}")
            return "\n".join(line for line in lines if line)
        return None


class TileDelegate(QStyledItemDelegate):
    CELL, CAPTION = 198, 56

    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter: QPainter, option, index):
        tile: Tile = index.data(TILE)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        cell = option.rect.adjusted(9, 9, -9, -4)
        box = QRectF(cell.left(), cell.top(), cell.width(), cell.width())
        painter.fillRect(box, QColor(theme.PANEL))
        if tile.pixmap is not None:
            # The whole picture is shown, never cropped: spines and booklets are not square.
            size = tile.pixmap.size().scaled(int(box.width()), int(box.height()), Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawPixmap(QRectF(box.center().x() - size.width() / 2, box.center().y() - size.height() / 2,
                                      size.width(), size.height()), tile.pixmap, QRectF(tile.pixmap.rect()))
        else:
            painter.setPen(QColor(theme.ALERT if tile.failed else theme.MUTED))
            painter.setFont(theme.body(12))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "Could not load.\nClick to retry." if tile.failed
                             else "Loading")
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(QPen(QColor(theme.LABEL if selected else theme.MUTED), 3 if selected else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box.adjusted(-3, -3, 3, 3))
        if tile.item and tile.item["favorite"]:
            painter.fillRect(QRectF(box.right() - 30, box.top(), 30, 30), QColor(theme.INK))
            painter.drawPixmap(int(box.right()) - 25, int(box.top()) + 5, theme.pixmap("star", theme.LABEL, 20, True))
        if tile.current:
            badge = QRectF(box.left(), box.bottom() - 24, 64, 24)
            painter.fillRect(badge, QColor(theme.LABEL))
            painter.setPen(QColor(theme.ON_LABEL))
            painter.setFont(theme.body(12, theme.QFont.Weight.DemiBold))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "In use")
        for offset, (text, color, size) in enumerate(((tile.lines[0], theme.TEXT, 13), (tile.lines[1], theme.MUTED, 12))):
            font = theme.body(size)
            painter.setFont(font)
            painter.setPen(QColor(color))
            line = QRect(cell.left(), int(box.bottom()) + 7 + offset * 20, cell.width(), 20)
            painter.drawText(line, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute,
                             QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, line.width()))
        painter.restore()


class ArtworkGrid(QListView):
    picked = Signal(object)       # Tile or None
    opened = Signal(object)

    def __init__(self):
        super().__init__()
        self.art = TileModel()
        self.setModel(self.art)
        self.setItemDelegate(TileDelegate(self))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setGridSize(QSize(TileDelegate.CELL, TileDelegate.CELL + TileDelegate.CAPTION))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(28)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.selectionModel().selectionChanged.connect(lambda *_: self.picked.emit(self.tile()))
        self.activated.connect(lambda index: self.opened.emit(index.data(TILE)))

    def tile(self) -> Tile | None:
        found = self.selectionModel().selectedIndexes()
        return found[0].data(TILE) if found else None

    def pick(self, tile: Tile) -> None:
        self.setCurrentIndex(self.art.index(self.art.place(tile)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        side = max(140, width // max(1, width // (TileDelegate.CELL - 14)) - 1)
        if side != self.gridSize().width():
            self.setGridSize(QSize(side, side + TileDelegate.CAPTION))
