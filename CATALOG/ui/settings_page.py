from __future__ import annotations

import json
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QColorDialog, QInputDialog, QComboBox, QFormLayout, QHeaderView, QLineEdit, QMessageBox, QScrollArea, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QWidget)

import config
from services import albums, file_writer, language, remove, shelf, vinyl
from services.artwork_providers import PLANNED
from services.artwork_search import trim_thumbnail_cache
from services.spotify_import import MOODS
from ui import theme
from ui.album_actions import MANY
from ui.list_dialog import choose_list
from ui.context import Context
from ui.widgets.common import Progress, button, column, label, row, title
from ui.widgets.options import ON_OFF, ColorOption, Option, line
from utils.text import format_size, plural


def embed_options(db) -> tuple[QComboBox, QComboBox, QComboBox]:
    """Size, format and quality choices for covers written into music files."""
    size, kind, quality = QComboBox(), QComboBox(), QComboBox()
    for pixels in (300, 500, 600, 1000):
        size.addItem(f"{pixels} × {pixels}", str(pixels))
    size.addItem("Original size", "original")
    for name in ("JPEG", "PNG"):
        kind.addItem(name, name)
    for text, value in (("Smaller file (80)", "80"), ("Balanced (90)", "90"), ("Best (95)", "95")):
        quality.addItem(text, value)
    for box, key in ((size, "embed_size"), (kind, "embed_format"), (quality, "embed_quality")):
        box.setCurrentIndex(max(0, box.findData(db.setting(key))))
    return size, kind, quality


SECTIONS = ("Look", "Starting up", "Player", "Library", "Online", "Deleting", "Changes to files")
DAY = 86400


class SettingsPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db, self.options = context, context.db, []
        layout, self.tabs, self.stack, group = column(self), {}, QStackedWidget(), QButtonGroup(self)
        layout.addWidget(title("Settings"))
        for name in SECTIONS:
            self.tabs[name] = item = button(name, lambda n=name: self.open(n), "filter")
            item.setCheckable(True)
            group.addButton(item)
        layout.addLayout(row(*self.tabs.values(), None, spacing=6))
        layout.addWidget(self.stack, 1)
        for build in (self._look, self._start, self._player, self._library, self._online, self._deleting, self._files):
            area, page = QScrollArea(), QWidget()
            page.setObjectName("page")
            inner = QWidget()
            inner.setMaximumWidth(1000)
            build(column(inner, (0, 10, 16, 24), 8))
            inner.layout().addStretch(1)
            across = row()
            across.addWidget(inner, 1000)
            across.addStretch(1)                     # wide windows: stay under the tabs
            page.setLayout(across)
            area.setWidget(page)
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.stack.addWidget(area)
        self.tabs[SECTIONS[0]].setChecked(True)
        context.library_changed.connect(self.refresh)
        context.recounted.connect(self.refresh)
        context.artwork_changed.connect(lambda _: self.refresh())
        self.refresh()

    def open(self, name: str) -> None:
        self.tabs[name].setChecked(True)
        self.stack.setCurrentIndex(SECTIONS.index(name))

    def showEvent(self, event):
        super().showEvent(event)
        for option in self.options:                  # some are also set elsewhere, such as the kind of backup
            option.show_choice()
        self._weigh()

    def _option(self, layout, *about) -> None:
        self.options.append(Option(self.context, *about))
        layout.addWidget(self.options[-1])

    # Sections -----------------------------------------------------------------
    def _look(self, layout) -> None:
        self.options.append(ColorOption(self.context))
        layout.addWidget(self.options[-1])
        sizes = (("Small", "small"), ("Normal", "normal"), ("Large", "large"))
        self._option(layout, "text_size", "Text size", "", sizes)
        self._option(layout, "shelf_size", "Shelf size", "Smaller records fit more albums on the shelf.", sizes)
        self.vinyl_genres = QComboBox()
        self.vinyl_swatch = label("")
        self.vinyl_genres.currentTextChanged.connect(self._vinyl_swatch)
        self.vinyl_genres.addItems(vinyl.palette(self.db))
        layout.addWidget(line("Vinyl genre colors", "Choose a genre to see its color, or add your own.",
                              self.vinyl_genres, self.vinyl_swatch,
                              button("Change color", self._vinyl_color),
                              button("Add genre", self._vinyl_add)))

    def _vinyl_swatch(self, genre):
        color = vinyl.palette(self.db).get(genre)
        if color:
            fg = "#000000" if theme.contrast(color, "#000000") >= 4.5 else "#ffffff"
            self.vinyl_swatch.setText(color.upper())
            self.vinyl_swatch.setStyleSheet(f"background: {color}; color: {fg}; padding: 5px 8px;")

    def _vinyl_add(self):
        name, ok = QInputDialog.getText(self, "Add a genre color", "Genre name")
        name = name.strip()
        if ok and name:
            self._vinyl_color(name)

    def _vinyl_color(self, name=None):
        name = name or self.vinyl_genres.currentText()
        colors = vinyl.palette(self.db)
        name = next((key for key in colors if key.casefold() == name.casefold()), name)
        chosen = QColorDialog.getColor(QColor(colors.get(name, colors["Other"])), self, f"Color for {name}")
        if chosen.isValid():
            colors[name] = chosen.name()
            self.context.change("vinyl_colors", json.dumps(colors))
            if self.vinyl_genres.findText(name) == -1:
                self.vinyl_genres.addItem(name)
            self.vinyl_genres.setCurrentText(name)
            self._vinyl_swatch(name)

    def _start(self, layout) -> None:
        self._option(layout, "first_page", "First page", "What you see when CATALOG opens.",
                     (("Shelf", "shelf"), ("Artists", "artists"), ("Songs", "songs"), ("To do", "todo")))
        self._option(layout, "open_last", "Open the last album", "The album you had open when you closed CATALOG.", ON_OFF)
        self._option(layout, "scan_at_start", "Look for new songs", "Checks your music folders each time CATALOG opens. "
                     "It only reads your files.", ON_OFF)

    def _player(self, layout) -> None:
        self._option(layout, "glow_music", "Colors follow the music", "The window takes the colours of the song that is "
                     "playing, whichever album is open.", ON_OFF)
        self._option(layout, "remember_song", "Remember the song", "When CATALOG opens, the last song waits where you "
                     "stopped. Press Play to go on.", ON_OFF)
        self._option(layout, "double_click", "Double-clicking a song", "",
                     (("Plays the whole list", "list"), ("Plays only that song", "song")))

    def _library(self, layout) -> None:
        layout.addWidget(title("Music folders", 19))
        self.folder_rows = self._rows(layout)
        context = self.context
        layout.addLayout(row(button("Add folder", context.choose_folder.emit, "primary"),
                             button("Scan for changes", lambda: context.scan_requested.emit(False)),
                             button("Read every file again", lambda: context.scan_requested.emit(True),
                                    tip="Slower. Use it if something looks out of date."), None))
        layout.addSpacing(20)
        layout.addWidget(line("Your Spotify CSV", "Match your songs with the CSV and put its details on them.",
                              button("Open", lambda: context.show_page.emit("spotify"))))
        self._option(layout, "track_numbers", "Track numbers", "Show and check track and disc numbers. Off, CATALOG leaves them "
                     "out of the screens, the to-do shelves and online suggestions. The numbers in your files stay.", ON_OFF)
        layout.addSpacing(20)
        layout.addWidget(title("Arabic and English", 19))
        self.language_note = label("", "muted", wrap=True)
        layout.addWidget(self.language_note)
        self.language_rows = self._rows(layout)
        layout.addSpacing(20)
        layout.addWidget(title("Moods you corrected", 19))
        self.mood_note = label("", "muted", wrap=True)
        layout.addWidget(self.mood_note)
        self.mood_rows = self._rows(layout)

    def _online(self, layout) -> None:
        for key, name, about in (
                ("online_lyrics", "Lyrics", "From LRCLIB. Sends the title and artist of a song."),
                ("online_covers", "Covers", "From Cover Art Archive. Sends the artist and album you search for."),
                ("online_artists", "Artist pictures", "From Deezer. Sends the names of artists."),
                ("online_tags", "Tags", "From MusicBrainz. Sends the artist and album you look up.")):
            self._option(layout, key, name, about, ON_OFF)
        layout.addSpacing(14)
        layout.addWidget(title("How CATALOG introduces itself", 19))
        layout.addWidget(label("MusicBrainz asks apps to say who runs them. You can add a web page or address here; "
                               "it is sent with each search. Leave it empty to send only the app's name.",
                               "muted", wrap=True))
        contact = QLineEdit(self.db.setting("contact"))
        contact.setPlaceholderText("Optional contact")
        contact.setMaximumWidth(420)
        contact.editingFinished.connect(lambda: self.db.set_setting("contact", contact.text().strip()))
        layout.addWidget(contact)
        layout.addSpacing(14)
        layout.addWidget(line("Saved searches", "Answers and small pictures kept from earlier searches. Your saved covers stay.",
                              button("Clear saved searches", self._clear)))
        layout.addWidget(label(f"Not connected yet: {' and '.join(PLANNED)}.", "muted"))

    def _deleting(self, layout) -> None:
        self._option(layout, "delete_key", "The Delete key", f"Ctrl+Z puts the songs back. More than {MANY} at once always ask first.",
                     (("Deletes at once", "now"), ("Asks like the buttons", "ask")))
        self._option(layout, "ask_delete", "Ask when I press a Delete button", f"More than {MANY} songs at once always ask first.",
                     (("Always", "always"), ("Only for whole albums", "albums"), ("Never", "never")))
        layout.addWidget(line("Delete from a list", "Delete the songs in a spreadsheet or text file, or everything that is not in it.",
                              button("Choose list", lambda: choose_list(self.context, self))))
        layout.addSpacing(14)
        layout.addWidget(title("Songs in the Recycle Bin", 19))
        self.bin_note = label("", "muted", wrap=True)
        layout.addWidget(self.bin_note)
        self.bin_rows = self._rows(layout)

    def _files(self, layout) -> None:
        self._option(layout, "backup_mode", "Backup before changing a file", "Full copies the whole song. Compact keeps "
                     "everything except the sound: it can undo a change just as exactly, but cannot replace a damaged file.",
                     (("Full", "full"), ("Compact", "compact")))
        self.age = QComboBox()
        for text, days in (("Older than 30 days", 30), ("Older than 90 days", 90), ("All of them", 0)):
            self.age.addItem(text, days)
        self.age.setAccessibleName("Which backups to clear")
        self.age.currentIndexChanged.connect(lambda _: self._weigh())
        self.clear_button = button("Clear backups", self._clear_backups)
        self.weight = label("", "muted")
        layout.addWidget(line("Old backups", "Clearing them frees space. Changes without a backup can no longer be undone. "
                              "Your songs stay as they are.", self.weight, self.age, self.clear_button))
        self.progress = Progress()
        layout.addWidget(self.progress)
        layout.addSpacing(14)
        layout.addWidget(title("Changes made to music files", 19))
        self.no_history = label("None. CATALOG has not changed any music file.", "muted")
        layout.addWidget(self.no_history)
        self.history = QTableWidget(0, 4)
        self.history.setHorizontalHeaderLabels(["When", "Change", "Files", "State"])
        self.history.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.history.verticalHeader().hide()
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history.setMinimumHeight(260)
        self.history.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for index, width in ((0, 150), (2, 230), (3, 160)):
            self.history.setColumnWidth(index, theme.px(width))
        layout.addWidget(self.history)
        self.undo_button = button("Undo selected change", self._undo)
        layout.addLayout(row(self.undo_button, None))
        layout.addSpacing(14)
        layout.addWidget(title("Covers written into music files", 19))
        layout.addWidget(label("Starting values for the Apply to album window. Check what your player and its Rockbox "
                               "build can show before applying covers widely.", "muted", wrap=True))
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        for box, key, text in zip(embed_options(self.db), ("embed_size", "embed_format", "embed_quality"),
                                  ("Largest size", "Format", "JPEG quality")):
            box.setFixedWidth(220)
            box.currentIndexChanged.connect(lambda _, b=box, k=key: self.db.set_setting(k, b.currentData()))
            form.addRow(text, box)
        layout.addLayout(form)
        layout.addSpacing(14)
        layout.addWidget(title("Your data", 19))
        for text, path in (("Artwork", config.ARTWORK), ("Backups", config.BACKUPS), ("Logs", config.LOGS)):
            layout.addLayout(row(label(f"{text}: {path}"), button("Open", lambda p=path: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(p))), "flat"), None))

    @staticmethod
    def _rows(layout):
        rows = column(margins=(0, 0, 0, 0), spacing=6)
        layout.addLayout(rows)
        return rows

    @staticmethod
    def _empty(rows) -> None:
        while rows.count():
            item = rows.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    # What is in them -------------------------------------------------------------
    def _show_artists(self) -> None:
        self._empty(self.language_rows)
        moved = language.moved(self.db)
        self.language_note.setText("Artists you filed yourself. Automatic lets CATALOG decide again." if moved else
                                   "You have not moved any artist. To move one, right-click an album on the shelf.")
        for artist in moved:
            box = QComboBox()
            for text, value in (*((name, key) for key, name in shelf.LANGUAGES.items()), ("Automatic", "")):
                box.addItem(text, value)
            box.setCurrentIndex(box.findData(artist["language"]))
            box.setAccessibleName(f"Language of {artist['name']}")
            box.activated.connect(lambda _, b=box, a=artist: self._file(a["key"], b.currentData()))
            self.language_rows.addWidget(self._entry(artist["name"], plural(artist["songs"], "song"), box))

    def _file(self, artist: str, where: str) -> None:
        if where:
            language.decide(self.db, artist, where)
        else:
            language.forget(self.db, artist)
        QTimer.singleShot(0, self.context.library_changed.emit)      # after the list has closed; this row is made again

    def _show_moods(self) -> None:
        self._empty(self.mood_rows)
        own = shelf.own_moods(self.db)
        self.mood_note.setText("Automatic goes back to the moods in your CSV list." if own else
                               "None. To correct one, right-click an album on the shelf and choose Mood.")
        for album in own:
            box = QComboBox()
            for text, value in (*((m, m) for m in MOODS), ("No mood", ""), ("Automatic", None)):
                box.addItem(text, value)
            box.setCurrentIndex(MOODS.index(album["mood"]) if album["mood"] in MOODS else len(MOODS))
            box.setAccessibleName(f"Mood of {album['title']}")
            box.activated.connect(lambda _, b=box, a=album: self._mood(a["album_id"], b.currentData()))
            self.mood_rows.addWidget(self._entry(album["title"], album["artist"], box))

    def _mood(self, album: int, mood: str | None) -> None:
        shelf.set_mood(self.db, album, mood)
        QTimer.singleShot(0, self.context.recounted.emit)

    @staticmethod
    def _entry(name: str, about: str, *side) -> QWidget:
        holder = QWidget()
        holder.setLayout(row(label(name), label(about, "muted"), None, *side, spacing=14))
        return holder

    def _weigh(self) -> None:
        """How much the chosen backups take up."""
        days = self.age.currentData()
        self.context.tasks.start(lambda _: file_writer.old_backups(self.db, time.time() - days * DAY),
                                 lambda found: days == self.age.currentData() and self._weighed(found), pool="local")

    def _weighed(self, found: list[dict]) -> None:
        self.weight.setText(format_size(sum(f["size"] for f in found)) if found else "None")
        self.clear_button.setEnabled(bool(found) and not self.progress.task)

    def _clear_backups(self) -> None:
        found = file_writer.old_backups(self.db, time.time() - self.age.currentData() * DAY)
        if not found or self.progress.task:
            return
        lost = sum(not f["undone"] for f in found)
        box = QMessageBox(QMessageBox.Icon.Warning, "Clear backups", f"Delete {plural(len(found), 'backup')} for good?", parent=self.window())
        box.setInformativeText(f"This frees {format_size(sum(f['size'] for f in found))}. "
                               + (f"{plural(lost, 'change')} can no longer be undone. " if lost else "")
                               + "The backups do not go to the Recycle Bin. Your songs stay as they are.")
        yes = box.addButton("Delete backups", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        if box.clickedButton() is not yes:
            return

        def done(report):
            self.progress.end()
            self.refresh()
            self._weigh()
            self.context.message.emit(f"Cleared {plural(report.changed, 'backup')}" + (
                f". {len(report.failed):,} could not be deleted" if report.failed else ""))

        def failed(error):
            self.progress.end()
            QMessageBox.warning(self, "Clear backups", str(error))

        work = lambda t: file_writer.clear_backups(self.db, found, t.cancelled, lambda *s: t.post(self.progress.step, *s))
        self.progress.begin(self.context.tasks.start(work, done, failed, critical=True), "Starting")
        self.clear_button.setEnabled(False)

    def refresh(self) -> None:
        self._show_artists()
        self._show_moods()
        self._empty(self.folder_rows)
        folders = self.db.folders()
        for folder in folders:
            count = self.db.value("SELECT COUNT(*) FROM tracks WHERE folder_id=? AND missing=0", (folder["id"],))
            holder = QWidget()
            holder.setLayout(row(label(folder["path"]), label(f"{count:,} songs", "muted"),
                                 button("Remove", lambda f=folder: self._remove(f), "flat"), None, spacing=14))
            self.folder_rows.addWidget(holder)
        if not folders:
            self.folder_rows.addWidget(label("No folders yet.", "muted"))
        self._empty(self.bin_rows)
        gone = remove.batches(self.db)
        self.bin_note.setText("Songs you removed with CATALOG. They can be put back until you empty the Windows Recycle Bin." if gone
                              else "None. CATALOG has not removed any song.")
        for batch in gone[:30]:
            holder, count = QWidget(), max(1, batch["songs"])
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(batch["at"]))
            holder.setLayout(row(label(when, "muted"), label(batch["name"] if count == 1 else f"{batch['name']} and {count - 1:,} more"),
                                 button("Put back", lambda b=batch["batch"]: self._put_back(b)), None, spacing=14))
            self.bin_rows.addWidget(holder)
        self.changes = changes = file_writer.batches(self.db)
        self.no_history.setVisible(not changes)
        self.history.setVisible(bool(changes))
        self.undo_button.setVisible(bool(changes))
        self.history.setRowCount(len(changes))
        for index, change in enumerate(changes):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(change["at"]))
            left = change["files"] - change["undone"] - change["cleared"]
            state = "Can be undone" if left == change["files"] else "Backup cleared" if not left and change["cleared"] else "Undone" if not left else f"{left:,} can be undone"
            what = change["action"] + (f": {change['detail']}" if change["detail"] else "")
            where = change["path"] if change["files"] == 1 else f"{change['files']:,} files"
            for place, text in enumerate((when, what, where, state)):
                self.history.setItem(index, place, QTableWidgetItem(text))

    def _undo(self) -> None:
        index = self.history.currentRow()
        if index < 0 or self.progress.task:
            self.context.message.emit("Select a change in the list first")
            return
        change = self.changes[index]
        left = change["files"] - change["undone"] - change["cleared"]
        if not left:
            self.context.message.emit("Its backup was cleared, so this change cannot be undone" if change["cleared"] else "This change is already undone")
            return
        text = (f"Put {left:,} {'file' if left == 1 else 'files'} back exactly as before this change?\n\nFiles changed "
                "again since then are left alone. Undo the newer change first to reach them.")
        if QMessageBox.question(self, "Undo change", text) != QMessageBox.StandardButton.Yes:
            return

        def work(task):
            report = file_writer.undo_batch(self.db, change["batch"], task.cancelled,
                                            lambda *step: task.post(self.progress.step, *step))
            albums.regroup(self.db)
            return report

        def done(report):
            from ui.artwork_preview import show_report
            self.progress.end()
            show_report(self, report, "undone", "Put back", "Undo change")
            self.context.library_changed.emit()

        def failed(error):
            self.progress.end()
            QMessageBox.warning(self, "Undo change", str(error))

        self.context.files_changing()
        self.progress.begin(self.context.tasks.start(work, done, failed, critical=True), "Starting")

    def _put_back(self, batch: str) -> None:
        def done(report):
            from ui.artwork_preview import show_report
            show_report(self, report, "put back", "Put back", "Recycle Bin")
            self.context.library_changed.emit()
        self.context.tasks.start(lambda t: remove.put_back(self.db, batch, t.cancelled), done,
                                 lambda e: QMessageBox.warning(self, "Recycle Bin", str(e)), critical=True)

    def _remove(self, folder: dict) -> None:
        answer = QMessageBox.question(
            self, "Remove folder", f"Remove {folder['path']} from CATALOG?\n\nThe music files stay where they are. "
            "Cover choices for its albums are kept only where you saved artwork.")
        if answer == QMessageBox.StandardButton.Yes:
            self.db.remove_folder(folder["id"])
            self.context.library_changed.emit()

    def _clear(self) -> None:
        def work(_):
            with self.db.write() as con:
                con.execute("DELETE FROM http_cache")
            trim_thumbnail_cache(0)
        self.context.tasks.start(work, lambda _: self.context.message.emit("Saved searches cleared"))
