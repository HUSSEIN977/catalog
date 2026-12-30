"""Turn several versions of an album into one. Everything is shown first; approving starts it."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHeaderView, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QSplitter, QTableWidget, QTableWidgetItem, QWidget)

from services import duplicates, file_writer
from services import merge as merging
from ui import theme
from ui.album_actions import start_removing
from ui.artwork_preview import show_report
from ui.context import Context
from ui.review_dialog import backup_choice, tag_steps, write_tags
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import base_title, normalize, plural

BIN, LEAVE, BOTH = "bin", "leave", "both"
ALBUM = Qt.ItemDataRole.UserRole


def finish(context: Context, window, report, songs: list[merging.Song], action: str, message: str) -> None:
    """The tags are done; now the extra copies, each only while the copy that stays is really there."""
    kept = {id(s.copies): s.track["path"] for s in songs if s.keep}
    left = [s.track for s in songs if not s.keep and Path(kept[id(s.copies)]).is_file()]
    report.failed += report.skipped
    if report.failed or report.cancelled:
        show_report(window, report, "changed", "Changed", "Merge albums")
        left = []                              # keep both copies when anything went wrong
    if left and action == BIN:
        start_removing(context, window, left)
        return
    for track in left:
        duplicates.leave_out(context.db, track["id"], True)
    context.library_changed.emit()
    if not report.failed and not report.cancelled:
        context.message.emit(message)


class MergeDialog(QDialog):
    def __init__(self, parent, context: Context, album: dict, others: list[dict] | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Merge albums")
        self.resize(1120, 720)
        self.context, self.album, self.task, self.filling = context, album, None, False
        self.songs: list[merging.Song] = []
        self.others = merging.related(context.db, album)
        layout = column(self, (22, 20, 22, 18))
        layout.addWidget(title(f"Merge into {album['title']}", 21))
        layout.addWidget(label("Tick the albums to bring in. Copies of the same song are found for you; live versions, remixes and "
                               "other recordings stay as songs of their own. Nothing changes until you approve.", "muted", wrap=True))

        side = QWidget()
        inner = column(side, (0, 0, 14, 0), 8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find an album")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._list)
        self.list = QListWidget()
        self.list.setObjectName("list")
        self.list.itemChanged.connect(self._ticked)
        inner.addWidget(self.search)
        inner.addWidget(self.list, 1)
        self.chosen = {a["id"] for a in others} if others else {a["id"] for a in self.others if a["version"] and a["shared"]}

        right = QWidget()
        inner = column(right, (14, 0, 0, 0), 10)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.currentTextChanged.connect(lambda _: self._rows())
        self.prefer, self.extra = QComboBox(), QComboBox()
        for key, text in merging.KEEP.items():
            self.prefer.addItem(text, key)
        for key, text in ((BIN, "Move them to the Recycle Bin"), (LEAVE, "Keep the files, but leave them out when organizing"),
                          (BOTH, "Keep every copy on the album")):
            self.extra.addItem(text, key)
        self.prefer.currentIndexChanged.connect(lambda _: self._plan())
        self.extra.currentIndexChanged.connect(lambda _: self._rows())
        form.addRow("Album name", self.name)
        form.addRow("When a song is there twice, keep", self.prefer)
        form.addRow("The other copies", self.extra)
        inner.addLayout(form)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Keep", "Song", "Now on", "Quality", "What happens"])
        self.table.verticalHeader().hide()
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for index, width in enumerate((52, 210, 170, 84)):
            self.table.setColumnWidth(index, width)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._keep_changed)
        inner.addWidget(self.table, 1)
        self.split = QSplitter()
        self.split.setHandleWidth(1)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(side)
        self.split.addWidget(right)
        self.split.setSizes([320, 760])
        layout.addWidget(self.split, 1)
        self.progress = Progress()
        self.progress.stop.hide()
        layout.addWidget(self.progress)
        self.backup, self.facts = backup_choice(context.db), label("", "muted")
        layout.addLayout(row(self.backup, self.facts, None, spacing=14))
        self.approve = QCheckBox("")
        self.approve.toggled.connect(lambda on: self.go.setEnabled(on and self.task is None))
        self.close_button = button("Close", self.reject)
        self.go = button("Merge", self._apply, "primary", enabled=False)
        layout.addLayout(row(self.approve, None, self.close_button, self.go))
        self._list("")
        self._plan()

    # Choosing albums ------------------------------------------------------------
    def _list(self, text: str) -> None:
        words = [normalize(w) for w in text.split()]
        shown = [a for a in self.others if (all(w in normalize(f"{a['artist']} {a['title']}") for w in words) if words else
                                            a["shared"] or a["id"] in self.chosen)]
        self.filling = True
        self.list.clear()
        for album in shown[:300]:
            item = QListWidgetItem(f"{album['title']}\n{album['artist']}, {plural(album['track_count'], 'song')}")
            item.setData(ALBUM, album["id"])
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Checked if album["id"] in self.chosen else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.filling = False

    def _ticked(self, item: QListWidgetItem) -> None:
        if not self.filling:
            (self.chosen.add if item.checkState() == Qt.CheckState.Checked else self.chosen.discard)(item.data(ALBUM))
            self._plan()

    def _plan(self) -> None:
        """Work out the merge again after the albums or the preferred copy changed."""
        typed, picked = self.name.currentText(), [a for a in self.others if a["id"] in self.chosen]
        names = list(dict.fromkeys([self.album["title"], base_title(self.album["title"]), *(a["title"] for a in picked)]))
        self.name.blockSignals(True)
        self.name.clear()
        self.name.addItems(names)
        self.name.setCurrentText(typed if typed else self.album["title"])
        self.name.blockSignals(False)
        self.songs = merging.songs(self.context.db, self.album["id"], [a["id"] for a in picked], self.prefer.currentData())
        order = {id(s): place for place, s in enumerate(self.songs)}
        self.songs.sort(key=lambda s: (order[id(s.copies[0])], not s.main))      # copies stand together
        self._rows()

    # The plan ---------------------------------------------------------------------
    def _changes(self) -> list:
        return merging.changes(self.songs, " ".join(self.name.currentText().split()), self.album["artist"],
                               self.context.db.setting("track_numbers") == "1")

    def _extras(self) -> list[dict]:
        return [s.track for s in self.songs if not s.keep]

    def _rows(self) -> None:
        extra, self.filling = self.extra.currentData(), True
        if extra == BOTH:
            for song in self.songs:
                song.keep = True
        elif all(s.keep for s in self.songs):
            merging.choose(self.songs, self.prefer.currentData())
        self.prefer.setEnabled(extra != BOTH and any(len(s.copies) > 1 for s in self.songs))
        wanted: dict[int, list] = {}
        for change in self._changes():
            wanted.setdefault(change.track["id"], []).append(change)
        self.table.setRowCount(len(self.songs))
        for index, song in enumerate(self.songs):
            track, mine = song.track, wanted.get(song.track["id"], [])
            if not song.keep:
                text = {BIN: "Same song, goes to the Recycle Bin", LEAVE: "Same song, left out when organizing"}.get(extra, "")
            elif not mine:
                text = "Stays as it is"
            else:
                number = next((c.value for c in mine if c.field == "track_no"), None)
                text = "Moves to this album" if not song.main else "Gets the new album name"
                text += f" as number {number}" if number else ""
            if Path(track["path"]).suffix.lower() not in file_writer.SUPPORTED and mine:
                text = f"{track['format']} files cannot be changed yet"
            tick = QTableWidgetItem()
            single = len(song.copies) == 1 or extra == BOTH
            tick.setFlags(Qt.ItemFlag.ItemIsEnabled if single else Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            tick.setCheckState(Qt.CheckState.Checked if song.keep else Qt.CheckState.Unchecked)
            self.table.setItem(index, 0, tick)
            quality = track["format"] + (f" {track['bitrate'] // 1000}" if track["bitrate"] else "")
            for place, value in enumerate((track["title"] or Path(track["path"]).stem, track["album"] or "", quality, text), 1):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setForeground(theme.QColor(theme.ALERT if place == 4 and not song.keep else theme.TEXT if place in (1, 4)
                                                else theme.MUTED))
                self.table.setItem(index, place, item)
        self.filling = False
        self._totals()

    def _keep_changed(self, item: QTableWidgetItem) -> None:
        if self.filling or item.column():
            return
        song, on = self.songs[item.row()], item.checkState() == Qt.CheckState.Checked
        song.keep = on
        if not any(s.keep for s in song.copies):
            song.keep = True
            self.context.message.emit("One copy of every song has to stay")
        self._rows()

    def _totals(self) -> None:
        steps, extras = [s for s in tag_steps(self._changes()) if not s["skip"]], self._extras()
        compact, action = self.backup.currentData() == "compact", self.extra.currentData()
        problem = file_writer.space_problem(steps, compact) if steps else ""
        self.approve.setChecked(False)
        parts = [f"change the tags of {plural(len(steps), 'song')}"] if steps else []
        if extras:
            parts.append(f"move {plural(len(extras), 'copy') if len(extras) == 1 else f'{len(extras):,} copies'} to the Recycle Bin"
                         if action == BIN else f"leave out {len(extras):,}")
        self.approve.setText("Yes, " + " and ".join(parts) if parts else "Tick an album on the left first" if not self.chosen
                             else "These albums are already one")
        self.approve.setEnabled(bool(parts) and not problem)
        kept = sum(s.keep for s in self.songs)
        self.facts.setText(problem or f"The album will have {plural(kept, 'song')}.")

    # Doing it ----------------------------------------------------------------------------
    def _apply(self) -> None:
        steps, action = tag_steps(self._changes()), self.extra.currentData()
        for widget in (self.split, self.backup, self.approve, self.go):
            widget.setEnabled(False)
        self.close_button.setText("Stop after this file")
        context, window = self.context, self.parent()

        def rest(report):
            self.task = None
            self.accept()
            finish(context, window, report, self.songs, action, f"{plural(report.changed, 'song')} moved to {self_name}")

        self_name = self.name.currentText()
        if not steps:
            rest(file_writer.ApplyReport())
            return

        def failed(error):
            self.task = None
            self.progress.end()
            self.close_button.setText("Close")
            QMessageBox.warning(self, "Merge albums", str(error))
            context.library_changed.emit()

        self.task = write_tags(context, steps, self.backup.currentData() == "compact", "Merge albums", self.progress.step, rest, failed)
        self.progress.begin(self.task, "Starting")

    def reject(self) -> None:
        if self.task:
            self.task.cancel()
            self.close_button.setEnabled(False)
        else:
            super().reject()

    def closeEvent(self, event):
        if self.task:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
