"""The to-do list as shelves: albums leave a shelf when they are fixed and end up on the last one."""
from __future__ import annotations

import threading

from PySide6.QtWidgets import QScrollArea, QWidget

from services import albums, duplicates, todo
from ui.context import Context
from ui.widgets.common import button, column, label, row, title
from ui.widgets.spines import Spines
from utils.text import format_size, plural

ACTIONS = {"numbers": "Fix", "genres": "Review", "artwork": "Find covers", "lyrics": "Find lyrics for many",
           "duplicates": "Compare", "ready": "Copy into folders"}
CHECKS = ("title", "artist", "album", "album_artist", "track_no", "year", "genre", "lowres", "errors", "gone")


class Shelf(QWidget):
    """One job: its name, how many albums are left, the button that starts it, and the albums."""

    def __init__(self, text: str, action: str, start, chosen):
        super().__init__()
        self.text = text
        layout = column(self, (0, 0, 0, 0), 0)
        self.heading, self.more = title("", 16), label("", "muted")
        self.go = button(action, start, "primary")
        layout.addLayout(row(self.heading, self.more, None, self.go, spacing=14))
        self.spines = Spines(single=True, height=50)
        self.spines.chosen.connect(chosen)
        layout.addWidget(self.spines)

    def show_albums(self, found: list[dict], note: str = "") -> None:
        self.spines.set_albums(found)
        self.spines.setVisible(bool(found))
        self.heading.setText(f"{self.text} ({len(found):,})")
        hidden = len(found) - self.spines.fits
        self.more.setText(note or (f"showing the first {self.spines.fits:,}" if hidden > 0 else ""))
        self.go.setEnabled(bool(found))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.spines.albums:
            self.show_albums(self.spines.albums)


class TodoPage(QWidget):
    def __init__(self, context: Context, fix):
        """fix(job, album ids, place) opens the one-album-at-a-time screen."""
        super().__init__()
        self.context, self.db, self.fix = context, context.db, fix
        self.board: dict[str, list[dict]] = {}
        self.stale, self.stop = True, threading.Event()
        area, page = QScrollArea(self), QWidget()
        page.setObjectName("page")
        area.setWidget(page)
        area.setWidgetResizable(True)
        column(self, (0, 0, 0, 0)).addWidget(area)
        layout = column(page, (28, 14, 28, 24), 12)
        layout.addWidget(title("Get your music ready for the player", 27))
        self.facts = label("", "muted")
        layout.addWidget(self.facts)
        layout.addSpacing(4)
        self.shelves = {}
        for job, text in (*todo.JOBS.items(), ("ready", "Ready for the player")):
            shelf = Shelf(text, ACTIONS[job], lambda j=job: self._start(j), lambda album, j=job: self._pick(j, album))
            self.shelves[job] = shelf
            layout.addWidget(shelf)
        self.back = button("Bring back albums left as they are", self._bring_back, "flat")
        self.missing_text = label("")
        self.missing_button = button("See the list", lambda: context.show_page.emit("spotify"))
        layout.addSpacing(6)
        layout.addLayout(row(self.missing_text, self.missing_button, None, self.back, spacing=14))
        self.other = title("Also worth a look", 16)
        layout.addWidget(self.other)
        self.checks = {}
        for start in range(0, len(CHECKS), 5):
            line = row()
            for name in CHECKS[start:start + 5]:
                self.checks[name] = button("", lambda n=name: context.show_library.emit(n))
                line.addWidget(self.checks[name])
            line.addStretch(1)
            layout.addLayout(line)
        layout.addStretch(1)
        context.library_changed.connect(self._changed)
        context.artwork_changed.connect(lambda _: self._changed())

    def showEvent(self, event):
        super().showEvent(event)
        self.context.follow_album(None)
        if self.stale:
            self.refresh()

    def _changed(self) -> None:
        self.stale = True
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        self.stop.set()                                        # an older count no longer matters
        self.stale, stop = False, threading.Event()
        self.stop = stop
        self.facts.setText(self.facts.text() or "Looking through your library")

        def quick(_):
            spotify = self.db.one("SELECT COUNT(*) total, SUM(state='missing' AND duplicate_of IS NULL) missing FROM spotify")
            return todo.board(self.db), albums.dashboard(self.db), spotify, todo.left_alone(self.db)

        def full(_):
            return todo.board(self.db, duplicates.find(self.db, stop))

        def show_full(board):
            if not stop.is_set():
                self._show(board, True)

        def show_quick(result):
            if not stop.is_set():
                board, facts, spotify, left = result
                self._facts(facts, spotify, left)
                self._show(board, False)
                self.context.tasks.start(full, show_full, lambda e: self.context.message.emit(str(e)))

        self.context.tasks.start(quick, show_quick, lambda e: self.context.message.emit(str(e)))

    def _facts(self, facts: dict, spotify: dict, left: int) -> None:
        formats = ", ".join(f"{f['count']:,} {f['format']}" for f in facts["formats"])
        self.facts.setText(f"{plural(facts['tracks'], 'song')} on {plural(facts['albums'], 'album')}, "
                           f"{format_size(facts['size'])}, {facts['duration'] / 3600:,.0f} hours ({formats}). "
                           f"{facts['completeness']:.0%} of the tags are filled in. Nothing changes until you approve it.")
        self.back.setVisible(left > 0)
        self.back.setText(f"Bring back {left:,} left as they are")
        self.missing_text.setText(f"{plural(spotify['missing'] or 0, 'song')} on your song list "
                                  f"{'is' if spotify['missing'] == 1 else 'are'} not in your library." if spotify["total"] else
                                  "Load a CSV song list to get genres and moods, and to see what is missing.")
        self.missing_button.setText("See the list" if spotify["total"] else "Choose a list")
        counts = facts["counts"]
        for name, item in self.checks.items():
            item.setVisible(counts[name] > 0 and (name != "track_no" or self.db.setting("track_numbers") == "1"))
            item.setText(f"{albums.FILTERS[name][0]} ({counts[name]:,})")
        self.other.setVisible(any(not item.isHidden() for item in self.checks.values()))

    def _show(self, board: dict[str, list[dict]], complete: bool) -> None:
        if not complete:                                      # keep what the last full check found until the new one is in
            board = {**board, "duplicates": self.board.get("duplicates", []), "ready": self.board.get("ready", [])}
        self.board = board
        for job, shelf in self.shelves.items():
            waiting = not complete and job in ("duplicates", "ready")
            shelf.show_albums(board[job], "checking" if waiting else "")
            shelf.setVisible(bool(board[job]) or job == "ready" or waiting)
        if complete and not board["ready"]:
            self.shelves["ready"].more.setText("Albums land here once nothing above is left for them.")

    def _start(self, job: str) -> None:
        if job == "lyrics":
            self.context.find_lyrics.emit()
        elif job == "ready":
            self.context.show_page.emit("organizer")
        elif self.board[job]:
            self._pick(job, self.board[job][0]["id"])

    def _pick(self, job: str, album_id: int) -> None:
        if job == "duplicates":
            self.context.show_page.emit("duplicates")
            self.window().pages["duplicates"].show_album(album_id)
        elif job == "artwork":
            self.context.show_artwork.emit(album_id)
        elif job == "ready":
            self.context.show_album.emit(album_id)
        else:
            ids = [a["id"] for a in self.board[job]]
            self.fix(job, ids, ids.index(album_id))

    def _bring_back(self) -> None:
        todo.bring_back(self.db)
        self.refresh()
