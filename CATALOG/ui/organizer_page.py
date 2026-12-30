from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QGridLayout, QLineEdit, QMessageBox, QWidget

from services import organizer
from services.organizer import STATES, Item, Plan
from ui import theme
from ui.context import Context
from ui.library import show_in_explorer
from ui.widgets.common import Progress, button, column, label, row, title
from ui.widgets.rows import RowTable
from utils.text import format_size, plural

_SAMPLE = dict(path=r"C:\old.flac", title="That Old Feeling", artist="Chet Baker", album="Chet Baker Sings", album_artist="Chet Baker",
               track_no=1, track_total=14, disc_no=1, disc_total=1, date="1954", genre="Jazz")
_SAMPLE_ALBUM = dict(title="Chet Baker Sings", artist="Chet Baker", year=1954, compilation=0)


class OrganizerPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db = context, context.db
        self.plan: Plan | None = None
        self.copying = False
        layout = column(self)
        layout.addWidget(title("Copy into tidy folders"))
        layout.addWidget(label("Your original files stay where they are. They are never moved, renamed or changed.", "muted"))

        options = organizer.saved_options(self.db)
        self.folder = QLineEdit(self.db.setting("organize_folder"))
        self.folder.setPlaceholderText("Choose an empty folder outside your library")
        self.template, self.compilation = QLineEdit(options["template"]), QLineEdit(options["compilation"])
        fields = "Fields: " + ", ".join("{" + f + "}" for f in organizer.FIELDS)
        self.template.setToolTip(fields)
        self.compilation.setToolTip(fields)
        self.discs, self.numbers = QComboBox(), QComboBox()
        self.discs.addItem("Folder for each disc", "folder")
        self.discs.addItem("Disc in the number, 1-01", "number")
        self.numbers.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.numbers.addItem("Only when they fit the album", "fit")
        self.numbers.addItem("Always", "always")
        self.numbers.addItem("Never", "never")
        self.numbers.setToolTip("Many of your numbers may be playlist positions, such as 187. Those do not fit an album.")
        self.covers, self.lyrics = QCheckBox("Add cover.jpg to album folders"), QCheckBox("Copy lyrics files")
        self.tags = QCheckBox("Correct tags for the player")
        self.tags.setToolTip("Only in the copies: the main artist alone, an album artist for every song, and no track numbers "
                             "while they are off in Settings.")
        self.tags.setChecked(options["tags"] == "1")
        self.covers.setChecked(options["covers"] == "1")
        self.lyrics.setChecked(options["lyrics"] == "1")
        for box, name in ((self.discs, "discs"), (self.numbers, "numbers")):
            box.setCurrentIndex(max(0, box.findData(options[name])))
        self.example = label("", "muted")
        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        for index, (text, item) in enumerate((
                ("Copy to", row(self.folder, button("Choose folder", self._choose))), ("Albums", self.template),
                ("Compilations", self.compilation), ("", self.example),
                ("Several discs", row(self.discs, label("Track numbers"), self.numbers, None, spacing=14)),
                ("Also", row(self.covers, self.lyrics, self.tags, None, spacing=14)))):
            form.addWidget(label(text), index, 0)
            form.addWidget(item, index, 1) if isinstance(item, QWidget) else form.addLayout(item, index, 1)
        form.setColumnStretch(1, 1)
        layout.addLayout(form)

        self.preview_button = button("Preview", self.preview, "primary")
        self.filter = QComboBox()
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.filter.addItem("Everything", None)
        self.filter.currentIndexChanged.connect(lambda _: self._filter())
        self.save_list = button("Save this list", self._save_list, enabled=False)
        self.facts = label("Preview shows every copy before anything is written.", "muted")
        layout.addLayout(row(self.preview_button, self.facts, None, self.filter, self.save_list, spacing=14))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.table = RowTable((("Action", 110), ("New name", 560), ("From", 420), ("Size", 80), ("Note", 420)), self._cells, self._color)
        self.table.doubleClicked.connect(lambda index: self._reveal(self.table.rows.items[index.row()]))
        self.table.setToolTip("Double-click to show the original file")
        layout.addWidget(self.table, 1)
        self.copy_button = button("Copy files", self.copy, "primary", enabled=False)
        self.open_button = button("Open the folder", self._open)
        layout.addLayout(row(self.copy_button, self.open_button, None))
        for box in (self.folder, self.template, self.compilation):
            box.textChanged.connect(lambda _: self._edited())
        for box in (self.discs, self.numbers):
            box.currentIndexChanged.connect(lambda _: self._edited())
        for box in (self.covers, self.lyrics, self.tags):
            box.toggled.connect(lambda _: self._edited())
        context.library_changed.connect(self._edited)
        self._edited()

    def options(self) -> dict:
        return {"template": self.template.text().strip(), "compilation": self.compilation.text().strip(),
                "discs": self.discs.currentData(), "numbers": self.numbers.currentData(),
                "covers": str(int(self.covers.isChecked())), "lyrics": str(int(self.lyrics.isChecked())),
                "tags": str(int(self.tags.isChecked()))}

    def _edited(self) -> None:
        """Any change makes an earlier preview out of date."""
        if self.copying:
            return
        if self.progress.task:
            self.progress.task.cancel()
        self._forget()
        options = self.options()
        problem = organizer.template_problem(options["template"]) or organizer.template_problem(options["compilation"])
        self.example.setText(problem or f"Example: {organizer.relative_path(_SAMPLE, _SAMPLE_ALBUM, [_SAMPLE], options)}")
        self.example.setObjectName("alert" if problem else "muted")
        self.example.style().polish(self.example)
        self.preview_button.setEnabled(not problem)
        self.open_button.setEnabled(Path(self.folder.text().strip() or "?").is_dir())

    def _forget(self) -> None:
        if self.plan:
            self.facts.setText("Something changed. Preview again before copying.")
        self.plan = None
        self.table.rows.show([])
        self.save_list.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.copy_button.setText("Copy files")

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Copy organized music to", self.folder.text())
        if folder:
            self.folder.setText(str(Path(folder)))

    def preview(self) -> None:
        folder, options = self.folder.text().strip(), self.options()
        problem = organizer.folder_problem(self.db, folder)
        if problem:
            QMessageBox.information(self, "Organizer", problem)
            return
        self.db.set_setting("organize_folder", folder)
        for name, value in options.items():
            self.db.set_setting(f"organize_{name}", value)
        self.preview_button.setEnabled(False)

        def done(plan):
            self.progress.end()
            self.preview_button.setEnabled(True)
            if not task.cancelled.is_set():
                self._show(plan)

        task = self.context.tasks.start(
            lambda t: organizer.plan(self.db, folder, options, t.cancelled, lambda *s: t.post(self.progress.step, *s)),
            done, self._failed, keep_result=True)
        self.progress.begin(task, "Preparing the preview")

    def _failed(self, error: Exception) -> None:
        self.copying = False
        self.progress.end()
        self.preview_button.setEnabled(True)
        QMessageBox.warning(self, "Organizer", str(error))

    def _show(self, plan: Plan) -> None:
        self.plan = plan
        counts = Counter(i.state for i in plan.items)
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem(f"Everything ({len(plan.items):,})", None)
        for state, name in STATES.items():
            if counts[state]:
                self.filter.addItem(f"{name} ({counts[state]:,})", state)
        self.filter.blockSignals(False)
        self._filter()
        songs = sum(i.kind == "song" for i in plan.work)
        self.facts.setText(plan.problem or (f"{plural(songs, 'song')} and {plural(len(plan.work) - songs, 'other file')} to copy, "
                                            f"{format_size(plan.bytes)}." if plan.work else "Everything is already there."))
        self.copy_button.setText(f"Copy {plural(len(plan.work), 'file')}" if plan.work else "Copy files")
        self.copy_button.setEnabled(bool(plan.work) and not plan.problem)
        self.save_list.setEnabled(bool(plan.items))

    def _filter(self) -> None:
        state = self.filter.currentData()
        self.table.rows.show([i for i in self.plan.items if state in (None, i.state)] if self.plan else [])

    def _cells(self, item: Item) -> tuple:
        target = item.target.removeprefix(self.plan.destination).lstrip("\\/") if self.plan else item.target
        source = f"Cover inside {Path(item.source).name}" if item.embedded else item.source
        return STATES[item.state], target, source, "" if item.embedded else format_size(item.size), item.note or ("Tags corrected in the copy" if item.tags else "")

    def _color(self, item: Item, place: int) -> str | None:
        if item.state in (organizer.PROBLEM, organizer.KEPT) and place in (0, 4):
            return theme.ALERT
        return theme.TEXT if place == 1 and item.state in (organizer.COPY, organizer.UPDATE) else theme.MUTED

    def _reveal(self, item: Item) -> None:
        show_in_explorer(item.source or item.target)

    def _open(self) -> None:
        folder = Path(self.folder.text().strip())
        if folder.is_dir():
            os.startfile(folder)

    def _save_list(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save this list", "organizer preview.csv", "CSV (*.csv)")
        if path and self.plan:
            try:
                organizer.save_list(path, self.plan.items)
                self.context.message.emit(f"Saved {Path(path).name}")
            except OSError as error:
                self._failed(error)

    def copy(self) -> None:
        plan, self.copying = self.plan, True
        self.copy_button.setEnabled(False)
        self.preview_button.setEnabled(False)

        def done(result):
            report, log_file = result
            self.copying = False
            self.progress.end()
            text = f"Copied {plural(report.changed, 'file')}."
            if report.cancelled:
                text += " You stopped before the end. Preview again to continue where it stopped."
            if report.failed:
                text += f"\n\n{plural(len(report.failed), 'file')} could not be copied:\n" + "\n".join(
                    f"{Path(p).name}: {why}" for p, why in report.failed[:12])
            box = QMessageBox(QMessageBox.Icon.Warning if report.failed else QMessageBox.Icon.Information, "Organizer",
                              f"{text}\n\nThe full list is in {log_file}.", parent=self)
            box.open()
            self.plan = None
            self._edited()
            self.facts.setText(f"Copied {plural(report.changed, 'file')}.")

        self.progress.begin(self.context.tasks.start(
            lambda t: organizer.run(self.db, plan, t.cancelled, lambda *s: t.post(self.progress.step, *s)),
            done, self._failed, critical=True), "Copying")
