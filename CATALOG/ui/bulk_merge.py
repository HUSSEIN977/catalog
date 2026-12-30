"""Merge many albums in one go: every album that is there in several editions, each set on its own line."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHeaderView, QMessageBox, QSplitter, QTableWidget,
                               QTableWidgetItem)

from services import file_writer
from services import merge as merging
from ui import theme
from ui.context import Context
from ui.merge_dialog import BIN, BOTH, LEAVE, finish
from ui.review_dialog import backup_choice, tag_steps, write_tags
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import base_title, plural

NAME = 1


def _table(*columns: tuple[str, int]) -> QTableWidget:
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels([name for name, _ in columns])
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.verticalHeader().hide()
    table.setWordWrap(False)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    for index, (_, width) in enumerate(columns):
        table.setColumnWidth(index, width)
    table.horizontalHeader().setSectionResizeMode(len(columns) - 1, QHeaderView.ResizeMode.Stretch)
    return table


class BulkMergeDialog(QDialog):
    def __init__(self, parent, context: Context, sets: list[list[dict]]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Merge albums")
        self.resize(1120, 740)
        self.context, self.sets, self.task, self.filling = context, sets, None, False
        self.names = [albums[0]["title"] for albums in sets]
        self.ticked = set(range(len(sets)))
        self.songs: list[list[merging.Song]] = [[] for _ in sets]
        layout = column(self, (22, 20, 22, 18))
        layout.addWidget(title("Merge albums", 21))
        layout.addWidget(label(f"{plural(len(sets), 'album')} in your library {'is' if len(sets) == 1 else 'are'} there in several editions. "
                               "Untick what should stay apart, or double-click a name to change it. Nothing changes until you approve.",
                               "muted", wrap=True))
        self.prefer, self.extra, self.naming = QComboBox(), QComboBox(), QComboBox()
        for key, text in merging.KEEP.items():
            self.prefer.addItem(text, key)
        for key, text in ((BIN, "Move them to the Recycle Bin"), (LEAVE, "Keep the files, but leave them out when organizing"),
                          (BOTH, "Keep every copy on the album")):
            self.extra.addItem(text, key)
        self.naming.addItem("The edition with the most songs", "most")
        self.naming.addItem("Without edition notes, such as Deluxe", "plain")
        self.prefer.currentIndexChanged.connect(lambda _: self._plan())
        self.extra.currentIndexChanged.connect(lambda _: self._plan())
        self.naming.currentIndexChanged.connect(lambda _: self._rename())
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.addRow("Name the album after", self.naming)
        form.addRow("When a song is there twice, keep", self.prefer)
        form.addRow("The other copies", self.extra)
        layout.addLayout(form)
        layout.addLayout(row(button("Tick all", lambda: self._tick(True)), button("Untick all", lambda: self._tick(False)), None))
        self.table = _table(("", 34), ("Album after the merge", 290), ("Artist", 170), ("Songs", 60), ("Copies", 64), ("Made from", 300))
        self.table.itemChanged.connect(self._changed)
        self.table.currentCellChanged.connect(lambda place, *_: self._detail(place))
        self.detail = _table(("Song", 280), ("Now on", 280), ("Quality", 90), ("What happens", 260))
        self.detail.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.table)
        self.split.addWidget(self.detail)
        self.split.setSizes([330, 170])
        layout.addWidget(self.split, 1)
        self.progress = Progress()
        self.progress.stop.hide()
        layout.addWidget(self.progress)
        self.backup, self.facts = backup_choice(context.db), label("", "muted")
        self.backup.currentIndexChanged.connect(lambda _: self._totals())
        layout.addLayout(row(self.backup, self.facts, None, spacing=14))
        self.approve = QCheckBox("")
        self.approve.toggled.connect(lambda on: self.go.setEnabled(on and self.task is None))
        self.close_button = button("Close", self.reject)
        self.go = button("Merge", self._apply, "primary", enabled=False)
        layout.addLayout(row(self.approve, None, self.close_button, self.go))
        self._plan()
        self.table.setCurrentCell(0, NAME)

    # The plan -------------------------------------------------------------------
    def _plan(self) -> None:
        """Work out every set again after a choice above the table changed."""
        both = self.extra.currentData() == BOTH
        self.prefer.setEnabled(not both)
        for place, albums in enumerate(self.sets):
            self.songs[place] = found = merging.songs(self.context.db, albums[0]["id"], [a["id"] for a in albums[1:]],
                                                      self.prefer.currentData())
            if both:
                for song in found:
                    song.keep = True
        self._fill()

    def _rename(self) -> None:
        plain = self.naming.currentData() == "plain"
        self.names = [base_title(a[0]["title"]) if plain else a[0]["title"] for a in self.sets]
        self._fill()

    def _tick(self, on: bool) -> None:
        self.ticked = set(range(len(self.sets))) if on else set()
        self._fill()

    def _fill(self) -> None:
        self.filling = True
        self.table.setRowCount(len(self.sets))
        for place, albums in enumerate(self.sets):
            songs = self.songs[place]
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            tick.setCheckState(Qt.CheckState.Checked if place in self.ticked else Qt.CheckState.Unchecked)
            self.table.setItem(place, 0, tick)
            made = ", ".join(f"{a['title']} ({a['track_count']})" for a in albums)
            values = (self.names[place], albums[0]["artist"], str(sum(s.keep for s in songs)),
                      str(sum(not s.keep for s in songs) or ""), made)
            for index, value in enumerate(values, NAME):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if index != NAME:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    item.setForeground(theme.QColor(theme.MUTED))
                self.table.setItem(place, index, item)
        self.filling = False
        self._detail(self.table.currentRow())
        self._totals()

    def _changed(self, item: QTableWidgetItem) -> None:
        if self.filling:
            return
        place = item.row()
        if item.column() == 0:
            (self.ticked.add if item.checkState() == Qt.CheckState.Checked else self.ticked.discard)(place)
        elif item.column() == NAME:
            self.names[place] = " ".join(item.text().split()) or self.sets[place][0]["title"]
            self.filling = True
            item.setText(self.names[place])
            self.filling = False
            self._detail(place)
        self._totals()

    def _changes(self, place: int) -> list:
        return merging.changes(self.songs[place], self.names[place], self.sets[place][0]["artist"],
                               self.context.db.setting("track_numbers") == "1")

    def _detail(self, place: int) -> None:
        songs = self.songs[place] if 0 <= place < len(self.songs) else []
        moved = {c.track["id"] for c in self._changes(place)} if songs else set()
        self.detail.setRowCount(len(songs))
        for index, song in enumerate(songs):
            track = song.track
            text = ({BIN: "Same song, goes to the Recycle Bin", LEAVE: "Same song, left out when organizing"}.get(self.extra.currentData(), "")
                    if not song.keep else "Moves to this album" if track["id"] in moved else "Stays as it is")
            quality = track["format"] + (f" {track['bitrate'] // 1000}" if track["bitrate"] else "")
            for column_, value in enumerate((track["title"] or Path(track["path"]).stem, track["album"] or "", quality, text)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setForeground(theme.QColor(theme.ALERT if column_ == 3 and not song.keep else theme.TEXT if column_ == 0 else theme.MUTED))
                self.detail.setItem(index, column_, item)

    def _wanted(self) -> tuple[list[dict], list[merging.Song]]:
        places = sorted(self.ticked)
        return (tag_steps([c for p in places for c in self._changes(p)]), [s for p in places for s in self.songs[p]])

    def _totals(self) -> None:
        steps, songs = self._wanted()
        steps, extras = [s for s in steps if not s["skip"]], sum(not s.keep for s in songs)
        compact = self.backup.currentData() == "compact"
        problem = file_writer.space_problem(steps, compact) if steps else ""
        self.approve.setChecked(False)
        parts = [f"change the tags of {plural(len(steps), 'song')}"] if steps else []
        if extras:
            copies = "1 copy" if extras == 1 else f"{extras:,} copies"
            parts.append(f"move {copies} to the Recycle Bin" if self.extra.currentData() == BIN else f"leave out {copies}")
        self.approve.setText("Yes, " + " and ".join(parts) if parts else "Tick an album first")
        self.approve.setEnabled(bool(parts) and not problem)
        self.facts.setText(problem or f"{plural(sum(len(self.sets[p]) for p in self.ticked), 'album')} become {len(self.ticked):,}.")

    # Doing it -----------------------------------------------------------------------
    def _apply(self) -> None:
        steps, songs = self._wanted()
        action, count = self.extra.currentData(), len(self.ticked)
        for widget in (self.split, self.backup, self.approve, self.go, self.prefer, self.extra, self.naming):
            widget.setEnabled(False)
        self.close_button.setText("Stop after this file")
        context, window = self.context, self.parent()

        def rest(report):
            self.task = None
            self.accept()
            finish(context, window, report, songs, action, f"Merged into {plural(count, 'album')}")

        def failed(error):
            self.task = None
            self.progress.end()
            QMessageBox.warning(self, "Merge albums", str(error))
            context.library_changed.emit()
            super(BulkMergeDialog, self).reject()

        if steps:
            self.task = write_tags(context, steps, self.backup.currentData() == "compact", "Merge albums", self.progress.step, rest, failed)
            self.progress.begin(self.task, "Starting")
        else:
            rest(file_writer.ApplyReport())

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


def merge_many(context: Context, parent) -> None:
    """Look for albums in several editions and show them together."""
    window = parent.window()

    def done(sets):
        if sets:
            BulkMergeDialog(window, context, sets).open()
        else:
            context.message.emit("No album is there in several editions. To merge others, choose them under Covers.")

    context.tasks.start(lambda _: merging.sets(context.db), done, lambda error: context.message.emit(str(error)))
