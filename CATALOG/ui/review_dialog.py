"""Side-by-side review of tag changes. Every tag edit in CATALOG goes through this window."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHeaderView, QMessageBox, QTableView)

from services import albums, file_writer, tags
from services.metadata_tools import Change, drop_proposals
from ui import theme
from ui.context import Context
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import display_artist, format_size, plural


def shown(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return "" if value is None else str(value).replace("\n", " / ")


def backup_choice(db) -> QComboBox:
    box = QComboBox()
    box.addItem("Full backup of each file", "full")
    box.addItem("Compact backup, undo only", "compact")
    box.setToolTip("Full: a complete copy of every changed file.\nCompact: everything except the audio, which stays in "
                   "the changed file. Undo is just as exact, but it cannot replace a lost or damaged file.")
    box.setCurrentIndex(max(0, box.findData(db.setting("backup_mode"))))
    box.currentIndexChanged.connect(lambda _: db.set_setting("backup_mode", box.currentData()))
    return box


class ChangeModel(QAbstractTableModel):
    HEADERS = ("", "Track", "Field", "Now", "New", "From", "Match")

    def __init__(self, changes: list[Change]):
        super().__init__()
        self.everything, self.rows = changes, changes

    def show_field(self, field: str | None) -> None:
        self.beginResetModel()
        self.rows = [c for c in self.everything if field in (None, c.field)]
        self.endResetModel()

    def tick(self, on: bool) -> None:
        for change in self.rows:
            change.ticked = on
        self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0))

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
        flags = super().flags(index)
        if index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        if index.column() == 4 and not isinstance(self.rows[index.row()].value, bool):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        change, place = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.CheckStateRole and place == 0:
            return Qt.CheckState.Checked if change.ticked else Qt.CheckState.Unchecked
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            track = change.track
            return ("", f"{track['title'] or Path(track['path']).stem}, {display_artist(track['artist']) or 'unknown artist'}",
                    tags.FIELDS[change.field], shown(change.current) or "Empty", shown(change.value) or "Empty",
                    change.source, f"{change.confidence}%")[place]
        if role == Qt.ItemDataRole.EditRole:
            return "" if change.value is None else str(change.value)
        if role == Qt.ItemDataRole.ForegroundRole:
            if not change.ticked or place in (2, 3, 5, 6):
                return QColor(theme.MUTED)
            if place == 4:
                return QColor(theme.LABEL)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        change = self.rows[index.row()]
        if role == Qt.ItemDataRole.CheckStateRole:
            change.ticked = Qt.CheckState(value) == Qt.CheckState.Checked
        elif role == Qt.ItemDataRole.EditRole:
            try:
                change.value = tags.clean(change.field, value)
            except ValueError:
                return False
            change.ticked = True
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), len(self.HEADERS) - 1))
        return True


class ChangeTable(QTableView):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.model_: ChangeModel | None = None
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        theme.rows(self, 34)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.set_changes([])

    def set_changes(self, changes: list[Change]) -> None:
        self.model_ = ChangeModel(changes)
        self.setModel(self.model_)
        for index, width in enumerate((34, 330, 130, 200, 200, 130, 70)):
            self.setColumnWidth(index, width)
        self.model_.dataChanged.connect(lambda *_: self.changed.emit())


def tag_steps(changes: list[Change]) -> list[dict]:
    """One step per file, holding all of its ticked changes."""
    steps: OrderedDict[int, dict] = OrderedDict()
    for change in changes:
        if change.ticked and change.value != change.current:
            step = steps.setdefault(change.track["id"], {**change.track, "changes": {}, "skip": ""})
            step["changes"][change.field] = change.value
    for step in steps.values():
        if Path(step["path"]).suffix.lower() not in file_writer.SUPPORTED:
            step["skip"] = f"{step['format']} files cannot be changed yet"
    return list(steps.values())


def write_tags(context: Context, steps: list[dict], compact: bool, action: str, progress, done, failed):
    """Back up and change the approved files in the background. The one way tags reach music files."""
    db, batch = context.db, file_writer.new_batch()

    def change(step):
        names = ", ".join(tags.FIELDS[f].lower() for f in step["changes"])
        file_writer.change_file(db, step, lambda path: tags.write(path, step["changes"]), step["changes"],
                                action, batch, compact, names)
        drop_proposals(db, [(step["id"], field) for field in step["changes"]])

    def work(task):
        problem = file_writer.space_problem(steps, compact)
        if problem:
            raise OSError(problem)
        report = file_writer.run_batch(steps, change, task.cancelled, lambda *step: task.post(progress, *step))
        albums.regroup(db)
        return report

    context.files_changing()
    return context.tasks.start(work, done, failed, critical=True)


class ReviewDialog(QDialog):
    def __init__(self, parent, context: Context, changes: list[Change], heading: str = "Review changes",
                 action: str = "Edit tags"):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(heading)
        self.resize(1120, 720)
        self.context, self.action, self.task = context, action, None
        layout = column(self, (22, 20, 22, 18))
        layout.addWidget(title(heading, 21))
        layout.addWidget(label("Nothing has been changed yet. Untick what you do not want, or double-click a new value "
                               "to correct it.", "muted"))
        self.field = QComboBox()
        self.field.addItem("All fields", None)
        for name in OrderedDict.fromkeys(c.field for c in changes):
            self.field.addItem(tags.FIELDS[name], name)
        self.field.currentIndexChanged.connect(lambda _: self.changes.show_field(self.field.currentData()))
        layout.addLayout(row(self.field, button("Tick all shown", lambda: self.changes.tick(True)),
                             button("Untick all shown", lambda: self.changes.tick(False)), None,
                             button("Discard unticked", self._discard, "flat", "Remove these suggestions for good")))
        self.table = ChangeTable()
        self.table.set_changes(changes)
        self.changes = self.table.model_
        layout.addWidget(self.table, 1)
        self.progress = Progress()
        self.progress.stop.hide()
        layout.addWidget(self.progress)
        self.backup = backup_choice(context.db)
        self.facts = label("", "muted")
        layout.addLayout(row(self.backup, self.facts, None, spacing=14))
        self.approve = QCheckBox("")
        self.approve.toggled.connect(lambda _: self._ready())
        self.close_button = button("Close", self.reject)
        self.go = button("Change files", self._apply, "primary", enabled=False)
        layout.addLayout(row(self.approve, None, self.close_button, self.go))
        self.changes.dataChanged.connect(lambda *_: self._changed())
        self.backup.currentIndexChanged.connect(lambda _: self._changed())
        self._changed()

    def _discard(self) -> None:
        dropped = [c for c in self.changes.everything if not c.ticked]
        drop_proposals(self.context.db, [(c.track["id"], c.field) for c in dropped])
        self.changes.everything = [c for c in self.changes.everything if c.ticked]
        self.changes.show_field(self.field.currentData())
        self._changed()

    def _steps(self) -> list[dict]:
        return tag_steps(self.changes.everything)

    def _changed(self) -> None:
        self.approve.setChecked(False)
        steps = [s for s in self._steps() if not s["skip"]]
        count = sum(len(s["changes"]) for s in steps)
        compact = self.backup.currentData() == "compact"
        size = "under " + format_size(len(steps) * 400_000) if compact else format_size(sum(s["size"] for s in steps))
        problem = file_writer.space_problem(steps, compact) if steps else ""
        smaller = f" Compact needs under {format_size(len(steps) * 400_000)}, and undo works just as well." \
            if not compact and sum(s["size"] for s in steps) > 2_000_000_000 else ""
        self.facts.setText((problem or f"{plural(count, 'change')} in {plural(len(steps), 'file')}. Backups need {size}.") + smaller)
        self.facts.setObjectName("alert" if problem else "muted")
        self.facts.style().polish(self.facts)
        self.approve.setText(f"Yes, change {plural(len(steps), 'music file')}")
        self.approve.setEnabled(bool(steps) and not problem)
        self._ready()

    def _ready(self) -> None:
        self.go.setEnabled(self.approve.isChecked() and self.task is None)

    def _apply(self) -> None:
        steps, compact = self._steps(), self.backup.currentData() == "compact"
        for widget in (self.table, self.field, self.backup, self.approve, self.go):
            widget.setEnabled(False)
        self.close_button.setText("Stop after this file")
        self.task = write_tags(self.context, steps, compact, self.action, self.progress.step, self._done, self._failed)
        self.progress.begin(self.task, "Starting")

    def _done(self, report: file_writer.ApplyReport) -> None:
        from ui.artwork_preview import show_report
        self.task = None
        parent = self.parent()
        self.accept()
        report.failed += report.skipped
        show_report(parent, report, "changed", "Updated", "Edit tags")
        self.context.library_changed.emit()

    def _failed(self, error: Exception) -> None:
        self.task = None
        self.progress.end()
        self.close_button.setText("Close")
        QMessageBox.warning(self, "Edit tags", str(error))
        self.context.library_changed.emit()

    def reject(self) -> None:
        if self.task:                 # Escape and the window's X stop the work but wait for its report
            self.task.cancel()
            self.close_button.setEnabled(False)
            return
        super().reject()

    def closeEvent(self, event):
        if self.task:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
