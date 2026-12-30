"""Edit tags on one or many tracks, look albums up online, and review suggestions."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QWidget)

from services import albums, metadata_tools, tags
from services.metadata_match import Match
from services.metadata_tools import Change
from ui import theme
from ui.album_actions import to_bin
from ui.list_dialog import choose_list
from ui.context import Context
from ui.library import TrackTable
from ui.review_dialog import ReviewDialog
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import format_duration, plural

FILTERS = tuple(albums.FILTERS)
EDITABLE = ("title", "artist", "album_artist", "album", "track_no", "track_total", "disc_no", "disc_total", "date",
            "genre", "composer", "comment")


class Editor(QWidget):
    """Fields for the selected tracks. Only fields you touch are changed."""

    def __init__(self, context: Context, review):
        super().__init__()
        self.context, self.review, self.tracks = context, review, []
        self.setObjectName("page")
        layout = column(self, (22, 4, 14, 8), 10)
        self.heading, self.note = title("", 19), label("", "muted", wrap=True)
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        layout.addWidget(self.note)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(7)
        self.fields: dict[str, QLineEdit | QPlainTextEdit] = {}
        for name in EDITABLE:
            widget = QPlainTextEdit() if name == "comment" else QLineEdit()
            if name == "comment":
                widget.setFixedHeight(66)
                widget.setTabChangesFocus(True)
            widget.textChanged.connect(lambda *_, n=name: self._touched(n))
            self.fields[name] = widget
            form.addRow(tags.FIELDS[name], widget)
        self.compilation = QCheckBox("Album by various artists")
        self.compilation.clicked.connect(lambda _: self._touched("compilation"))
        form.addRow("", self.compilation)
        layout.addLayout(form)
        self.form = form
        self.touched: set[str] = set()
        self.loading = False
        self.go = button("Review changes", self._review, "primary")
        self.reset = button("Undo typing", lambda: self.show_tracks(self.tracks))
        layout.addLayout(row(self.go, self.reset, None))
        self.art = button("Change cover", lambda: context.show_artwork.emit(self.tracks[0]["album_id"]), "flat")
        self.lyrics = button("Lyrics", lambda: context.show_lyrics.emit(self.tracks[0]["id"]), "flat")
        layout.addLayout(row(self.art, self.lyrics, None))
        layout.addStretch(1)
        self.numbers()
        self.show_tracks([])

    def numbers(self) -> None:
        """Track and disc numbers, only if the settings ask for them."""
        for name in ("track_no", "track_total", "disc_no", "disc_total"):
            self.form.setRowVisible(self.fields[name], self.context.db.setting("track_numbers") == "1")

    def show_tracks(self, tracks: list[dict]) -> None:
        self.tracks, self.loading = tracks, True
        self.touched.clear()
        one = tracks[0] if len(tracks) == 1 else None
        self.heading.setText((one["title"] or "Untitled") if one else
                             f"{len(tracks):,} songs selected" if tracks else "Select songs to edit")
        self.note.setText("" if one else "Fields you leave alone keep their own value in every song." if tracks else
                          "Pick one song, or several with Ctrl or Shift, to edit them together.")
        for name, widget in self.fields.items():
            values = {t[name] for t in tracks}
            mixed = len(values) > 1
            value = "" if mixed or not tracks else next(iter(values))
            text = "" if value is None else str(value)
            widget.setPlainText(text) if isinstance(widget, QPlainTextEdit) else widget.setText(text)
            widget.setPlaceholderText("Several values" if mixed else "")
            widget.setEnabled(bool(tracks))
        states = {bool(t["compilation"]) for t in tracks}
        self.compilation.setTristate(len(states) > 1)
        self.compilation.setCheckState(Qt.CheckState.PartiallyChecked if len(states) > 1 else
                                       Qt.CheckState.Checked if states == {True} else Qt.CheckState.Unchecked)
        self.compilation.setEnabled(bool(tracks))
        self.art.setEnabled(bool(tracks and tracks[0]["album_id"] and len({t["album_id"] for t in tracks}) == 1))
        self.lyrics.setEnabled(one is not None)
        self.loading = False
        self._state()

    def _touched(self, name: str) -> None:
        if not self.loading:
            self.touched.add(name)
            if name == "compilation":
                self.compilation.setTristate(False)
            self._state()

    def _state(self) -> None:
        self.go.setEnabled(bool(self.touched))
        self.reset.setEnabled(bool(self.touched))

    def _review(self) -> None:
        changes = []
        for name in (*EDITABLE, "compilation"):
            if name not in self.touched:
                continue
            widget = self.compilation if name == "compilation" else self.fields[name]
            text = (widget.isChecked() if name == "compilation" else
                    widget.toPlainText() if name == "comment" else widget.text())
            try:
                value = tags.clean(name, text)
            except ValueError as error:
                QMessageBox.information(self, "Check this field", str(error))
                widget.setFocus()
                return
            changes += [Change(t, name, value, "You") for t in self.tracks
                        if (bool(t[name]) if name == "compilation" else t[name]) != value]
        if changes:
            self.review(changes)
        else:
            self.context.message.emit("These tracks already have those values")


class MatchDialog(QDialog):
    """Pick the right release for one album and see how its tracks line up."""

    def __init__(self, parent, context: Context, album: dict, tracks: list[dict], review):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.context, self.album, self.tracks, self.review = context, album, tracks, review
        self.match: Match | None = None
        self.task = None
        self.setWindowTitle("Find online")
        self.resize(1080, 680)
        layout = column(self, (22, 20, 22, 18))
        layout.addWidget(title(album["title"], 21))
        self.artist, self.name = QLineEdit(album["artist"]), QLineEdit(album["title"])
        self.name.returnPressed.connect(self.search)
        self.artist.returnPressed.connect(self.search)
        layout.addLayout(row(label("Artist"), self.artist, label("Album"), self.name, button("Search", self.search)))
        self.releases = QListWidget()
        self.releases.setWordWrap(True)
        self.releases.setObjectName("list")
        self.releases.currentItemChanged.connect(lambda item, _: item and self._compare(item.data(Qt.ItemDataRole.UserRole)))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Your file", "Time", "On this release", "Time", "Match"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for index, width in enumerate((260, 60, 270, 60, 60)):
            self.table.setColumnWidth(index, width)
        split = QSplitter()
        split.addWidget(self.releases)
        split.addWidget(self.table)
        split.setSizes([320, 720])
        layout.addWidget(split, 1)
        self.status = label("", "muted", wrap=True)
        self.go = button("Review suggestions", self._use, "primary", enabled=False)
        layout.addLayout(row(self.status, None, button("Close", self.reject), self.go))
        self.finished.connect(lambda _: self.task and self.task.cancel())
        context.waiting.connect(self.status.setText)
        self.search()

    def _run(self, work, done) -> None:
        if self.task:
            self.task.cancel()
        self.go.setEnabled(False)
        self.task = self.context.tasks.start(work, done, lambda error: self.status.setText(str(error)))

    def search(self) -> None:
        self.releases.clear()
        self.table.setRowCount(0)
        self.status.setText("Searching MusicBrainz")
        artist, name = self.artist.text(), self.name.text()
        self._run(lambda task: self.context.matcher.releases(artist, name, self.tracks, task.cancelled), self._list)

    def _list(self, releases) -> None:
        if not releases:
            self.status.setText("No matching release found. Try a shorter album title.")
            return
        for release in releases:
            item = QListWidgetItem(f"{release.artist}: {release.title}\n"
                                   f"{', '.join(p for p in (release.summary(), plural(release.track_count, 'track')) if p)}")
            item.setData(Qt.ItemDataRole.UserRole, release)
            self.releases.addItem(item)
        self.releases.setCurrentRow(0)

    def _compare(self, release) -> None:
        self.status.setText("Comparing tracks")
        self._run(lambda task: self.context.matcher.match(release, self.tracks, task.cancelled), self._show)

    def _show(self, match: Match) -> None:
        self.match = match
        self.table.setRowCount(len(match.pairs))
        for index, (local, remote, score) in enumerate(match.pairs):
            place = f"{remote.disc}-{remote.number:02}" if remote and remote.discs > 1 else f"{remote.number:02}" if remote else ""
            for column_index, text in enumerate((
                    local["title"] or "", format_duration(local["duration"]),
                    f"{place}  {remote.title}" if remote else "Not on this release",
                    format_duration(remote.length) if remote and remote.length else "", f"{score}%" if remote else "")):
                cell = QTableWidgetItem(text)
                if not remote or score < 80:
                    cell.setForeground(QColor(theme.ALERT))
                self.table.setItem(index, column_index, cell)
        extra = f" Genre: {match.genre}." if match.genre else ""
        self.status.setText(f"{match.matched} of {plural(len(match.pairs), 'track')} matched, {match.score}% overall.{extra}")
        self.go.setEnabled(match.matched > 0)

    def _use(self) -> None:
        changes = self.context.matcher.suggest(self.match)
        if self.context.db.setting("track_numbers") != "1":
            changes = [c for c in changes if c.field not in ("track_no", "track_total", "disc_no", "disc_total")]
        self.accept()
        if changes:
            self.review(changes)
        else:
            self.context.message.emit("Your tags already agree with this release")


class SongsPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.db, self.request, self.text = context, context.db, 0, ""
        self.notes: dict[int, list[str]] = {}
        self.only: set[int] | None = None
        layout = column(self)
        self.filters = QComboBox()
        for name in FILTERS:
            self.filters.addItem(albums.FILTERS[name][0], name)
        self.filters.addItem("Likely mistakes", "issues")
        self.filters.setMaxVisibleItems(20)
        self.filters.currentIndexChanged.connect(lambda _: self._filter_changed())
        self.count = label("", "muted")
        self.suggestions = button("Review suggestions", self._review_saved, "primary")
        layout.addLayout(row(title("Songs"), None, self.count, self.filters, self.suggestions, spacing=14))
        self.online = button("Find online", self._find,
                             tip="Look the selected tracks' albums up in MusicBrainz")
        self.csv = button("Match with my CSV", lambda: context.show_page.emit("spotify"), "primary",
                          "Put the titles, artists, albums, genres and dates from your Spotify CSV on your songs")
        self.everything = button("Find all albums online", self._find_all)
        self.tidy = button("Suggest fixes")
        menu = QMenu(self)
        menu.addAction("Fill in empty album artists", lambda: self._suggest(metadata_tools.album_artists, True))
        menu.addAction("Standardize capital letters", lambda: self._suggest(metadata_tools.capitals, False))
        self.tidy.setMenu(menu)
        self.remove = button("Delete", lambda: to_bin(context, self, self._chosen()), enabled=False,
                             tip="Moves the selected songs to the Recycle Bin. Settings can put them back.")
        self.from_list = button("Delete from a list", lambda: choose_list(context, self),
                                tip="Delete the songs in a spreadsheet or text file, or everything that is not in it")
        self.show_all = button("Show all songs", lambda: self._limit(None), "flat")
        layout.addLayout(row(self.csv, self.online, self.everything, self.tidy, self.remove, self.from_list, self.show_all, None))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.table = TrackTable(context)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.selectionModel().selectionChanged.connect(lambda *_: (self.settle.start(), self._name_delete()))
        self.table.tracks.modelReset.connect(self._name_delete)
        self.issue = label("", "alert", wrap=True)
        left = QWidget()
        inner = column(left, (0, 0, 0, 0), 6)
        inner.addWidget(self.table, 1)
        inner.addWidget(self.issue)
        self.editor, area = Editor(context, self.review), QScrollArea()
        area.setWidget(self.editor)
        area.setWidgetResizable(True)
        area.setMinimumWidth(330)
        split = QSplitter()
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(area)
        split.setSizes([760, 360])
        split.setStretchFactor(0, 1)
        layout.addWidget(split, 1)
        self._numbers()
        self.settle = QTimer(self, singleShot=True, interval=80)
        self.settle.timeout.connect(self._selected)
        self.delay = QTimer(self, singleShot=True, interval=150)
        self.delay.timeout.connect(self._filter)
        context.library_changed.connect(self.refresh)
        context.waiting.connect(lambda text: self.progress.task and self.progress.text.setText(text))
        self._limit(None)

    def _numbers(self) -> None:
        on, place = self.db.setting("track_numbers") == "1", self.filters.findData("track_no")
        for index in (4, 5):
            self.table.setColumnHidden(index, not on)
        self.editor.numbers()
        if place >= 0 and not on:
            self.filters.removeItem(place)
        elif place < 0 and on:
            self.filters.insertItem(FILTERS.index("track_no"), albums.FILTERS["track_no"][0], "track_no")

    # Tracks -------------------------------------------------------------
    def refresh(self) -> None:
        self.request += 1
        request, name = self.request, self.filters.currentData()

        def work(_):
            notes = metadata_tools.issues(self.db)
            found = albums.tracks(self.db, "all" if name == "issues" else name)
            if name == "issues":
                found = [t for t in found if t["id"] in notes]
            return notes, found, len({c.track["id"] for c in metadata_tools.load_proposals(self.db)})

        def show(result):
            if request != self.request:
                return
            self.notes, found, waiting = result
            keep = {t["id"] for t in self._chosen()}
            if self.only is not None:
                found = [t for t in found if t["id"] in self.only]
            self.table.tracks.set_tracks(found)
            self._count()
            self.suggestions.setText(f"Review suggestions ({waiting:,})" if waiting else "Review suggestions")
            self.suggestions.setEnabled(waiting > 0)
            self._select(self.only or keep)

        self.context.tasks.start(work, show)

    def _select(self, ids: set[int]) -> None:
        self.table.clearSelection()
        model = self.table.selectionModel()
        for index, track in enumerate(self.table.tracks.shown):
            if track["id"] in ids:
                model.select(self.table.tracks.index(index, 0), model.SelectionFlag.Select | model.SelectionFlag.Rows)
        self._selected()

    def _filter_changed(self) -> None:
        self.only = None
        self.show_all.hide()
        self.refresh()

    def _limit(self, ids: list[int] | None) -> None:
        self.only = set(ids) if ids is not None else None
        self.show_all.setVisible(ids is not None)
        self.refresh()

    def edit(self, ids: list[int]) -> None:
        self.filters.blockSignals(True)
        self.filters.setCurrentIndex(0)
        self.filters.blockSignals(False)
        self._limit(ids)

    def show_filter(self, name: str) -> None:
        self.filters.setCurrentIndex(self.filters.findData(name))
        self._limit(None)

    def search(self, text: str) -> None:
        self.text = text
        self.delay.start()

    def _filter(self) -> None:
        self.table.tracks.filter(self.text)
        self._count()

    def _count(self) -> None:
        self.count.setText(plural(len(self.table.tracks.shown), "song"))

    def _name_delete(self) -> None:
        count = len(self._chosen())
        self.remove.setEnabled(count > 0)
        self.remove.setText("Delete" if not count else "Delete song" if count == 1 else f"Delete {count:,} songs")

    def _chosen(self) -> list[dict]:
        return self.table.chosen()

    def _selected(self) -> None:
        chosen = self._chosen()
        if [t["id"] for t in chosen] != [t["id"] for t in self.editor.tracks] or not self.editor.touched:
            broken = any(t["error"] or t["missing"] for t in chosen)
            self.editor.show_tracks([] if broken else chosen)
            if broken:
                self.editor.note.setText("Files that cannot be read or found cannot be edited.")
        together = {t["album_id"] for t in chosen}
        if self.isVisible() and len(together) == 1 and None not in together:
            self.context.follow_album(next(iter(together)))
        self.online.setEnabled(any(t["album_id"] for t in chosen))
        notes = self.notes.get(chosen[0]["id"], []) if len(chosen) == 1 else []
        self.issue.setText(". ".join(notes) + "." if notes else "")
        self.issue.setVisible(bool(notes))

    # Suggestions ----------------------------------------------------------
    def review(self, changes: list[Change]) -> None:
        ReviewDialog(self, self.context, changes).open()

    def _review_saved(self) -> None:
        self.context.tasks.start(lambda _: metadata_tools.load_proposals(self.db),
                                 lambda found: found and self.review(found))

    def _suggest(self, make, needs_db: bool) -> None:
        """Suggest for the selected tracks, or for everything in view when none are selected."""
        chosen = self._chosen()
        tracks = chosen if len(chosen) > 1 else list(self.table.tracks.shown)
        changes = make(self.db, tracks) if needs_db else make(tracks)
        if changes:
            self.review(changes)
        else:
            self.context.message.emit("Nothing to fix in these tracks")

    # Online -----------------------------------------------------------------
    def _find(self) -> None:
        ids = list(dict.fromkeys(t["album_id"] for t in self._chosen() if t["album_id"]))
        if len(ids) == 1:
            MatchDialog(self, self.context, albums.album(self.db, ids[0]), albums.album_tracks(self.db, ids[0]),
                        self.review).open()
        elif ids:
            self._lookup(ids, True)

    def _find_all(self) -> None:
        ids = [a["id"] for a in albums.albums(self.db)]
        done = self.db.value("SELECT COUNT(*) FROM lookups") or 0
        left = max(0, len(ids) - done)
        again = False
        if not left:
            again = True
            left = len(ids)
        minutes = max(1, round(left * 2.5 * 1.1 / 60))
        text = (f"Look up {plural(left, 'album')} in MusicBrainz? It allows one request a second, so this takes at least "
                f"{plural(minutes, 'minute')}, longer when it is busy.\n\nYou can keep using CATALOG, stop at any time, and continue "
                "later. Suggestions are saved for you to review; no music file changes.")
        if QMessageBox.question(self, "Find all albums online", text) == QMessageBox.StandardButton.Yes:
            self._lookup(ids, again)

    def _lookup(self, ids: list[int], again: bool) -> None:
        if self.progress.task:
            self.context.message.emit("A lookup is already running")
            return

        def finished(result):
            self.progress.end()
            parts = [f"{plural(result['found'], 'album')} matched"]
            if result["unsure"]:
                parts.append(f"{result['unsure']:,} without a confident match")
            if result["failed"]:
                parts.append(f"{result['failed']:,} could not be checked")
            self.context.message.emit("Lookup finished: " + ", ".join(parts))
            if result["last_error"]:
                QMessageBox.information(self, "Lookup", result["last_error"] + "\n\nChoose Find all albums online to continue.")
            self.refresh()

        def failed(error):
            self.progress.end()
            QMessageBox.warning(self, "Lookup", str(error))

        task = self.context.tasks.start(
            lambda t: self.context.matcher.lookup_many(ids, t.cancelled, lambda *s: t.post(self.progress.step, *s), again),
            finished, failed, critical=False, keep_result=True)
        self.progress.begin(task, "Starting")
