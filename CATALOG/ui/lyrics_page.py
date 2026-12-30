"""Write, import and synchronize lyrics while the song plays."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QMenu,
                               QMessageBox, QPlainTextEdit, QSplitter, QStackedWidget, QTabBar, QTableWidget,
                               QTableWidgetItem, QWidget)

from services import albums, file_writer, lyrics, lyrics_search
from services.http_client import DAY
from services.lyrics import Lyrics
from ui import theme
from ui.artwork_preview import show_report
from ui.bulk_lyrics import BulkLyricsDialog
from ui.context import Context
from ui.library import TrackTable
from ui.lyrics_dialog import FindDialog, FoundDialog
from ui.player import Seek
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import display_artist, format_duration, plural

PREVIEW, SYNC, TEXT = 0, 1, 2


class LivePreview(QWidget):
    """The current line, with the lines around it."""

    def __init__(self):
        super().__init__()
        self.words, self.place = Lyrics(), -1

    def show_line(self, words: Lyrics, place: int) -> None:
        self.words, self.place = words, place
        self.update()

    def paintEvent(self, _):
        painter, middle = QPainter(self), self.height() / 2
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 70))
        painter.drawRoundedRect(self.rect(), 12, 12)
        if not self.words.lines:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No lyrics yet. Find them online, or add them under Edit text.")
            return
        for offset in range(-4, 5):
            index = self.place + offset
            if 0 <= index < len(self.words.lines):
                now = offset == 0
                painter.setFont(theme.heading(29) if now else theme.body(18))
                color = QColor("#ffffff")
                color.setAlphaF(1 if now else max(.35, .85 - abs(offset) * .13))
                painter.setPen(color)
                painter.drawText(QRectF(24, middle + offset * 58 - 29, self.width() - 48, 58),
                                 Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.words.lines[index].plain)


class ImportDialog(QDialog):
    """Match a folder of lyrics files to songs before copying any of them."""

    def __init__(self, parent, context: Context, matches: list[tuple[Path, dict | None, int]]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.context, self.matches = context, sorted(matches, key=lambda m: -m[2])
        self.setWindowTitle("Import lyrics")
        self.resize(980, 620)
        layout = column(self, (22, 20, 22, 18))
        found = sum(track is not None for _, track, _ in matches)
        layout.addWidget(title(f"{found:,} of {plural(len(matches), 'lyrics file')} matched", 21))
        layout.addWidget(label("Ticked files are copied beside their songs. A song that already has lyrics is not ticked; "
                               "if you tick it, its old lyrics file is backed up first.", "muted", wrap=True))
        self.table = QTableWidget(len(matches), 4)
        self.table.setHorizontalHeaderLabels(["Lyrics file", "Song", "Match", "Lyrics now"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for index, width in enumerate((360, 340, 60, 150)):
            self.table.setColumnWidth(index, width)
        for index, (path, track, score) in enumerate(self.matches):
            has = bool(track and (track["lyrics_file"] or track["has_lyrics"]))
            first = QTableWidgetItem(path.name)
            first.setToolTip(str(path))
            if track:
                first.setFlags(first.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                first.setCheckState(Qt.CheckState.Checked if score >= 90 and not has else Qt.CheckState.Unchecked)
            self.table.setItem(index, 0, first)
            for place, text in enumerate((f"{track['title']}, {display_artist(track['artist'])}" if track else "No match",
                                          f"{score}%" if track else "", "Yes" if has else ""), 1):
                self.table.setItem(index, place, QTableWidgetItem(text))
        layout.addWidget(self.table, 1)
        layout.addLayout(row(None, button("Close", self.reject), button("Copy ticked lyrics", self._import, "primary")))

    def _import(self) -> None:
        chosen = {}
        for index, (path, track, _) in enumerate(self.matches):
            if track and self.table.item(index, 0).checkState() == Qt.CheckState.Checked:
                chosen.setdefault(track["id"], {"path": str(path), "track": track})   # best match first
        if not chosen:
            self.context.message.emit("No lyrics files are ticked")
            return
        db, batch, parent = self.context.db, file_writer.new_batch(), self.parent()

        def work(task):
            return file_writer.run_batch(
                list(chosen.values()),
                lambda step: lyrics.save(db, step["track"], lyrics.read_file(step["path"]), batch), task.cancelled)

        def done(report):
            show_report(parent, report, "imported", "Added lyrics for", "Lyrics")
            self.context.library_changed.emit()

        self.context.tasks.start(work, done, lambda e: self.context.message.emit(str(e)), critical=True)
        self.accept()


class LyricsPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db = context, context.db
        self.track: dict | None = None
        self.words, self.dirty, self.filling, self.request = Lyrics(), False, False, 0
        self.text_filter = ""
        self.player, self.heard = context.player, None
        layout = column(self)
        self.filters = QComboBox()
        self.filters.addItem("All songs", "all")
        self.filters.addItem("Missing lyrics", "lyrics")
        self.filters.addItem("With lyrics", "with")
        self.filters.currentIndexChanged.connect(lambda _: self.refresh())
        self.count = label("", "muted")
        find_many = button("Find lyrics for many songs", self.find_missing, "primary")
        more = button("More")
        menu = QMenu(self)
        menu.addAction("Match a folder of lyrics files", self._import_folder)
        menu.addAction("Export all lyrics to a folder", self._export)
        more.setMenu(menu)
        layout.addLayout(row(title("Lyrics"), None, self.count, self.filters, more, find_many, spacing=14))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.table = TrackTable(context)
        for index in range(2, self.table.tracks.columnCount()):
            self.table.setColumnHidden(index, True)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 130)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.clicked.connect(lambda index: self._choose(self.table.tracks.shown[index.row()]))
        split = QSplitter()
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(self._editor())
        split.setSizes([350, 780])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        self.delay = QTimer(self, singleShot=True, interval=150)
        self.delay.timeout.connect(self._filter)
        context.library_changed.connect(self.refresh)
        self.player.changed.connect(self._player_changed)
        self.player.moved.connect(self._moved)
        self._show_track()
        self.refresh()

    def _editor(self) -> QWidget:
        side = QWidget()
        layout = column(side, (22, 0, 0, 0), 8)
        self.name, self.source = title("", 21), label("", "muted")
        self.name.setWordWrap(True)
        layout.addWidget(self.name)
        layout.addWidget(self.source)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for text in ("Follow along", "Times", "Edit text"):
            self.tabs.addTab(text)
        self.tabs.currentChanged.connect(self._tab)
        self.import_button = button("Import file", self._import_file)
        self.find_button = button("Find online", self._find_online)
        layout.addLayout(row(self.tabs, None, self.find_button, self.import_button))

        sync = QWidget()
        inner = column(sync, (0, 0, 0, 0), 8)
        self.lines = QTableWidget(0, 2)
        self.lines.setHorizontalHeaderLabels(["Time", "Line"])
        self.lines.verticalHeader().hide()
        self.lines.setColumnWidth(0, 90)
        self.lines.horizontalHeader().setStretchLastSection(True)
        self.lines.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.lines.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.lines.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked)
        self.lines.itemChanged.connect(self._cell_edited)
        self.lines.currentCellChanged.connect(lambda *_: self.filling or self._follow())
        self.preview = LivePreview()
        self.preview.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        for place in (self.lines, self.preview):
            QShortcut(QKeySequence(Qt.Key.Key_Space), place, activated=self._mark, context=Qt.ShortcutContext.WidgetShortcut)
        inner.addWidget(self.lines, 1)
        self.shift_by = QDoubleSpinBox()
        self.shift_by.setRange(-60, 60)
        self.shift_by.setSingleStep(.1)
        self.shift_by.setValue(.5)
        self.shift_by.setSuffix(" s")
        self.shift_by.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.sync_buttons = [
            button("Mark line", self._mark, "primary", "Give the selected line the current time and go to the next. "
                                                       "Press Space while the words are active."),
            button("−0.1 s", lambda: self._nudge(-.1)), button("+0.1 s", lambda: self._nudge(.1)),
            button("Play from line", self._play_line), button("Clear time", self._clear_time)]
        self.shift_button = button("Move all lines", self._shift, tip="Later with a positive number, sooner with a negative one")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type or paste lyrics here, one line per row.")
        self.text.textChanged.connect(self._text_edited)
        self.pages = QStackedWidget()
        for page in (self.preview, sync, self.text):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)

        self.play_button = button("Play", self._play)
        self.seek = Seek()
        self.seek.sliderMoved.connect(lambda value: self.here and self.player.seek(value))
        self.clock = label("0:00", "muted")
        layout.addLayout(row(self.play_button, self.seek, self.clock, spacing=12))
        self.timing = QWidget()
        self.timing.setLayout(row(*self.sync_buttons, self.shift_by, self.shift_button, None))
        layout.addWidget(self.timing)
        self.save_button = button("Save", self.save, "primary")
        self.embed_button = button("Embed in song", self._embed, tip="Also write the lyrics into the song's tags")
        self.revert_button = button("Undo changes", self._reload)
        self.state = label("", "muted")
        layout.addLayout(row(self.save_button, self.embed_button, self.revert_button, self.state, None))
        return side

    # Choosing a song ------------------------------------------------------
    def refresh(self) -> None:
        self.request += 1
        request, name = self.request, self.filters.currentData()

        def work(_):
            found = albums.tracks(self.db, "all" if name == "with" else name)
            return [t for t in found if name != "with" or t["has_lyrics"] or t["lyrics_file"]]

        def show(found):
            if request == self.request:
                self.table.tracks.set_tracks(found)
                self._count()

        self.context.tasks.start(work, show)
        if self.track:
            self.track = self.db.one("SELECT * FROM tracks WHERE id=?", (self.track["id"],)) or self.track

    def search(self, text: str) -> None:
        self.text_filter = text
        self.delay.start()

    def _filter(self) -> None:
        self.table.tracks.filter(self.text_filter)
        self._count()

    def _count(self) -> None:
        self.count.setText(plural(len(self.table.tracks.shown), "song"))

    def open(self, track_id: int) -> None:
        track = self.db.one("SELECT * FROM tracks WHERE id=?", (track_id,))
        if track:
            self._choose(track)

    def _choose(self, track: dict) -> None:
        if self.track and track["id"] == self.track["id"]:
            return
        if self.may_leave():
            self.track = track
            album = albums.album(self.db, track["album_id"]) if track["album_id"] else None
            self.context.follow_album(album)
            self._reload()

    def may_leave(self) -> bool:
        """Ask before unsaved lyrics would be lost."""
        if not self.dirty:
            return True
        choice = QMessageBox.question(
            self, "Unsaved lyrics", f"Save the lyrics for {self.track['title']} first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Save:
            return self.save()
        return choice == QMessageBox.StandardButton.Discard

    def _reload(self) -> None:
        try:
            self.words, source = lyrics.load(self.track)
        except (OSError, ValueError) as error:
            self.words, source = Lyrics(), str(error)
        self.source.setText(source)
        self.dirty = False
        self._show_track()
        self.tabs.setCurrentIndex(PREVIEW if self.words.lines else TEXT)
        self._tab(self.tabs.currentIndex())

    def _show_track(self) -> None:
        track = self.track
        self.name.setText(f"{track['title'] or Path(track['path']).stem}, {display_artist(track['artist'])}" if track
                          else "Choose a song")
        if not track:
            self.source.setText("Pick one on the left to add or synchronize its lyrics.")
        for item in (self.tabs, self.pages, self.import_button, self.find_button, self.play_button, self.seek):
            item.setEnabled(track is not None)
        self.clock.setText(f"0:00 / {format_duration(track['duration'])}" if track else "")
        self.seek.setRange(0, int((track["duration"] or 0) * 1000) if track else 0)
        self.seek.setValue(self.player.position if self.here else 0)
        self._player_changed()
        self._show_words()

    # Editing ----------------------------------------------------------------
    def _show_words(self) -> None:
        self.filling = True
        place = max(0, self.lines.currentRow())
        self.lines.setRowCount(len(self.words.lines))
        for index, line in enumerate(self.words.lines):
            self.lines.setItem(index, 0, QTableWidgetItem("" if line.time is None else lyrics.stamp(line.time)))
            self.lines.setItem(index, 1, QTableWidgetItem(line.text))
        if self.words.lines:
            self.lines.setCurrentCell(min(place, len(self.words.lines) - 1), 1)
        shown = lyrics.render(self.words) if self.words.lines else ""
        if self.tabs.currentIndex() != TEXT or not self.dirty:
            self.text.setPlainText(shown)
        self.filling = False
        self._state()

    def _state(self) -> None:
        total, timed = sum(bool(line.text) for line in self.words.lines), self.words.timed
        for item in (*self.sync_buttons, self.shift_button):
            item.setEnabled(bool(self.words.lines))
        self.save_button.setEnabled(self.dirty and total > 0)
        self.revert_button.setEnabled(self.dirty)
        self.embed_button.setEnabled(bool(self.track) and total > 0 and not self.dirty)
        notes = []
        if total:
            notes.append(f"{timed} of {plural(len(self.words.lines), 'line')} timed")
        times = [line.time for line in self.words.lines if line.time is not None]
        if times != sorted(times):
            notes.append("some times are out of order")
        if self.dirty:
            notes.append("not saved")
        self.state.setText(", ".join(notes))
        self._follow()

    def _edited(self) -> None:
        self.dirty = True
        self._show_words()

    def _tab(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.timing.setVisible(index != TEXT)
        self._show_words()

    def _text_edited(self) -> None:
        if not self.filling:
            self.words = lyrics.parse(self.text.toPlainText())
            self.dirty = True
            self._state()

    def _cell_edited(self, item: QTableWidgetItem) -> None:
        if self.filling:
            return
        line = self.words.lines[item.row()]
        if item.column() == 1:
            line.text = item.text().strip()
        elif not item.text().strip():
            line.time = None
        else:
            typed = lyrics.parse(f"[{item.text().strip()}]x")
            if typed.timed:
                line.time = typed.lines[0].time
            else:
                self.context.message.emit("Write times as minutes:seconds, for example 01:23.45")
        self._edited()

    def _mark(self) -> None:
        place = self.lines.currentRow()
        if place < 0 or not self.here:
            self.context.message.emit("Press Play first, then mark each line as it is sung")
            return
        self.words.lines[place].time = self.player.position / 1000
        following = next((i for i in range(place + 1, len(self.words.lines)) if self.words.lines[i].text), place)
        self._edited()
        self.lines.setCurrentCell(following, 1)
        self._focus_words()

    def _nudge(self, seconds: float) -> None:
        line = self.words.lines[max(0, self.lines.currentRow())]
        if line.time is not None:
            line.time = max(0.0, line.time + seconds)
            self._edited()

    def _clear_time(self) -> None:
        self.words.lines[max(0, self.lines.currentRow())].time = None
        self._edited()

    def _shift(self) -> None:
        lyrics.shift(self.words, self.shift_by.value())
        self._edited()

    # Playing ------------------------------------------------------------------
    @property
    def here(self) -> bool:
        """The song on this page is the one in the player."""
        return self.player.is_on(self.track)

    def _play(self) -> None:
        if self.here:
            self.player.toggle()
        else:
            self.player.play([self.track])
        self._focus_words()

    def _focus_words(self) -> None:
        (self.preview if self.tabs.currentIndex() == PREVIEW else self.lines).setFocus()

    def _play_line(self) -> None:
        at = int(max(0.0, (self.words.lines[max(0, self.lines.currentRow())].time or 0) - .5) * 1000)
        if not self.here:
            self.player.play([self.track], at=at)
            return
        self.player.seek(at)
        if not self.player.playing:
            self.player.toggle()

    def _player_changed(self) -> None:
        """Follow the player: when it goes to its next song, so does this page, unless you are editing."""
        before, self.heard = self.heard, self.player.track
        self.play_button.setText("Pause" if self.here and self.player.playing else "Play")
        if self.isVisible() and before and self.heard and before["id"] != self.heard["id"] and not self.dirty \
                and self.track and self.track["id"] == before["id"]:
            self.open(self.heard["id"])

    def _moved(self, position: int) -> None:
        if not self.here or not self.isVisible():
            return
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        self.clock.setText(f"{format_duration(position // 1000)} / {format_duration(self.track['duration'])}")
        self._follow()

    def _follow(self) -> None:
        """Highlight the line being sung."""
        place = lyrics.current_line(self.words, self.player.position / 1000) if self.here else -1
        if self.tabs.currentIndex() == PREVIEW:
            waiting = place < 0 or any(line.time is None and line.text for line in self.words.lines)
            self.preview.show_line(self.words, max(0, self.lines.currentRow()) if waiting else place)
        elif self.tabs.currentIndex() == SYNC:
            self.filling = True
            for index in range(self.lines.rowCount()):
                for cell in (self.lines.item(index, 0), self.lines.item(index, 1)):
                    if cell:
                        cell.setForeground(QColor(theme.LABEL if index == place else theme.TEXT))
            self.filling = False

    # Files ----------------------------------------------------------------------
    def save(self) -> bool:
        try:
            path = lyrics.save(self.db, self.track, self.words)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Lyrics", file_writer.reason(error))
            return False
        self.dirty = False
        self.source.setText(f"From {path.name}")
        self._show_words()
        self.context.message.emit(f"Saved {path.name}")
        self.context.library_changed.emit()
        return True

    def _embed(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, "Embed lyrics", f"Write these lyrics into "
                          f"{Path(self.track['path']).name}?\n\nThe song is backed up first and its audio is checked. You can "
                          "undo this in Settings.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        self.context.files_changing()
        track_id, words, compact = self.track["id"], self.words, self.db.setting("backup_mode") == "compact"

        def done(_):
            self.context.message.emit("Lyrics are now in the song")
            self.context.library_changed.emit()

        self.context.tasks.start(lambda _: lyrics.embed(self.db, track_id, words, compact), done,
                                 lambda error: QMessageBox.warning(self, "Lyrics", file_writer.reason(error)), critical=True)

    def _import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import lyrics", str(Path(self.track["path"]).parent),
                                              "Lyrics (*.lrc *.txt)")
        if path:
            self.import_file(path)

    def import_file(self, path: str) -> None:
        try:
            self.words = lyrics.read_file(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Lyrics", file_writer.reason(error))
            return
        self._take(f"Imported from {Path(path).name}")

    def _take(self, source: str) -> None:
        """Show lyrics that came from elsewhere. They are not saved yet."""
        self.source.setText(source)
        self.dirty = False                 # so the text tab also takes the imported words
        self._show_words()
        self.dirty = True
        self._state()

    def _find_online(self) -> None:
        track = self.track

        def use(found):
            if self.track and self.track["id"] == track["id"]:
                self.words = lyrics.parse(found.text)
                self._take("From LRCLIB, not saved yet")
                self.tabs.setCurrentIndex(SYNC)

        FindDialog(self, self.context, track, use).open()

    def find_missing(self) -> None:
        """Choose how many songs to look up."""
        if self.progress.task:
            self.context.message.emit("A search is already running. Stop it first to start another.")
        else:
            BulkLyricsDialog(self, self.context, self.find_for).open()

    def find_for(self, songs: list[dict], again: bool = False) -> None:
        """Look the songs up in the background, then show the results for review."""
        def work(t):
            return lyrics_search.find_many(
                self.context.http, songs, t.cancelled, lambda *s: t.post(self.progress.step, *s),
                lambda track, good: lyrics_search.remember(self.db, track, good), workers=4, max_age=DAY if again else 30 * DAY)

        def done(result):
            self.progress.end()
            found, checked, problem = result
            if problem:
                self.context.message.emit(problem)
            if found:
                if not self.isVisible():
                    self.context.show_page.emit("lyrics")
                FoundDialog(self, self.context, found, checked).open()
            elif not problem:
                self.context.message.emit(f"No lyrics found for {plural(checked, 'song')}")
            self.window().pages["todo"].stale = True

        def failed(error):
            self.progress.end()
            QMessageBox.warning(self, "Lyrics", str(error))

        self.progress.begin(self.context.tasks.start(work, done, failed, keep_result=True), "Looking for lyrics")

    def _import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder of lyrics files")
        if folder:
            self.match_folder(folder)

    def match_folder(self, folder: str) -> None:
        def work(_):
            paths = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in (".lrc", ".txt") and p.is_file())
            return lyrics.match_files(self.db, paths)

        def show(found):
            if found:
                ImportDialog(self, self.context, found).open()
            else:
                self.context.message.emit("That folder has no .lrc or .txt files")

        self.context.tasks.start(work, show, lambda e: self.context.message.emit(str(e)))

    def _export(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Export lyrics to")
        if not folder or self.progress.task:
            return

        def done(report):
            self.progress.end()
            show_report(self, report, "exported", "Exported lyrics for", "Lyrics")

        self.progress.begin(self.context.tasks.start(
            lambda t: lyrics.export_all(self.db, Path(folder), t.cancelled, lambda *s: t.post(self.progress.step, *s)),
            done, lambda error: (self.progress.end(), self.context.message.emit(str(error))), critical=True), "Exporting")
