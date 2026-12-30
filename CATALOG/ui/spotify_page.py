from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFileDialog, QMessageBox, QStackedWidget, QWidget

import config
from services import spotify_import as spotify
from services.spotify_import import MISSING, OWNED, POSSIBLE
from ui import theme
from ui.context import Context
from ui.review_dialog import ReviewDialog
from ui.widgets.common import Empty, Progress, button, column, label, row, title
from ui.widgets.rows import RowTable
from utils.text import display_artist, format_duration, plural

NAMES = {OWNED: "Owned", POSSIBLE: "Possible match", MISSING: "Missing"}
FILTERS = {
    "all": ("All songs", lambda e: True), OWNED: ("Owned", lambda e: e["state"] == OWNED),
    POSSIBLE: ("Possible matches", lambda e: e["state"] == POSSIBLE), MISSING: ("Missing", lambda e: e["state"] == MISSING),
    "different": ("Owned, details differ", lambda e: e["state"] == OWNED and e["differences"]),
    "repeated": ("Listed more than once", lambda e: e["repeated"]),
}


class SpotifyPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db = context, context.db
        self.entries: list[dict] = []
        self.changes: list = []              # what the list would put on your songs
        self.stale, self.text = True, ""
        layout = column(self)
        self.count = label("", "muted")
        self.filter = QComboBox()
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for key, (name, _) in FILTERS.items():
            self.filter.addItem(name, key)
        self.filter.currentIndexChanged.connect(lambda _: self._filter())
        self.load_button = button("Choose CSV file", self._choose)
        layout.addLayout(row(title("Your Spotify CSV"), None, self.count, self.filter, self.load_button, spacing=14))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.table = RowTable((("Status", 120), ("Match", 60), ("Title", 240), ("Artist", 180), ("Album", 200), ("Time", 56),
                               ("Genre", 150), ("Mood", 84), ("In your library", 300), ("What differs", 420)), self._cells, self._color)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._buttons())
        self.table.rows.modelReset.connect(self._buttons)
        body = QWidget()
        inner = column(body, (0, 0, 0, 0))
        self.facts = label("", size=15, wrap=True)
        inner.addWidget(self.facts)
        inner.addWidget(self.table, 1)
        self.same = button("Same song", lambda: self._decide(True), tip="Confirm the library track shown for the selected songs")
        self.other = button("Not the same", lambda: self._decide(False), tip="Mark the selected songs as missing")
        self.edit = button("Edit tags", self._edit)
        self.fill = button("Put the CSV's details on my songs", self._suggest, "primary", tip="Title, artist, album, genre and release date. You see every change before anything is written.")
        self.save = button("Save missing songs", self._save)
        inner.addLayout(row(self.same, self.other, self.edit, None, self.fill, self.save))
        self.pages = QStackedWidget()
        self.pages.addWidget(body)
        self.pages.addWidget(Empty("Match your songs with your CSV",
                                   "Choose the song list you exported from Spotify. CATALOG finds each song in your library, then you can put the CSV's "
                                   "titles, artists, albums, genres and dates on them. You see every change first. Songs you add later are matched too.", "Choose CSV file", self._choose))
        self.pages.setCurrentIndex(1)
        layout.addWidget(self.pages, 1)
        context.library_changed.connect(self._library_changed)
        self._buttons()

    def showEvent(self, event):
        super().showEvent(event)
        if self.stale:
            self.compare()

    def _library_changed(self) -> None:
        self.stale = True
        if self.isVisible():
            self.compare()

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Song list", self.db.setting("spotify_file") or str(config.HOME), "CSV files (*.csv *.txt)")
        if not path:
            return
        add = False
        if self.entries:
            box = QMessageBox(QMessageBox.Icon.Question, "Song list", f"You already have a list of {plural(len(self.entries), 'song')}.",
                              parent=self)
            box.setInformativeText("Add this file to it, or use only the new file? Songs that are in both take the new file's details.")
            both, only = (box.addButton(text, QMessageBox.ButtonRole.AcceptRole) for text in ("Add to the list", "Use only this file"))
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() not in (both, only):
                return
            add = box.clickedButton() is both
        self.compare(path, add)

    def compare(self, path: str = "", add: bool = False) -> None:
        if self.progress.task:
            self.progress.task.cancel()
        self.stale = False
        self.load_button.setEnabled(False)

        def work(t):
            loaded = spotify.load(self.db, path, add) if path else None
            if self.db.value("SELECT COUNT(*) FROM spotify"):
                spotify.compare(self.db, t.cancelled, lambda *s: t.post(self.progress.step, *s))
            return loaded, spotify.entries(self.db), spotify.details(self.db)

        def done(result):
            self.progress.end()
            self.load_button.setEnabled(True)
            loaded, self.entries, self.changes = result
            self._show()
            if loaded:
                self.context.recounted.emit()                # the shelf can now filter by these genres and moods
                self.context.message.emit(f"Read {plural(loaded[0], 'song')}" + (
                    f", skipped {plural(loaded[1], 'row')} without a title or artist" if loaded[1] else ""))

        def failed(error):
            self.progress.end()
            self.load_button.setEnabled(True)
            QMessageBox.warning(self, "Spotify list", str(error))

        self.progress.begin(self.context.tasks.start(work, done, failed, keep_result=True), "Reading the list")

    def _show(self) -> None:
        self.pages.setCurrentIndex(0 if self.entries else 1)
        for index, (key, (name, test)) in enumerate(FILTERS.items()):
            self.filter.setItemText(index, f"{name} ({sum(bool(test(e)) for e in self.entries):,})")
        owned = {e["track"]["id"] for e in self.entries if e["state"] == OWNED and e["track"]}
        total = self.db.value("SELECT COUNT(*) FROM tracks WHERE missing=0 AND error IS NULL")
        songs = len({c.track["id"] for c in self.changes})
        self.facts.setText(f"{len(owned):,} of your {plural(total, 'song')} are in this CSV. " + (
            f"It can fill in or correct {plural(len(self.changes), 'detail')} on {plural(songs, 'song')}." if songs else
            "They already have its details." if owned else ""))
        self._filter()

    def search(self, text: str) -> None:
        self.text = text
        self._filter()

    def _filter(self) -> None:
        test, words = FILTERS[self.filter.currentData()][1], self.text.casefold().split()
        shown = [e for e in self.entries if test(e) and (not words or all(
            w in f"{e['title']} {e['artist']} {e['album']}".casefold() for w in words))]
        self.table.rows.show(shown)
        self.count.setText(plural(len(shown), "song"))

    def _cells(self, entry: dict) -> tuple:
        track = entry["track"]
        status = NAMES[entry["state"]] + (", confirmed" if entry["decided"] and entry["state"] == OWNED else "")
        notes = (["Listed more than once"] if entry["repeated"] else []) + entry["differences"]
        return (status, f"{entry['score']}%" if track else "", entry["title"], display_artist(entry["artist"]), entry["album"],
                format_duration(entry["duration"]) if entry["duration"] else "", spotify.genre_name(entry["genre"]), entry["mood"],
                f"{track['title']}, {display_artist(track['artist'])}" if track else "", ". ".join(notes))

    def _color(self, entry: dict, place: int) -> str | None:
        if place == 0:
            return {OWNED: theme.GOOD, POSSIBLE: theme.LABEL}.get(entry["state"], theme.MUTED)
        return theme.TEXT if place == 2 else theme.MUTED

    def _buttons(self) -> None:
        chosen = self.table.chosen()
        matched = [e for e in chosen if e["track"]]
        self.same.setEnabled(any(not e["decided"] for e in matched))
        self.other.setEnabled(bool(matched))
        self.edit.setEnabled(bool(matched))
        self.fill.setEnabled(bool(self.changes))
        self.save.setEnabled(any(e["state"] == MISSING for e in self.entries))

    def _decide(self, same: bool) -> None:
        spotify.decide(self.db, [e["id"] for e in self.table.chosen() if e["track"]], same)
        self.entries, self.changes = spotify.entries(self.db), spotify.details(self.db)
        self._show()
        self.context.recounted.emit()

    def _edit(self) -> None:
        self.context.edit_tracks.emit(list({e["track"]["id"] for e in self.table.chosen() if e["track"]}))

    def _suggest(self) -> None:
        changes = spotify.details(self.db)             # fresh, so nothing written since is suggested again
        if changes:
            ReviewDialog(self, self.context, changes, "Review the details from your CSV", "Details from CSV").open()
        else:
            self.context.message.emit("Your songs already have the details in this CSV")

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save missing songs", "missing songs.csv", "CSV (*.csv)")
        if path:
            try:
                self.context.message.emit(f"Saved {plural(spotify.save_missing(self.db, path), 'song')} to {Path(path).name}")
            except OSError as error:
                QMessageBox.warning(self, "Spotify list", str(error))
