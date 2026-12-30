from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QStackedWidget, QWidget)

import config
from services import scanner, spotify_import
from ui import theme
from ui.albums_page import AlbumsPage
from ui.artists_page import ArtistsPage
from ui.artwork_page import ArtworkPage
from ui.context import Context
from ui.duplicates_page import DuplicatesPage
from ui.fix_page import FixPage
from ui.lyrics_page import LyricsPage
from ui.liked_page import LikedPage
from ui.metadata_page import SongsPage
from ui.organizer_page import OrganizerPage
from ui.album_actions import undo_delete
from ui.settings_page import SettingsPage
from ui.player import PlayerBar
from ui.shelf_page import ShelfPage
from ui.spotify_page import SpotifyPage
from ui.todo_page import TodoPage
from ui.widgets.backdrop import Backdrop
from ui.widgets.common import button, column, label, row, title
from utils.text import plural

NAVIGATION = (("shelf", "Shelf"), ("todo", "To do"), ("songs", "Songs"), ("lyrics", "Lyrics"), ("organizer", "Organize"),
              ("liked", "Liked Songs"), ("settings", "Settings"))
# Screens reached from another one, and the tab they belong to.
INSIDE = {"albums": "shelf", "artists": "shelf", "artwork": "shelf", "fix": "todo", "duplicates": "todo", "spotify": "songs"}
NAMES = {"liked": "Liked Songs", "shelf": "the shelf", "albums": "the covers", "artists": "all artists", "artwork": "the cover search",
         "todo": "the to-do shelves", "fix": "the album you were fixing", "duplicates": "duplicates", "spotify": "your CSV",
         "songs": "your songs", "lyrics": "lyrics", "organizer": "Organize", "settings": "Settings"}
SEARCHABLE = ("shelf", "albums", "artists", "songs", "lyrics", "spotify", "liked")


class MainWindow(QMainWindow):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.scan_task = context, None
        self.trail: list[tuple] = []                       # the places Back returns to, the last one first to go
        self.setWindowTitle("CATALOG Vinyl")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumSize(980, 640)
        self.resize(1360, 860)

        fix = FixPage(context)
        self.pages = {"shelf": ShelfPage(context), "albums": AlbumsPage(context), "artists": ArtistsPage(context),
                      "artwork": ArtworkPage(context), "todo": TodoPage(context, self.fix), "fix": fix,
                      "duplicates": DuplicatesPage(context), "spotify": SpotifyPage(context), "songs": SongsPage(context),
                      "lyrics": LyricsPage(context), "liked": LikedPage(context), "organizer": OrganizerPage(context), "settings": SettingsPage(context)}
        self.stack = QStackedWidget()
        for page in self.pages.values():
            self.stack.addWidget(page)

        self.find = QLineEdit()
        self.find.setPlaceholderText("Search your library")
        self.find.setClearButtonEnabled(True)
        self.find.addAction(theme.icon("search", theme.MUTED), QLineEdit.ActionPosition.LeadingPosition)
        self.find.setFixedWidth(175)
        self.find.textChanged.connect(self._search)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.find.setFocus)

        self.scan_text, self.scan_bar = label("", "muted"), QProgressBar()
        self.scan_bar.setTextVisible(False)
        self.scan_bar.setFixedWidth(240)
        self.scan_strip = QWidget()
        self.scan_strip.setObjectName("panel")
        self.scan_strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        strip = QHBoxLayout(self.scan_strip)
        strip.setContentsMargins(28, 8, 28, 8)
        self.scan_stop = button("Cancel scan", self._cancel_scan)
        for item in (self.scan_bar, self.scan_text):
            strip.addWidget(item)
        strip.addStretch(1)
        strip.addWidget(self.scan_stop)
        self.scan_strip.hide()

        body, self.top = Backdrop(), QWidget()
        main = column(body, (0, 0, 0, 0), 0)
        name = title(config.APP_NAME, 20)
        name.setContentsMargins(0, 0, 14, 0)
        self.nav, group = {}, QButtonGroup(self)
        for key, text in NAVIGATION:
            item = button(text, lambda k=key: self._tab(k), "nav")
            item.setCheckable(True)
            group.addButton(item)
            self.nav[key] = item
        tabs = [self.nav[key] for key, _ in NAVIGATION[:-1]]
        top = row(name, *tabs, None, self.find, self.nav["settings"], spacing=0)
        top.setContentsMargins(28, 14, 19, 6)
        self.top.setLayout(top)
        main.addWidget(self.top)
        self.back = button("", self._go_back, "flat")
        self.back.setIcon(theme.icon("back", theme.MUTED))
        self.back_row = QWidget()
        back = row(self.back, None)
        back.setContentsMargins(16, 0, 28, 0)
        self.back_row.setLayout(back)
        main.addWidget(self.back_row)
        main.addWidget(self.stack, 1)
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=lambda: undo_delete(context))
        for keys in ("Alt+Left", "Back"):
            QShortcut(QKeySequence(keys), self, activated=self._go_back)
        artists = self.pages["artists"]
        artists.entering.connect(self._leave)
        artists.entering.connect(lambda: QTimer.singleShot(0, self._name_back))
        artists.leaving.connect(self._all_artists)
        self.bar = PlayerBar(context)
        main.addWidget(self.bar)
        main.addWidget(self.scan_strip)
        QShortcut(QKeySequence("Ctrl+P"), self, activated=context.player.toggle)
        for key, action in ((Qt.Key.Key_MediaTogglePlayPause, context.player.toggle), (Qt.Key.Key_MediaNext, context.player.next),
                            (Qt.Key.Key_MediaPrevious, context.player.previous)):
            QShortcut(QKeySequence(key), self, activated=action)
        self.setCentralWidget(body)

        self.toast = label("", "toast")
        self.toast.setParent(self)
        self.toast.hide()
        self.toast_timer = QTimer(self, singleShot=True, interval=3500)
        self.toast_timer.timeout.connect(self.toast.hide)

        self.pale = set()                                  # screens that still wear an earlier colour
        context.recolored.connect(self._recolor)
        context.glowing.connect(body.show_glow)
        context.show_page.connect(self.show_page)
        context.show_library.connect(self._library)
        context.show_album.connect(self._album)
        context.find_lyrics.connect(self._find_lyrics)
        context.show_artwork.connect(lambda album: (self._leave("artwork"), self.pages["artwork"].open(album), self._turn("artwork")))
        context.edit_tracks.connect(lambda ids: (self._leave("songs"), self._clear_search(), self._turn("songs"),
                                                 self.pages["songs"].edit(ids)))
        context.show_lyrics.connect(lambda track: (self._leave("lyrics"), self.pages["lyrics"].open(track), self._turn("lyrics")))
        context.choose_folder.connect(self.choose_folder)
        context.scan_requested.connect(self.scan)
        context.message.connect(self.notify)
        self.backdrop = body
        body.fades = context.db.setting("fade") != "0"
        context.changed_setting.connect(self._setting)
        first = context.db.setting("first_page")
        self._turn(first if first in self.pages else "shelf")

    def start(self) -> None:
        """What you asked for in Settings when CATALOG opens. Called once, after the window is there."""
        db = self.context.db
        last = db.setting("last_album")
        if db.setting("open_last") == "1" and last.isdigit() and db.value(
                "SELECT 1 FROM tracks WHERE album_id=? AND missing=0 LIMIT 1", (int(last),)):
            self.pages["shelf"].open(int(last))
        if db.setting("remember_song") == "1":
            self.context.player.restore()
        if db.setting("scan_at_start") == "1" and db.folders():
            QTimer.singleShot(1200, lambda: self.scan_task or self.scan(False, quiet=True))

    def _setting(self, name: str) -> None:
        """A choice on the Settings page that changes what is on screen."""
        if name == "text_size":
            theme.set_text_size(self.context.db.setting(name))
            theme.refit(QApplication.instance())
            self._recolor()
            self.pages["shelf"].fit()
        elif name == "shelf_size":
            self.pages["shelf"].fit()
        elif name == "fade":
            self.backdrop.fades = self.context.db.setting(name) != "0"
        elif name == "track_numbers":
            self.pages["songs"]._numbers()
            self.pages["shelf"].fit()
            self.context.library_changed.emit()
        elif name == "online_artists":
            self.pages["artists"].refresh()

    def closeEvent(self, event):
        if self.pages["lyrics"].may_leave():
            db, album = self.context.db, self.pages["shelf"].album
            if db.setting("open_last") == "1":
                db.set_setting("last_album", album["id"] if album else "")
            if db.setting("remember_song") == "1":
                self.context.player.save()
            self.context.player.stop()
            super().closeEvent(event)
        else:
            event.ignore()

    # Getting around -----------------------------------------------------
    def _here(self) -> tuple:
        """The screen, what is open on it, and the search."""
        key = next(k for k, page in self.pages.items() if page is self.stack.currentWidget())
        page = self.pages[key]
        inside = {"shelf": lambda: page.album and page.album["id"], "artists": lambda: page.opened and page.opened["key"],
                  "artwork": lambda: page.album and page.album["id"], "lyrics": lambda: page.track and page.track["id"]}
        return key, inside[key]() if key in inside else None, self.find.text() if key in SEARCHABLE else ""

    def _leave(self, to: str = "") -> None:
        """Remember this place, so Back returns to it."""
        here = self._here()
        if here[0] != to:
            self.trail = [*self.trail[-29:], here]

    def _before(self) -> tuple | None:
        """Where Back goes. Places that look just like this one are passed over."""
        here = self._here()
        while self.trail and self.trail[-1][:2] == here[:2]:
            self.trail.pop()
        return self.trail[-1] if self.trail else (INSIDE[here[0]], None, "") if here[0] in INSIDE else None

    def _name_back(self) -> None:
        place = self._before()
        self.back_row.setVisible(place is not None)
        if place:
            artist = next((a["name"] for a in self.pages["artists"].artists if a["key"] == place[1]), "") if place[0] == "artists" else ""
            self.back.setText(f"Back to {artist or NAMES[place[0]]}".replace("&", "&&"))

    def _go_back(self) -> None:
        place = self._before()
        if place is None:
            return
        if self.trail:
            self.trail.pop()
        key, inside, words = place
        page = self.pages[key]
        self._turn(key)
        self.find.setText(words)
        if key == "artists":
            page.show_artist(inside)
        elif key == "shelf" and inside != (page.album and page.album["id"]):
            if any(a["id"] == inside for a in page.everything):
                page.open(inside)
            elif page.album:
                page.close_album()
        elif key == "artwork" and inside and inside != page.album["id"]:
            page.open(inside)
        elif key == "lyrics" and inside:
            page.open(inside)
        self._name_back()

    def _all_artists(self) -> None:
        if self.trail and self.trail[-1][:2] == ("artists", None):
            self._go_back()
        else:
            self.pages["artists"].show_artist(None)
            self._name_back()

    def _tab(self, key: str) -> None:
        """A tab at the top starts afresh."""
        self.trail.clear()
        self._turn(key)

    def show_page(self, key: str) -> None:
        if self.trail and self.trail[-1][0] == key and key not in ("shelf", "artists"):
            self._go_back()                                # a finished job returns to where it began
            return
        self._leave(key)
        if key == "artists":
            self.pages[key].show_artist(None)
        self._turn(key)

    def _turn(self, key: str) -> None:
        self.nav[INSIDE.get(key, key)].setChecked(True)
        if key in self.pale:
            self.pale.discard(key)
            theme.paint(self.pages[key])
        self.stack.setCurrentWidget(self.pages[key])
        self._name_back()

    def _recolor(self) -> None:
        """Repaint what can be seen now. The other screens follow when they are opened."""
        self.pale = set(self.pages)
        for key, page in self.pages.items():
            if page is self.stack.currentWidget():
                self.pale.discard(key)
                theme.paint(page)
        for part in (self.top, self.back_row, self.scan_strip, self.bar):
            theme.paint(part)
        self.bar.icons()
        self.centralWidget().update()

    def fix(self, job: str, queue: list[int], place: int) -> None:
        self.show_page("fix")
        self.pages["fix"].start(job, queue, place)

    def _album(self, album: int) -> None:
        if self.stack.currentWidget() is self.pages["albums"]:
            self.pages["albums"].open_album(album)
            return
        self._leave("shelf")
        self._clear_search()
        self._turn("shelf")
        self.pages["shelf"].open(album)

    def _library(self, name: str) -> None:
        self._leave("songs")
        self._clear_search()
        self.pages["songs"].show_filter(name)
        self._turn("songs")

    def _find_lyrics(self) -> None:
        self.show_page("lyrics")
        self.pages["lyrics"].find_missing()

    def _clear_search(self) -> None:
        if self.find.text():
            self.find.clear()

    def _search(self, text: str) -> None:
        if text and self._here()[0] not in SEARCHABLE:
            self.show_page("shelf")
        for key in SEARCHABLE:
            self.pages[key].search(text)
        self._name_back()

    def notify(self, text: str) -> None:
        self.toast.setText(text)
        self.toast.adjustSize()
        self.toast.move((self.width() - self.toast.width()) // 2, self.height() - self.toast.height() - 64 - (self.bar.height() if self.bar.isVisible() else 0))
        self.toast.show()
        self.toast.raise_()
        self.toast_timer.start()

    # Scanning -----------------------------------------------------------
    def choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a music folder", str(Path.home() / "Music"))
        if not path:
            return
        problem = self.context.db.add_folder(path)
        if problem:
            QMessageBox.information(self, "Folder not added", problem)
            return
        self.context.library_changed.emit()
        self.scan(False)

    def scan(self, full: bool = False, quiet: bool = False) -> None:
        if self.scan_task:
            self.notify("A scan is already running")
            return
        if not self.context.db.folders():
            self.choose_folder()
            return
        self.scan_bar.setRange(0, 0)
        self.scan_text.setText("Looking for music files")
        self.scan_stop.setEnabled(True)
        self.scan_strip.show()

        def work(task):
            step = lambda *s: task.post(self._scan_progress, *s)
            summary = scanner.scan(self.context.db, task.cancelled, step, full)
            if not summary.cancelled and self.context.db.value("SELECT 1 FROM spotify LIMIT 1"):
                spotify_import.compare(self.context.db, task.cancelled, step)     # new songs get their genre and mood
            return summary

        self.scan_task = self.context.tasks.start(work, lambda s: self._scan_done(s, quiet), self._scan_failed, critical=True)

    def _scan_progress(self, done: int, total: int, name: str) -> None:
        self.scan_bar.setRange(0, total)
        self.scan_bar.setValue(done)
        self.scan_text.setText(f"{done:,} of {total:,}   {name}" if total else name)

    def _cancel_scan(self) -> None:
        if self.scan_task:
            self.scan_task.cancel()
            self.scan_stop.setEnabled(False)
            self.scan_text.setText("Stopping. What was read so far is kept.")

    def _scan_done(self, summary: scanner.ScanSummary, quiet: bool = False) -> None:
        self.scan_task = None
        self.scan_strip.hide()
        if quiet and not (summary.added or summary.updated or summary.gone):
            return                                        # looked by itself and found nothing new
        self.context.library_changed.emit()
        parts = [f"{summary.added:,} added", f"{summary.updated:,} updated", f"{summary.unchanged:,} unchanged"]
        if summary.gone:
            parts.append(f"{summary.gone:,} no longer found")
        self.notify(("Scan cancelled: " if summary.cancelled else "Scan finished: ") + ", ".join(parts))
        if summary.errors and not quiet:
            self._show_errors(summary.errors)

    def _scan_failed(self, error: Exception) -> None:
        self.scan_task = None
        self.scan_strip.hide()
        QMessageBox.warning(self, "The scan stopped", f"{error}\n\nDetails are in {config.LOGS / 'catalog.log'}.")

    def _show_errors(self, errors: list[tuple[str, str]]) -> None:
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Scan problems")
        dialog.resize(760, 420)
        layout = column(dialog)
        layout.addWidget(title(plural(len(errors), "item") + " could not be read", 21))
        layout.addWidget(label("The rest of the scan is complete. These files were not changed.", "muted"))
        text = QPlainTextEdit("\n\n".join(f"{path}\n{reason}" for path, reason in errors))
        text.setReadOnly(True)
        layout.addWidget(text, 1)
        layout.addLayout(row(None, button("Close", dialog.accept)))
        dialog.open()
