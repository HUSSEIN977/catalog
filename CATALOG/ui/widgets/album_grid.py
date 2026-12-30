"""Albums as covers or as rows. Only visible albums are painted, so thousands stay quick."""
from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListView, QMenu, QStyle, QStyledItemDelegate

from ui import theme
from ui.album_actions import delete_albums, fill_menu, merge_chosen
from ui.context import Context
from ui.widgets.common import paint_cover
from utils.text import normalize, plural

ALBUM = Qt.ItemDataRole.UserRole


class AlbumModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.everything: list[dict] = []
        self.shown: list[dict] = []
        self.query = ""

    def set_albums(self, albums: list[dict]) -> None:
        self.everything = albums
        for album in albums:
            album["_find"] = normalize(f"{album['artist']} {album['title']}")
        self.filter(self.query)

    def filter(self, text: str) -> None:
        self.query = text
        words = [normalize(w) for w in text.split()]
        self.beginResetModel()
        self.shown = [a for a in self.everything if all(w in a["_find"] for w in words)]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.shown)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        album = self.shown[index.row()]
        if role == ALBUM:
            return album
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
            return album["name"] if "name" in album else f"{album['title']}\n{album['artist']}" + (f"\nColor group: {album['vinyl_genre']}" if "vinyl_genre" in album else "")      # the wall of artists
        return None


class AlbumDelegate(QStyledItemDelegate):
    CELL, CAPTION, ROW = 182, 62, 60

    def __init__(self, view: "AlbumGrid", context: Context):
        super().__init__(view)
        self.view, self.covers = view, context.covers

    def sizeHint(self, option, index):
        return self.view.cell if self.view.as_grid else QSize(200, self.ROW)

    def paint(self, painter: QPainter, option, index):
        album = index.data(ALBUM)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        chosen = bool(option.state & QStyle.StateFlag.State_Selected) and (
            self.view.picking or len(self.view.selectionModel().selectedIndexes()) > 1)
        current = chosen or bool(option.state & QStyle.StateFlag.State_HasFocus) and not self.view.picking
        painter.save()
        if self.view.as_grid:
            cell = option.rect.adjusted(8, 8, -8, -4)
            cover = QRectF(cell.left(), cell.top(), cell.width(), cell.width())
            text = QRect(cell.left(), int(cover.bottom()) + 8, cell.width(), 20)
            detail = text.translated(0, 20)
        else:
            if hover:
                painter.fillRect(option.rect, QColor(255, 255, 255, 24))
            cell = option.rect.adjusted(8, 6, -12, -6)
            cover = QRectF(cell.left(), cell.top(), cell.height(), cell.height())
            text = QRect(int(cover.right()) + 14, cell.top() + 4, cell.width() - int(cover.width()) - 120, 20)
            detail = text.translated(0, 20)
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(theme.body(12))
            painter.drawText(QRect(cell.right() - 100, cell.top(), 100, cell.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             plural(album["track_count"], "song"))
        vinyl = album.get("vinyl_color") if self.view.as_grid else None
        if vinyl:
            size = cover.width()
            disk = QRectF(cover.left() + size * .22, cover.top() + size * .11, size * .78, size * .78)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(vinyl), 2))
            painter.setBrush(QColor("#181719"))
            painter.drawEllipse(disk.adjusted(1, 1, -1, -1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#414047"), 1))
            for ratio in (.06, .13, .2):
                gutter = disk.width() * ratio
                painter.drawEllipse(disk.adjusted(gutter, gutter, -gutter, -gutter))
            cover.setWidth(size * .72)
            cover.setHeight(size * .72)
            cover.translate(0, size * .14)
        paint_cover(painter, cover, self.covers.get(album["cover"]), album["color"])
        if vinyl:
            painter.fillRect(QRectF(cover.left(), cover.top(), 4, cover.height()), QColor(vinyl))
        if current or (hover and self.view.as_grid):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(theme.LABEL if current else theme.MUTED), 4 if chosen else 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(cover.adjusted(-3, -3, 3, 3), 7, 7)
        line = album["artist"] + (f", {album['year']}" if album["year"] else "")
        for font, color, box, value in ((theme.body(13, theme.QFont.Weight.DemiBold), theme.TEXT, text, album["title"]),
                                        (theme.body(12), theme.MUTED, detail, line)):
            painter.setFont(font)
            painter.setPen(QColor(color))
            value = QFontMetrics(font).elidedText(value, Qt.TextElideMode.ElideRight, box.width())
            painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
                             | Qt.AlignmentFlag.AlignVCenter, value)
        if vinyl:
            badge = detail.translated(0, 17)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(vinyl))
            painter.drawEllipse(QRectF(badge.left(), badge.center().y() - 3, 7, 7))
            painter.setPen(QColor(theme.MUTED))
            font = theme.body(11)
            painter.setFont(font)
            text = QFontMetrics(font).elidedText(album["vinyl_genre"], Qt.TextElideMode.ElideRight, max(0, badge.width() - 12))
            painter.drawText(badge.adjusted(12, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


class AlbumGrid(QListView):
    chosen = Signal(int)

    def __init__(self, context: Context):
        super().__init__()
        self.context, self.as_grid, self.one_row = context, True, False
        self.cell = QSize(AlbumDelegate.CELL, AlbumDelegate.CELL + AlbumDelegate.CAPTION)
        self.albums = AlbumModel()
        self.setModel(self.albums)
        self.setItemDelegate(AlbumDelegate(self, context))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(28)
        self.setUniformItemSizes(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.picking = False                       # a click chooses an album instead of opening it
        self._held: tuple | None = None
        self.albums.modelReset.connect(self._hold)
        self.clicked.connect(self._choose)
        self.activated.connect(self._choose)
        self._repaint = QTimer(self, singleShot=True, interval=25)
        self._repaint.timeout.connect(self.viewport().update)
        context.covers.ready.connect(lambda _: self._repaint.isActive() or self._repaint.start())
        self.show_as_grid(True)

    def _choose(self, index) -> None:
        if self.picking or QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return
        # Enter and double-click fire both signals; the repeat is ignored.
        if index.isValid() and not getattr(self, "_opening", False):
            self._opening = True
            QTimer.singleShot(250, lambda: setattr(self, "_opening", False))
            self.chosen.emit(index.data(ALBUM)["id"])

    def contextMenuEvent(self, event):
        index = self.indexAt(event.pos())
        if index.isValid():
            menu, chosen = QMenu(self), self.chosen_albums()
            if len(chosen) > 1 and index.data(ALBUM)["id"] in {a["id"] for a in chosen}:
                menu.addAction(f"Merge {len(chosen):,} albums", lambda: merge_chosen(self.context, self, chosen))
                menu.addAction(f"Delete {len(chosen):,} albums", lambda: delete_albums(self.context, self, chosen))
            else:
                fill_menu(menu, self.context, self, index.data(ALBUM))
            menu.exec(event.globalPos())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            chosen = self.chosen_albums() or ([self.currentIndex().data(ALBUM)] if self.currentIndex().isValid() and not self.picking else [])
            if chosen and not event.isAutoRepeat():
                self.delete(chosen)
        else:
            super().keyPressEvent(event)

    def pick(self, on: bool) -> None:
        self.picking = on
        self.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection if on else QAbstractItemView.SelectionMode.ExtendedSelection)
        self.clearSelection()

    def chosen_albums(self) -> list[dict]:
        return [i.data(ALBUM) for i in sorted(self.selectionModel().selectedIndexes(), key=lambda i: i.row())]

    def delete(self, chosen: list[dict]) -> None:
        rows = [self.albums.shown.index(a) for a in chosen]
        self._held = (min(rows), {a["id"] for a in chosen})
        delete_albums(self.context, self, chosen, key=True)

    def _hold(self) -> None:
        """After the Delete key, go on from the album that took its place."""
        if self._held and not self._held[1] & {a["id"] for a in self.albums.shown}:
            place, self._held = self._held[0], None
            if self.albums.shown and not self.picking:
                QTimer.singleShot(0, self, lambda: self.albums.shown and self.setCurrentIndex(
                    self.albums.index(min(place, len(self.albums.shown) - 1))))

    def show_as_grid(self, grid: bool) -> None:
        self.as_grid = grid
        self.setViewMode(QListView.ViewMode.IconMode if grid else QListView.ViewMode.ListMode)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(grid)
        self.setGridSize(self.cell if grid else QSize())
        self._fit()
        self.scheduleDelayedItemsLayout()

    def single_row(self) -> None:
        self.one_row = True
        self.setWrapping(False)
        self.setFixedHeight(self.cell.height() + 14)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _fit(self) -> None:
        """Widen the covers a little so each row fills the page."""
        if self.as_grid and not self.one_row:
            width = self.viewport().width()
            side = max(120, width // max(1, width // (AlbumDelegate.CELL - 14)) - 1)
            if side != self.cell.width():
                self.cell = QSize(side, side + AlbumDelegate.CAPTION)
                self.setGridSize(self.cell)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
