"""Delete the songs in a list, or everything that is not in it. The list decides, you approve once."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QFileDialog, QMessageBox, QTableView)

from services import song_list
from services.song_list import Match
from ui import theme
from ui.album_actions import start_removing
from ui.context import Context
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import display_artist, format_size, plural

LISTED, OTHERS = "listed", "others"
FULL = 5_000_000_000


class Ticks(QAbstractTableModel):
    HEADERS = ("", "Song", "Artist", "Album", "Match", "In the list as", "File")

    def __init__(self):
        super().__init__()
        self.everything: list[Match] = []
        self.rows: list[Match] = []
        self.ticked: set[int] = set()

    def show(self, rows: list[Match]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def tick(self, on: bool) -> None:
        ids = {m.track["id"] for m in self.rows}
        self.ticked = self.ticked | ids if on else self.ticked - ids
        self.dataChanged.emit(self.index(0, 0), self.index(max(0, len(self.rows) - 1), len(self.HEADERS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.HEADERS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return None

    def flags(self, index):
        return super().flags(index) | (Qt.ItemFlag.ItemIsUserCheckable if index.column() == 0 else Qt.ItemFlag.NoItemFlags)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        match, place = self.rows[index.row()], index.column()
        track, on = match.track, match.track["id"] in self.ticked
        if role == Qt.ItemDataRole.CheckStateRole and place == 0:
            return Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return ("", track["title"] or Path(track["path"]).stem, display_artist(track["artist"]), track["album"] or "",
                    f"{match.score}%" if match.entry else "", match.entry["line"] if match.entry else "Not in the list",
                    track["path"])[place]
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor(theme.TEXT if place == 1 and on else theme.MUTED)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole:
            return False
        track = self.rows[index.row()].track["id"]
        (self.ticked.add if Qt.CheckState(value) == Qt.CheckState.Checked else self.ticked.discard)(track)
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), len(self.HEADERS) - 1))
        return True


class ListDialog(QDialog):
    def __init__(self, parent, context: Context, path: str, found: song_list.SongList):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Delete songs from a list")
        self.resize(1120, 720)
        self.context, self.found, self.mode, self.task, self.matching = context, found, "", None, None
        self.inside: list[Match] = []
        self.outside: list[Match] = []
        layout = column(self, (22, 20, 22, 18))
        layout.addWidget(title("Delete songs from a list", 21))
        self.about = label("", "muted", wrap=True)
        layout.addWidget(self.about)
        self.name = f"{Path(path).name} has {plural(len(found.entries), 'song')}."
        self.modes, group = {}, QButtonGroup(self)
        for key in (LISTED, OTHERS):
            self.modes[key] = item = button("", lambda k=key: self._mode(k), "filter", enabled=False)
            item.setCheckable(True)
            group.addButton(item)
        self.status = QComboBox()
        self.status.setAccessibleName("Which rows of the list to use")
        self.status.addItem("Every row of the list", None)
        for value in found.statuses:
            self.status.addItem(f"Only rows marked {value}" if value else "Only rows without a mark", value)
        self.status.setVisible(bool(found.statuses))
        self.status.currentIndexChanged.connect(lambda _: self._match())
        layout.addLayout(row(*self.modes.values(), None, self.status))
        self.model, self.table = Ticks(), QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        theme.rows(self.table, 34)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        for index, width in enumerate((34, 240, 180, 190, 64, 280, 420)):
            self.table.setColumnWidth(index, width)
        self.model.dataChanged.connect(lambda *_: self._count())
        self.unsure = button("Show only unsure ones", self._show, "filter")
        self.unsure.setCheckable(True)
        layout.addLayout(row(button("Tick all shown", lambda: self.model.tick(True)),
                             button("Untick all shown", lambda: self.model.tick(False)), self.unsure, None))
        layout.addWidget(self.table, 1)
        self.progress = Progress()
        self.progress.stop.hide()
        layout.addWidget(self.progress)
        self.facts = label("", "muted", wrap=True)
        layout.addWidget(self.facts)
        self.close_button = button("Close", self.reject)
        self.go = button("Delete", self._apply, "primary", enabled=False)
        self.go.setAutoDefault(False)
        layout.addLayout(row(None, self.close_button, self.go))
        self._match()

    def _match(self) -> None:
        if self.matching:
            self.matching.cancel()
        wanted = self.status.currentData()
        entries = [e for e in self.found.entries if wanted is None or e["status"] == wanted]
        for item in self.modes.values():
            item.setEnabled(False)
        self.go.setEnabled(False)

        def done(result):
            if task is not self.matching:
                return
            self.matching = None
            self.progress.end()
            self.inside, self.outside, lost = result
            sure = sum(m.sure for m in self.inside)
            self.about.setText(f"{self.name} {sure:,} of them {'is' if sure == 1 else 'are'} in your library" + (
                f", {len(lost):,} {'is' if len(lost) == 1 else 'are'} not." if lost else ".") + " Nothing has been deleted yet.")
            self.modes[LISTED].setText(f"Delete the songs in the list ({sure:,})")
            others = sum(m.score == 0 for m in self.outside)
            self.modes[OTHERS].setText(f"Keep the songs in the list, delete the others ({others:,})")
            self.modes[LISTED].setEnabled(bool(self.inside))
            self.modes[OTHERS].setEnabled(bool(self.outside) and sure > 0)      # a list that fits nothing must not empty the library
            self._mode(self.mode if self.mode and self.modes[self.mode].isEnabled() else "")

        def failed(error):
            if task is self.matching:
                self.matching = None
                self.progress.end()
                self.about.setText(str(error))

        task = self.matching = self.context.tasks.start(
            lambda t: song_list.match(self.context.db, entries, t.cancelled, lambda *s: t.post(self.progress.step, *s)), done, failed)
        self.progress.begin(task, "Finding these songs in your library")

    def _mode(self, mode: str) -> None:
        self.mode = mode
        self.model.everything = {LISTED: self.inside, OTHERS: self.outside}.get(mode, [])
        self.model.ticked = {m.track["id"] for m in self.model.everything if (m.sure if mode == LISTED else m.score == 0)}
        self.unsure.setChecked(False)
        self._show()

    def _show(self) -> None:
        doubtful = (lambda m: not m.sure) if self.mode == LISTED else (lambda m: m.score > 0)
        self.unsure.setEnabled(any(doubtful(m) for m in self.model.everything))
        self.model.show([m for m in self.model.everything if not self.unsure.isChecked() or doubtful(m)])
        self._count()

    def _chosen(self) -> list[dict]:
        return [m.track for m in self.model.everything if m.track["id"] in self.model.ticked]

    def _count(self) -> None:
        chosen = self._chosen()
        size = sum(t["size"] for t in chosen)
        left = len(self.model.everything) - len(chosen)
        if not self.mode:
            text = "Choose what this list is: the songs to delete, or the songs to keep."
        else:
            text = f"{format_size(size)} goes to the Recycle Bin." if chosen else "Nothing is ticked."
            if left:
                text += f" {plural(left, 'song')} not ticked, because the match is unsure or you unticked them."
            if size > FULL:
                text += " That is a lot for the Recycle Bin: Windows may drop its oldest files to make room."
        self.facts.setText(text)
        self.go.setText(f"Delete {plural(len(chosen), 'song')}" if chosen else "Delete")
        self.go.setEnabled(bool(chosen) and self.task is None)

    def _apply(self) -> None:
        chosen = self._chosen()
        total = self.context.db.value("SELECT COUNT(*) FROM tracks WHERE missing=0")
        if len(chosen) > total / 2:
            answer = QMessageBox.warning(self, "Delete songs from a list", f"This deletes {len(chosen):,} of your {total:,} songs. "
                                         "Is that what you want?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
        for item in (self.table, self.status, self.unsure, *self.modes.values(), self.go):
            item.setEnabled(False)
        self.close_button.setText("Stop after this file")

        def after(_):
            self.task = None
            self.accept()

        self.task = start_removing(self.context, self.parent(), chosen, after, self.progress.step)
        self.progress.begin(self.task, "Starting")

    def reject(self) -> None:
        if self.task:
            self.task.cancel()
            self.close_button.setEnabled(False)
            return
        if self.matching:
            self.matching.cancel()
            self.matching = None
        super().reject()

    def closeEvent(self, event):
        if self.task:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def choose_list(context: Context, parent) -> None:
    window = parent.window()
    path, _ = QFileDialog.getOpenFileName(window, "Choose a list of songs", context.db.setting("delete_list"), song_list.FILES)
    if not path:
        return
    try:
        found = song_list.read(path)
    except (OSError, ValueError) as error:
        QMessageBox.warning(window, "Delete songs from a list", str(error))
        return
    context.db.set_setting("delete_list", path)
    ListDialog(window, context, path, found).open()
