"""Choose lyrics found online: for one song, or for many at once."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLineEdit, QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem

from services import file_writer, lyrics, lyrics_search
from services.lyrics_search import CLOSE, Found
from ui.artwork_preview import show_report
from ui.context import Context
from ui.widgets.common import button, column, label, row, title
from utils.text import base_title, display_artist, format_duration, plural, split_artists


class _Results(QDialog):
    """A table of found lyrics with the text of the selected one beside it."""

    def __init__(self, parent, context: Context, heading: str, headers: tuple[tuple[str, int], ...]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.context, self.found = context, []
        self.setWindowTitle(heading)
        self.resize(1120, 680)
        self.body = column(self, (22, 20, 22, 18))
        self.body.addWidget(title(heading, 21))
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels([name for name, _ in headers])
        for index, (_, width) in enumerate(headers):
            self.table.setColumnWidth(index, width)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(lambda place, *_: self._preview(place))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.split = QSplitter()
        self.split.addWidget(self.table)
        self.split.addWidget(self.text)
        self.split.setSizes([760, 320])

    def _fill(self, found: list[Found]) -> None:
        self.found = found
        self.text.clear()
        self.table.setRowCount(len(found))
        for index, item in enumerate(found):
            for place, value in enumerate(self._cells(item)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.table.setItem(index, place, cell)
        if found:
            self.table.setCurrentCell(0, 0)
            self._preview(0)

    def _cells(self, item: Found) -> tuple:
        raise NotImplementedError

    def _preview(self, place: int) -> None:
        if 0 <= place < len(self.found):
            self.text.setPlainText(self.found[place].text)


def kind_name(item: Found) -> str:
    if not item.synced:
        return "Plain"
    return "Synced" if item.gap is not None and item.gap <= CLOSE else "Synced, check times"


def save_found(context: Context, items: list[Found], progress, done, failed):
    """Write approved lyrics as files beside their songs, in the background."""
    steps = [{"path": item.track["path"], "item": item} for item in items]
    db, batch = context.db, file_writer.new_batch()

    def work(task):
        return file_writer.run_batch(
            steps, lambda step: lyrics.save(db, step["item"].track, lyrics.parse(step["item"].text), batch), task.cancelled,
            lambda *step: task.post(progress, *step))

    return context.tasks.start(work, done, failed, critical=True)


class FindDialog(_Results):
    def __init__(self, parent, context: Context, track: dict, use):
        super().__init__(parent, context, "Find lyrics online",
                         (("Title", 210), ("Artist", 150), ("Album", 170), ("Time", 56), ("Type", 130), ("Match", 60)))
        self.track, self.use, self.task = track, use, None
        self.artist = QLineEdit(next(iter(split_artists(track["artist"])), ""))
        self.name = QLineEdit(base_title(track["title"]))
        self.body.addLayout(row(label("Artist"), self.artist, label("Title"), self.name, button("Search", self.search)))
        self.body.addWidget(self.split, 1)
        self.status = label("", "muted")
        self.go = button("Use these lyrics", self._use, "primary", enabled=False)
        self.go.setDefault(False)
        self.body.addLayout(row(self.status, None, button("Close", self.reject), self.go))
        for box in (self.artist, self.name):
            box.returnPressed.connect(self.search)
        self.search()

    def search(self) -> None:
        if self.task:
            self.task.cancel()
        name, artist = self.name.text().strip(), self.artist.text().strip()
        self.go.setEnabled(False)
        self.status.setText("Searching LRCLIB")

        def done(found):
            if task is self.task:
                self.task = None
                self._fill(found)
                self.go.setEnabled(bool(found))
                self.status.setText(f"Your song is {format_duration(self.track['duration'])} long." if found else
                                    "No lyrics found. Try a shorter title or another spelling.")

        def failed(error):
            if task is self.task:
                self.task = None
                self.status.setText(str(error))

        task = self.task = self.context.tasks.start(
            lambda t: lyrics_search.search(self.context.http, self.track, name, artist, t.cancelled), done, failed)

    def _cells(self, item: Found) -> tuple:
        return (item.title, item.artist, item.album, format_duration(item.duration) if item.duration else "",
                kind_name(item), f"{item.score}%")

    def _use(self) -> None:
        place = self.table.currentRow()
        if place >= 0:
            self.use(self.found[place])
            self.accept()

    def done(self, result: int) -> None:
        if self.task:
            self.task.cancel()
            self.task = None
        super().done(result)


class FoundDialog(_Results):
    def __init__(self, parent, context: Context, found: list[Found], checked: int):
        super().__init__(parent, context, f"Lyrics found for {len(found):,} of {plural(checked, 'song')}",
                         (("Your song", 270), ("Found as", 270), ("Type", 130), ("Match", 60)))
        self.body.addWidget(label("Nothing is saved yet. Close matches are ticked. Ticked lyrics are saved as files beside "
                                  "their songs; the songs themselves are not changed.", "muted", wrap=True))
        self.body.addWidget(self.split, 1)
        self.go = button("Save ticked lyrics", self._save, "primary")
        self.body.addLayout(row(button("Tick all", lambda: self._tick(True)), button("Untick all", lambda: self._tick(False)),
                                None, button("Close", self.reject), self.go))
        self._fill(found)
        for index, item in enumerate(found):
            cell = self.table.item(index, 0)
            cell.setFlags(cell.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            cell.setCheckState(Qt.CheckState.Checked if item.ticked else Qt.CheckState.Unchecked)
        self.table.itemChanged.connect(lambda _: self._count())
        self._count()

    def _cells(self, item: Found) -> tuple:
        return (f"{item.track['title']}, {display_artist(item.track['artist'])}", f"{item.title}, {item.artist}",
                kind_name(item), f"{item.score}%")

    def _chosen(self) -> list[Found]:
        return [item for index, item in enumerate(self.found)
                if self.table.item(index, 0).checkState() == Qt.CheckState.Checked]

    def _tick(self, on: bool) -> None:
        self.table.blockSignals(True)
        for index in range(len(self.found)):
            self.table.item(index, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self.table.viewport().update()
        self._count()

    def _count(self) -> None:
        count = len(self._chosen())
        self.go.setText(f"Save lyrics for {plural(count, 'song')}" if count else "Save ticked lyrics")
        self.go.setEnabled(count > 0)

    def _save(self) -> None:
        parent, context, chosen = self.parent(), self.context, self._chosen()

        def done(report):
            parent.progress.end()
            show_report(parent, report, "saved", "Saved lyrics for", "Lyrics")
            context.library_changed.emit()

        def failed(error):
            parent.progress.end()
            context.message.emit(str(error))

        parent.progress.begin(save_found(context, chosen, parent.progress.step, done, failed), "Saving lyrics")
        self.accept()
