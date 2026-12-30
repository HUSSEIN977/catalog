from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QListWidget, QListWidgetItem, QMenu, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QWidget)

import config
from services import duplicates, fingerprint
from services.duplicates import Group
from ui import theme
from ui.album_actions import to_bin
from ui.context import Context
from ui.library import show_in_explorer
from ui.widgets.common import Empty, Progress, button, column, label, row, title
from utils.text import display_artist, format_duration, format_size, plural

ROLE = Qt.ItemDataRole.UserRole


class DuplicatesPage(QWidget):
    COLUMNS = (("Leave out", 96), ("File", 250), ("Folder", 250), ("Artist", 130), ("Album", 180), ("Time", 56), ("Bitrate", 80),
               ("Format", 62), ("Size", 72))

    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db = context, context.db
        self.groups: list[Group] = []
        self.stale, self.filling = True, False
        self.wanted: int | None = None
        layout = column(self)
        self.kind = QComboBox()
        self.kind.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.kind.currentIndexChanged.connect(lambda _: self._fill())
        self.count = label("", "muted")
        self.again = button("Check again", self.check)
        layout.addLayout(row(title("Duplicates"), None, self.count, self.kind, self.again, spacing=14))
        layout.addWidget(label("Nothing is deleted here by itself. Tick Leave out to keep a copy out of organized folders.",
                               "muted"))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setObjectName("list")
        self.list.currentRowChanged.connect(self._show)
        side = QWidget()
        inner = column(side, (20, 0, 0, 0), 8)
        self.heading, self.facts = title("", 21), label("", "muted")
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setWordWrap(False)
        self.table.setHorizontalHeaderLabels([c[0] for c in self.COLUMNS])
        for index, (_, width) in enumerate(self.COLUMNS):
            self.table.setColumnWidth(index, width)
        self.table.verticalHeader().hide()
        theme.rows(self.table, 36)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self._ticked)
        remove = QShortcut(QKeySequence("Delete"), self.table, activated=self._delete, context=Qt.ShortcutContext.WidgetShortcut)
        remove.setAutoRepeat(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.different = button("These are not duplicates", self._ignore)
        inner.addWidget(self.heading)
        inner.addWidget(self.facts)
        inner.addWidget(self.table, 1)
        inner.addLayout(row(self.different, None))
        split = QSplitter()
        split.setHandleWidth(1)
        split.addWidget(self.list)
        split.addWidget(side)
        split.setSizes([330, 800])
        split.setStretchFactor(1, 1)
        self.empty = Empty("No duplicates found", "Nothing in your library looks like a second copy.")
        self.pages = QStackedWidget()
        self.pages.addWidget(split)
        self.pages.addWidget(self.empty)
        layout.addWidget(self.pages, 1)
        if not fingerprint.program():
            layout.addLayout(row(label(
                f"Matching by sound is off. To turn it on, put fpcalc.exe from Chromaprint in {config.HOME / 'tools'}.",
                "muted"), button("Chromaprint page", lambda: QDesktopServices.openUrl(QUrl(fingerprint.DOWNLOAD_PAGE)),
                                 "flat"), None))
        context.library_changed.connect(self._library_changed)

    def showEvent(self, event):
        super().showEvent(event)
        if self.stale:
            self.check()

    def _library_changed(self) -> None:
        self.stale = True
        if self.isVisible():
            self.check()

    def check(self) -> None:
        if self.progress.task:
            self.progress.task.cancel()
        self.stale = False
        self.again.setEnabled(False)

        def done(found):
            self.progress.end()
            self.again.setEnabled(True)
            if not task.cancelled.is_set():
                self.groups = found
                self._kinds()
                if self.wanted:
                    self._find_wanted()

        def failed(error):
            self.progress.end()
            self.again.setEnabled(True)
            self.context.message.emit(str(error))

        task = self.context.tasks.start(
            lambda t: duplicates.find(self.db, t.cancelled, lambda *s: t.post(self.progress.step, *s)), done, failed,
            keep_result=True)
        self.progress.begin(task, "Looking for duplicates")

    def show_album(self, album_id: int) -> None:
        """Select the first group with a song from this album, now or once the check is done."""
        self.wanted = album_id
        self._find_wanted()

    def _find_wanted(self) -> None:
        for place in range(self.list.count()):
            if any(t["album_id"] == self.wanted for t in self.list.item(place).data(ROLE).tracks):
                self.list.setCurrentRow(place)
                self.wanted = None
                return

    def _kinds(self) -> None:
        current = self.kind.currentData()
        self.kind.blockSignals(True)
        self.kind.clear()
        self.kind.addItem("All kinds", None)
        for kind in duplicates.KINDS:
            count = sum(g.kind == kind for g in self.groups)
            if count:
                self.kind.addItem(f"{kind} ({count})", kind)
        self.kind.setCurrentIndex(max(0, self.kind.findData(current)))
        self.kind.blockSignals(False)
        self._fill()

    def _fill(self, place: int = 0) -> None:
        kind = self.kind.currentData()
        shown = [g for g in self.groups if kind in (None, g.kind)]
        self.list.clear()
        for group in shown:
            lead = group.tracks[0]
            item = QListWidgetItem(f"{lead['title'] or Path(lead['path']).stem}, {display_artist(lead['artist'])}\n"
                                   f"{group.kind}, {group.confidence}%")
            item.setData(ROLE, group)
            self.list.addItem(item)
        self.count.setText(plural(len(shown), "group"))
        self.pages.setCurrentIndex(0 if shown else 1)
        if shown:
            self.list.setCurrentRow(min(place, len(shown) - 1))

    def _show(self, place: int) -> None:
        item = self.list.item(place)
        if item is None:
            return
        group: Group = item.data(ROLE)
        self.heading.setText(group.tracks[0]["title"] or "Untitled")
        self.facts.setText(f"{group.kind}, {group.confidence}% confidence")
        best = max(t["bitrate"] or 0 for t in group.tracks)
        better = len({t["bitrate"] for t in group.tracks}) > 1
        self.filling = True
        self.table.setRowCount(len(group.tracks))
        for index, track in enumerate(group.tracks):
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            tick.setCheckState(Qt.CheckState.Checked if track["leave_out"] else Qt.CheckState.Unchecked)
            tick.setData(ROLE, track)
            self.table.setItem(index, 0, tick)
            values = (Path(track["path"]).name, str(Path(track["path"]).parent), display_artist(track["artist"]), track["album"] or "",
                      format_duration(track["duration"]), f"{(track['bitrate'] or 0) // 1000} kbps", track["format"],
                      format_size(track["size"]))
            for place_, value in enumerate(values, 1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if place_ == 6 and better and track["bitrate"] == best:
                    cell.setForeground(QColor(theme.GOOD))
                    cell.setToolTip("Highest bitrate in this group")
                self.table.setItem(index, place_, cell)
        self.filling = False

    def _ticked(self, item: QTableWidgetItem) -> None:
        if self.filling or item.column() != 0:
            return
        track, on = item.data(ROLE), item.checkState() == Qt.CheckState.Checked
        duplicates.leave_out(self.db, track["id"], on)
        self.window().pages["todo"].stale = True
        for group in self.groups:
            for other in group.tracks:
                if other["id"] == track["id"]:
                    other["leave_out"] = int(on)
        group = self.list.currentItem().data(ROLE)
        if on and all(t["leave_out"] for t in group.tracks):
            self.context.message.emit("Every copy is now left out. Untick the one you want to keep.")

    def _ignore(self) -> None:
        place = self.list.currentRow()
        if place >= 0:
            group = self.list.item(place).data(ROLE)
            duplicates.ignore(self.db, group)
            self.window().pages["todo"].stale = True
            self.groups.remove(group)
            self._fill(place)

    def _delete(self) -> None:
        chosen = [self.table.item(i.row(), 0).data(ROLE) for i in self.table.selectionModel().selectedRows()]
        to_bin(self.context, self, chosen, key=True)

    def _menu(self, point) -> None:
        item = self.table.itemAt(point)
        if item:
            track, menu = self.table.item(item.row(), 0).data(ROLE), QMenu(self)
            menu.addAction("Show in File Explorer", lambda: show_in_explorer(track["path"]))
            menu.addAction("Edit tags", lambda: self.context.edit_tracks.emit([track["id"]]))
            menu.addAction("Delete", lambda: to_bin(self.context, self, [track]))
            menu.exec(self.table.viewport().mapToGlobal(point))
