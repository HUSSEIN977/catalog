"""Fix one album at a time: its old and new values, one approval, then the next record."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem, QWidget

from services import albums, lyrics_search, metadata_tools, spotify_import, todo
from ui.context import Context
from ui.lyrics_dialog import kind_name, save_found
from ui.metadata_page import MatchDialog
from ui.artwork_preview import show_report
from ui.review_dialog import ChangeTable, backup_choice, tag_steps, write_tags
from ui.shelf_page import AlbumBand
from ui.widgets.common import Progress, button, column, label, row
from utils.text import plural

ENOUGH = 65                     # below this a MusicBrainz match is more likely to be another album


class FixPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db = context, context.db
        self.job, self.queue, self.place = "numbers", [], 0
        self.album: dict | None = None
        self.task = None               # looking something up
        self.writing = False
        self.halted = False            # left while looking something up
        self.found: list[lyrics_search.Found] = []
        layout = column(self, (28, 8, 28, 18), 12)
        self.band = AlbumBand(context, songs=False)
        layout.addWidget(self.band)
        self.status = label("", "muted", wrap=True)
        layout.addWidget(self.status)
        self.changes = ChangeTable()
        self.changes.changed.connect(self._count)
        self.songs = QTableWidget(0, 4)
        self.songs.setHorizontalHeaderLabels(["Song", "Found as", "New lyrics", "Match"])
        self.songs.verticalHeader().hide()
        self.songs.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.songs.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.songs.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for index, width in ((1, 250), (2, 160), (3, 70)):
            self.songs.setColumnWidth(index, width)
        self.songs.itemChanged.connect(lambda _: self._count())
        self.songs.currentCellChanged.connect(lambda place, *_: self._read(place))
        self.words = QPlainTextEdit()
        self.words.setReadOnly(True)
        self.lyrics = QSplitter()
        self.lyrics.addWidget(self.songs)
        self.lyrics.addWidget(self.words)
        self.lyrics.setSizes([760, 320])
        layout.addWidget(self.changes, 1)
        layout.addWidget(self.lyrics, 1)
        self.filler = QWidget()
        layout.addWidget(self.filler, 1)
        self.progress = Progress()
        self.progress.stop.hide()
        layout.addWidget(self.progress)
        self.go = button("", self._apply, "primary")
        self.skip = button("Skip this album", self.next)
        self.leave = button("Leave as it is", self._leave, tip="Take this album off this shelf without changing it")
        self.other = button("Choose the release", self._choose, tip="Pick the right MusicBrainz release yourself")
        self.backup = backup_choice(context.db)
        self.note = label("You can undo this in Settings.", "muted")
        layout.addLayout(row(self.go, self.skip, self.leave, self.other, None, self.note, self.backup))
        context.waiting.connect(lambda text: self.task and self.status.setText(text))

    # Which album ----------------------------------------------------------------
    def start(self, job: str, queue: list[int], place: int) -> None:
        if self.writing:
            self.context.message.emit("The last album is still being changed")
            return
        self.job, self.queue, self.place = job, queue, place
        self._show()

    def next(self) -> None:
        self.place += 1
        self._show()

    def _finish(self) -> None:
        """This album is done, so it leaves the queue."""
        del self.queue[self.place]
        self._show()

    def _show(self) -> None:
        self._cancel()
        self.halted = False
        self.album = None
        while self.queue and self.album is None:
            self.place %= len(self.queue)
            self.album = albums.album(self.db, self.queue[self.place])
            if self.album is None:                        # an edit moved its songs to another album
                del self.queue[self.place]
        if self.album is None:
            self.context.message.emit("That shelf is empty now")
            self.context.show_page.emit("todo")
            return
        self.context.follow_album(self.album)
        self.band.show_album(self.album, f"{todo.JOBS[self.job]}, album {self.place + 1:,} of {len(self.queue):,}")
        self.found = []
        self.changes.set_changes([])
        self.other.setVisible(self.job == "numbers")
        self.backup.setVisible(self.job != "lyrics")
        self.note.setText("Saved beside the songs. The songs themselves stay as they are." if self.job == "lyrics"
                          else "You can undo this in Settings.")
        self._tables(False)
        self._count()
        {"numbers": self._numbers, "genres": self._genres, "lyrics": self._lyrics}[self.job]()

    def _tables(self, filled: bool) -> None:
        self.changes.setVisible(filled and self.job != "lyrics")
        self.lyrics.setVisible(filled and self.job == "lyrics")
        self.filler.setVisible(not filled)

    def _cancel(self) -> None:
        if self.task:
            self.task.cancel()
            self.task = None

    def hideEvent(self, event):
        if not event.spontaneous():                       # not when the window is only minimised
            self.halted = self.task is not None
            self._cancel()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.halted:
            self._show()
        elif self.album:
            self.context.follow_album(self.album)

    def _look(self, text: str, work, show) -> None:
        self.status.setText(text)

        def done(result):
            if task is self.task:
                self.task = None
                show(result)

        def failed(error):
            if task is self.task:
                self.task = None
                self.status.setText(str(error))

        task = self.task = self.context.tasks.start(work, done, failed)

    # What to change -----------------------------------------------------------------
    def _numbers(self) -> None:
        album = self.album

        def work(task):
            saved = [c for c in metadata_tools.load_proposals(self.db) if c.track["album_id"] == album["id"]]
            if any(c.field in ("track_no", "track_total") for c in saved):
                return saved, "From your earlier online search."
            songs = albums.album_tracks(self.db, album["id"])
            match = self.context.matcher.best("" if album["compilation"] else album["artist"], album["title"], songs,
                                              task.cancelled)
            if match is None or not match.matched or match.score < ENOUGH:
                return [], ("MusicBrainz has no confident match for this album. Choose the release yourself, "
                            "or leave the album as it is.")
            missing = len(match.pairs) - match.matched
            extra = f" {plural(missing, 'song')} could not be matched and will not change." if missing else ""
            return self.context.matcher.suggest(match), (f"Matched with {match.release.title}, "
                                                         f"{match.release.summary()}, {match.score}%.{extra}")

        self._look("Looking this album up on MusicBrainz", work, lambda result: self._suggest(*result))

    def _genres(self) -> None:
        album = self.album["id"]
        self._look("Reading your Spotify list", lambda _: [c for c in spotify_import.suggestions(self.db)
                                                          if c.track["album_id"] == album],
                   lambda found: self._suggest(found, "From your Spotify list." if found else "Nothing left to fill in."))

    def _suggest(self, changes: list, note: str) -> None:
        self.changes.set_changes(changes)
        self.status.setText(note + (" Double-click a new value to correct it." if changes else ""))
        self._tables(bool(changes))
        self._count()

    def _choose(self) -> None:
        self._cancel()
        MatchDialog(self, self.context, self.album, albums.album_tracks(self.db, self.album["id"]),
                    lambda changes: self._suggest(changes, "From the release you chose.")).open()

    def _lyrics(self) -> None:
        songs = [t for t in albums.album_tracks(self.db, self.album["id"]) if not t["has_lyrics"] and not t["lyrics_file"]]

        def work(task):
            return lyrics_search.find_many(self.context.http, songs, task.cancelled,
                                           checked_one=lambda t, good: lyrics_search.remember(self.db, t, good), workers=4)

        def show(result):
            found, checked, problem = result
            self.found = found
            self.songs.blockSignals(True)
            self.songs.setRowCount(len(found))
            for index, item in enumerate(found):
                for place, text in enumerate((item.track["title"] or "", f"{item.title}, {item.artist}", kind_name(item),
                                              f"{item.score}%")):
                    self.songs.setItem(index, place, QTableWidgetItem(text))
                tick = self.songs.item(index, 0)
                tick.setFlags(tick.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                tick.setCheckState(Qt.CheckState.Checked if item.ticked else Qt.CheckState.Unchecked)
            self.songs.blockSignals(False)
            if found:
                self.songs.setCurrentCell(0, 0)
                self._read(0)
            self.status.setText(problem or f"Found lyrics for {len(found)} of {plural(checked, 'song')} on LRCLIB." + (
                " Untick what does not belong." if found else " Skip to the next album."))
            self._tables(bool(found))
            self._count()

        self._look("Looking for lyrics on LRCLIB", work, show)

    def _read(self, place: int) -> None:
        self.words.setPlainText(self.found[place].text if 0 <= place < len(self.found) else "")

    # Approving -------------------------------------------------------------------------
    def _ticked(self) -> list[lyrics_search.Found]:
        return [f for i, f in enumerate(self.found)
                if self.songs.item(i, 0) and self.songs.item(i, 0).checkState() == Qt.CheckState.Checked]

    def _count(self) -> None:
        if self.job == "lyrics":
            count = len(self._ticked())
            self.go.setText(f"Save lyrics for {plural(count, 'song')}" if count else "Save lyrics")
        else:
            count = sum(not s["skip"] for s in tag_steps(self.changes.model_.everything))
            self.go.setText(f"Change {plural(count, 'song')}" if count else "Change songs")
        self.go.setEnabled(count > 0 and not self.writing)
        for item in (self.skip, self.leave, self.other):
            item.setEnabled(not self.writing)

    def _apply(self) -> None:
        self.writing = True
        self._count()

        def done(report):
            self.writing = False
            self.progress.end()
            if report.failed or report.cancelled:
                show_report(self, report, "changed", "Updated", "Fix album")
            else:
                self.context.message.emit(f"{plural(report.changed, 'song')} done")
            if self.isVisible():
                self._finish() if report.changed else self._show()
            self.context.library_changed.emit()

        def failed(error):
            self.writing = False
            self.progress.end()
            self.status.setText(str(error))
            self._count()

        if self.job == "lyrics":
            task = save_found(self.context, self._ticked(), self.progress.step, done, failed)
        else:
            steps = [s for s in tag_steps(self.changes.model_.everything) if not s["skip"]]
            task = write_tags(self.context, steps, self.backup.currentData() == "compact", todo.JOBS[self.job],
                              self.progress.step, done, failed)
        if task:
            self.progress.begin(task, "Starting")

    def _leave(self) -> None:
        todo.leave_alone(self.db, self.album["id"], self.job)
        self.window().pages["todo"].stale = True
        self._finish()
