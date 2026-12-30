from __future__ import annotations

import subprocess
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableView

from ui import theme
from ui.album_actions import to_bin
from ui.context import Context
from utils.text import display_artist, display_list, format_duration, format_size, normalize


def show_in_explorer(path: str) -> None:
    subprocess.Popen(f'explorer /select,"{Path(path)}"')


class TrackModel(QAbstractTableModel):
    """Column title, value shown, value sorted by, width, right-aligned."""
    COLUMNS = (
        ("Title", lambda t: t["title"] or Path(t["path"]).stem, lambda t: normalize(t["title"]), 260, False),
        ("Artist", lambda t: display_artist(t["artist"]), lambda t: normalize(display_artist(t["artist"])), 190, False),
        ("Album", lambda t: t["album"] or "", lambda t: normalize(t["album"]), 210, False),
        ("Album artist", lambda t: t["album_artist"] or "", lambda t: normalize(t["album_artist"]), 120, False),
        ("Track", lambda t: str(t["track_no"] or ""), lambda t: t["track_no"] or 0, 60, True),
        ("Disc", lambda t: str(t["disc_no"] or ""), lambda t: t["disc_no"] or 0, 50, True),
        ("Released", lambda t: t["date"] or "", lambda t: t["date"] or "", 85, False),
        ("Genre", lambda t: display_list(t["genre"]), lambda t: normalize(t["genre"]), 110, False),
        ("Time", lambda t: format_duration(t["duration"]) if t["duration"] else "", lambda t: t["duration"] or 0, 62, True),
        ("Bitrate", lambda t: f"{t['bitrate'] // 1000} kbps" if t["bitrate"] else "", lambda t: t["bitrate"] or 0, 82, True),
        ("Sample rate", lambda t: f"{t['sample_rate'] / 1000:g} kHz" if t["sample_rate"] else "",
         lambda t: t["sample_rate"] or 0, 92, True),
        ("Format", lambda t: t["format"], lambda t: t["format"], 66, False),
        ("Size", lambda t: format_size(t["size"]), lambda t: t["size"], 78, True),
        ("Cover", lambda t: f"{t['art_width']}×{t['art_height']}" if t["art_hash"] else "",
         lambda t: t["art_width"] or 0, 86, True),
        ("Location", lambda t: t["path"], lambda t: t["path"].casefold(), 420, False),
    )

    def __init__(self):
        super().__init__()
        self.everything: list[dict] = []
        self.shown: list[dict] = []
        self.playing: int | None = None
        self.plain = False                    # keep one text colour, for songs on a coloured panel
        self.query, self.order = "", (-1, Qt.SortOrder.AscendingOrder)

    def set_tracks(self, tracks: list[dict]) -> None:
        for track in tracks:
            track["_find"] = normalize(" ".join(str(track[k] or "") for k in ("title", "artist", "album", "genre"))
                                       + Path(track["path"]).stem)
        self.everything = tracks
        self.filter(self.query)

    def filter(self, text: str) -> None:
        self.query = text
        words = [normalize(w) for w in text.split()]
        self.beginResetModel()
        self.shown = [t for t in self.everything if all(w in t["_find"] for w in words)]
        self._sort()
        self.endResetModel()

    def _sort(self) -> None:
        index, order = self.order
        if index >= 0:
            self.shown.sort(key=self.COLUMNS[index][2], reverse=order == Qt.SortOrder.DescendingOrder)

    def sort(self, index, order=Qt.SortOrder.AscendingOrder):
        self.layoutAboutToBeChanged.emit()
        self.order = (index, order)
        self._sort()
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.shown)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.COLUMNS[section][0]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                side = Qt.AlignmentFlag.AlignRight if self.COLUMNS[section][4] else Qt.AlignmentFlag.AlignLeft
                return side | Qt.AlignmentFlag.AlignVCenter
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        track = self.shown[index.row()]
        name, show, _, _, right = self.COLUMNS[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return show(track)
        if role == Qt.ItemDataRole.ToolTipRole:
            return track["error"] or show(track)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.DecorationRole and index.column() == 0 and track["id"] == self.playing:
            return theme.icon("sound", theme.TEXT if self.plain else theme.LABEL)
        if role == Qt.ItemDataRole.ForegroundRole:
            if name == "Liked" and show(track) == "♥":
                return QColor("#ee92ad")
            if track["id"] == self.playing and not self.plain and index.column() == 0:
                return QColor(theme.LABEL)
            if track["error"] or track["missing"]:
                return QColor(theme.ALERT)
            if not self.plain and (name != "Title" or not track["title"]):
                return QColor(theme.MUTED)
        return None


class TrackTable(QTableView):
    def __init__(self, context: Context, hearts: bool = False):
        super().__init__()
        self.context, self.tracks = context, TrackModel()
        self.hearts = hearts
        self.heart_column = len(self.tracks.COLUMNS)
        if hearts:
            self.liked = set(context.liked())
            self.tracks.COLUMNS += (("Liked", lambda t: "♥" if t["id"] in self.liked else "♡",
                                     lambda t: t["id"] in self.liked, 55, False),)
            context.liked_changed.connect(self._likes)
        self.setModel(self.tracks)
        self.setSortingEnabled(True)
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        theme.rows(self, 34)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setHighlightSections(False)
        for index, item in enumerate(TrackModel.COLUMNS):
            self.setColumnWidth(index, item[3])
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.activated.connect(lambda index: self._start(index.row()) if index.column() != self.heart_column else None)
        if hearts:
            self.clicked.connect(self._heart)
        context.player.changed.connect(self._playing)
        self._held: tuple | None = None                 # the row where the Delete key was pressed
        self.tracks.modelReset.connect(self._hold)
        self._playing()

    def _likes(self) -> None:
        self.liked = set(self.context.liked())
        self.viewport().update()

    def _heart(self, index) -> None:
        if index.column() == self.heart_column:
            self.context.toggle_like(self.tracks.shown[index.row()]["id"])

    def _playing(self) -> None:
        track = self.context.player.track
        now = track["id"] if track else None
        if now != self.tracks.playing:
            self.tracks.playing = now
            self.viewport().update()

    def play(self, place: int = 0) -> None:
        """Play the songs in view, from this one on."""
        self.context.player.play(list(self.tracks.shown), place)

    def _start(self, place: int) -> None:
        """A double-click plays the whole list from here, or only this song."""
        if self.context.db.setting("double_click") == "song":
            self.context.player.play([self.tracks.shown[place]])
        else:
            self.play(place)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            chosen = self.chosen()
            if chosen and not event.isAutoRepeat():              # holding the key down deletes once
                rows, gone = self.selectionModel().selectedRows(), {t["id"] for t in chosen}
                self._held = (min(i.row() for i in rows), gone, {t["id"] for t in self.tracks.shown} - gone)
                to_bin(self.context, self, chosen, key=True)
        else:
            super().keyPressEvent(event)

    def _hold(self) -> None:
        """After the Delete key, choose the song that took the place of the deleted one."""
        if not self._held:
            return
        place, gone, rest = self._held
        now = {t["id"] for t in self.tracks.shown}
        if now & gone and now - gone <= rest:
            return                                       # not deleted yet
        self._held = None
        if now and now <= rest:
            QTimer.singleShot(0, self, lambda: self.tracks.shown and self.selectRow(min(place, len(self.tracks.shown) - 1)))

    def chosen(self) -> list[dict]:
        return [self.tracks.shown[i.row()] for i in self.selectionModel().selectedRows() if i.row() < len(self.tracks.shown)]

    def _album(self, track: dict) -> None:
        if track["album_id"]:
            self.context.show_album.emit(track["album_id"])

    def _menu(self, point) -> None:
        index = self.indexAt(point)
        if not index.isValid():
            return
        track, menu = self.tracks.shown[index.row()], QMenu(self)
        menu.addAction("Play", lambda: self.play(index.row())).setEnabled(not (track["error"] or track["missing"]))
        menu.addAction("Play after the current songs", lambda: self.context.player.add(chosen))
        menu.addSeparator()
        menu.addAction("Open album", lambda: self._album(track)).setEnabled(bool(track["album_id"]))
        menu.addAction("Change cover", lambda: self.context.show_artwork.emit(track["album_id"])).setEnabled(
            bool(track["album_id"]))
        rows = {i.row() for i in self.selectionModel().selectedRows()} | {index.row()}
        chosen = [self.tracks.shown[r] for r in sorted(rows)]
        menu.addAction("Edit tags", lambda: self.context.edit_tracks.emit([t["id"] for t in chosen])).setEnabled(
            not any(t["error"] or t["missing"] for t in chosen))
        menu.addAction("Lyrics", lambda: self.context.show_lyrics.emit(track["id"])).setEnabled(
            not (track["error"] or track["missing"]))
        menu.addAction("Show in File Explorer", lambda: show_in_explorer(track["path"])).setEnabled(
            not track["missing"])
        menu.addSeparator()
        text = "Delete song" if len(chosen) == 1 else f"Delete {len(chosen):,} songs"
        menu.addAction(text, lambda: to_bin(self.context, self, chosen)).setEnabled(any(not t["missing"] for t in chosen))
        menu.exec(self.viewport().mapToGlobal(point))
