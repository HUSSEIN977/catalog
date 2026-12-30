"""Shared services and the signals pages use to talk to each other."""
from __future__ import annotations

from collections import OrderedDict

from PIL import Image
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPixmap

from database import Database
from services import albums
from services.artwork_manager import ArtworkManager
from services.artwork_search import ArtworkSearch
from services.artist_pictures import picture_path
from services.covers import accent, cover_path
from services.http_client import HttpClient
from services.metadata_match import MetadataMatcher
from ui import theme
from ui.player import Player
from ui.tasks import Tasks


class CoverLoader(QObject):
    """Album covers from the local cache, loaded off the GUI thread."""
    ready = Signal(str)

    def __init__(self, tasks: Tasks, limit: int = 700):
        super().__init__()
        self.tasks, self.limit = tasks, limit
        self.loaded: OrderedDict[str, QPixmap | None] = OrderedDict()
        self.pending: set[str] = set()

    def get(self, digest: str | None) -> QPixmap | None:
        if not digest:
            return None
        if digest in self.loaded:
            self.loaded.move_to_end(digest)
            return self.loaded[digest]
        if digest not in self.pending:
            self.pending.add(digest)
            self.tasks.start(lambda _: QImage(str(picture_path(digest[7:]) if digest.startswith("artist:") else cover_path(digest))),
                             lambda image: self._store(digest, image), pool="local")
        return None

    def _store(self, digest: str, image: QImage) -> None:
        self.pending.discard(digest)
        self.loaded[digest] = None if image.isNull() else QPixmap.fromImage(image)
        while len(self.loaded) > self.limit:
            self.loaded.popitem(last=False)
        self.ready.emit(digest)

    def forget_missing(self) -> None:
        for digest in [d for d, p in self.loaded.items() if p is None]:
            del self.loaded[digest]


class Context(QObject):
    library_changed = Signal()
    artwork_changed = Signal(int)          # album id
    show_library = Signal(str)             # filter name
    show_album = Signal(int)
    show_artwork = Signal(int)
    show_page = Signal(str)
    edit_tracks = Signal(object)           # list of track ids
    show_lyrics = Signal(int)              # track id
    choose_folder = Signal()
    scan_requested = Signal(bool)          # True: read every file again
    find_lyrics = Signal()                 # for many songs at once
    recounted = Signal()                   # filters may have changed, the files have not
    recolored = Signal()                   # the colours in ui.theme have changed
    glowing = Signal(object)               # QImage: the light behind the window
    liked_changed = Signal()
    changed_setting = Signal(str)          # the name of a choice made on the Settings page
    message = Signal(str)
    waiting = Signal(str)                  # a remote server asked us to slow down

    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.tasks = Tasks()
        self.http = HttpClient(db)
        self.http.on_wait = self.waiting.emit
        self.search = ArtworkSearch(self.http)
        self.matcher = MetadataMatcher(db, self.http)
        self.artwork = ArtworkManager(db, self.http)
        self.covers = CoverLoader(self.tasks)
        self.player = Player(db)
        self.player.problem.connect(self.message)
        self.player.changed.connect(self._song)
        self.leaving: set[int] = set()           # songs on their way to the Recycle Bin
        self.removed: list[str] = []             # what was deleted since the start, for Ctrl+Z
        self._wished: dict | None = None         # the album last chosen on a screen
        self._heard: int | None = None           # the song the light followed last
        self._tones: dict[str, str] = {}
        self._color: str | None = None
        self._cover: str | None = None
        self._recolor = QTimer(self, singleShot=True, interval=30)
        self._recolor.timeout.connect(self._follow)
        self.library_changed.connect(self.covers.forget_missing)
        self.library_changed.connect(self.player.resume)
        self.artwork_changed.connect(lambda _: self.player.resume())

    def files_changing(self) -> None:
        """Call before music files are changed or moved: the player closes the one it has open."""
        self.player.let_go()

    def follow_album(self, album: dict | int | None) -> None:
        """Take the app's colours from an album's cover, or go back to rest."""
        if isinstance(album, int):
            album = albums.album(self.db, album)
        self._wished = album
        self._aim()

    def change(self, name: str, value: str) -> None:
        """Save a choice from the Settings page and put it to work at once."""
        self.db.set_setting(name, value)
        if name in ("glow_strength", "look_color", "glow_music"):
            self._aim()
        self.changed_setting.emit(name)

    def _song(self) -> None:
        now = self.player.track["id"] if self.player.track else None
        if now != self._heard:
            self._heard = now
            if self.db.setting("glow_music") == "1":
                self._aim()

    def _aim(self) -> None:
        """Follow the chosen album, or the one that is playing if you asked for that."""
        album, song = self._wished, self.player.track
        if song and song["album_id"] and self.db.setting("glow_music") == "1":
            album = albums.album(self.db, song["album_id"]) or album
        self._color, self._cover = (self.tone(album), album["cover"]) if album else (None, None)
        self._recolor.start()                    # after the click has been answered; only the last wish counts

    def _follow(self) -> None:
        fixed = self.db.setting("look_color")
        if theme.follow(fixed or self._color, exact=bool(fixed)):
            self.recolored.emit()

    def liked(self) -> list[int]:
        return [int(part) for part in self.db.setting("vinyl_liked_songs").split(",") if part.isdecimal()]

    def toggle_like(self, track_id: int) -> None:
        ids = self.liked()
        if track_id in ids:
            ids.remove(track_id)
        else:
            ids.append(track_id)
        self.db.set_setting("vinyl_liked_songs", ",".join(map(str, ids)))
        self.liked_changed.emit()

    def tone(self, album: dict) -> str | None:
        """An album's colour for backgrounds. Mostly white or grey covers use the strongest colour in them."""
        color, digest = album["color"], album["cover"]
        if not color or QColor(color).hslSaturationF() >= .14 and .06 < QColor(color).lightnessF() < .93:
            return color
        if digest not in self._tones:
            try:
                with Image.open(cover_path(digest)) as image:
                    self._tones[digest] = accent(image) or color
            except OSError:
                return color
        return self._tones[digest]
