"""The Rockbox screens, drawn at the Y1's own size of 480 by 360 dots."""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

from y1 import rockbox
from y1.player import Player
from y1.rockbox import File, Folder, suffix
from y1.sources import cover_inside

WIDTH, HEIGHT, TITLE, ROW = 480, 360, 54, 51
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


def font(size: int = 22) -> QFont:
    face = QFont("Consolas")
    face.setPixelSize(size)
    face.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
    return face


class Screen:
    def __init__(self, system: "System"):
        self.system = system

    def turn(self, steps: int) -> None: ...
    def select(self) -> None: ...

    def back(self) -> None:
        self.system.pop()

    def about(self) -> File | Folder | None:
        """What is highlighted, for the text beside the player."""
        return None

    def paint(self, p: QPainter, ink: QColor, paper: QColor) -> None: ...


class ListScreen(Screen):
    def __init__(self, system, title: str, rows: list[tuple[str, Callable | None, object]], start: int = 0):
        super().__init__(system)
        self.title, self.rows = title, rows
        self.at, self.top, self.since = 0, 0, time.monotonic()
        self.move_to(start)

    def move_to(self, place: int) -> None:
        self.at = max(0, min(place, len(self.rows) - 1))
        fits = (HEIGHT - TITLE) // ROW
        self.top = max(0, min(self.top, self.at), self.at - fits + 1)
        self.since = time.monotonic()

    def turn(self, steps: int) -> None:
        if not self.rows:
            return
        goal = self.at + steps
        if abs(steps) == 1:
            goal %= len(self.rows)                   # past the end it goes round
        self.move_to(goal)

    def select(self) -> None:
        if self.rows:
            action = self.rows[self.at][1]
            action() if action else self.system.splash("Not part of this simulator")

    def about(self):
        thing = self.rows[self.at][2] if self.rows else None
        return thing if isinstance(thing, (File, Folder)) else None

    def paint(self, p, ink, paper) -> None:
        p.setFont(font())
        p.drawText(QRect(6, 0, WIDTH - 12, TITLE - 2), LEFT, QFontMetrics(p.font()).elidedText(self.title, Qt.TextElideMode.ElideLeft, WIDTH - 12))
        p.fillRect(0, TITLE - 2, WIDTH, 2, ink)
        fits = (HEIGHT - TITLE) // ROW
        bar = len(self.rows) > fits
        wide = WIDTH - (12 if bar else 0)
        if not self.rows:
            p.drawText(QRect(6, TITLE, WIDTH, ROW), LEFT, "Empty")
        for line, (text, *_) in enumerate(self.rows[self.top:self.top + fits]):
            box = QRect(0, TITLE + line * ROW, wide, ROW)
            chosen = self.top + line == self.at
            if chosen:
                p.fillRect(box, ink)
            else:
                p.fillRect(box.left(), box.bottom(), wide, 1, QColor("#808080"))
            p.setPen(paper if chosen else ink)
            self._line(p, box.adjusted(6, 0, -4, 0), text, chosen)
        p.setPen(ink)
        if bar:
            space = HEIGHT - TITLE - 4
            size = max(18, space * fits // len(self.rows))
            p.drawRect(WIDTH - 9, TITLE + 1, 7, space)
            p.fillRect(WIDTH - 9, TITLE + 1 + (space - size) * self.top // max(1, len(self.rows) - fits), 8, size, ink)

    def _line(self, p, box: QRect, text: str, chosen: bool) -> None:
        """A long name is cut, and slides past while it is selected."""
        room = p.fontMetrics().horizontalAdvance(text) - box.width()
        shift = 0
        if chosen and room > 0:
            step = int(max(0.0, time.monotonic() - self.since - 1) * 60) % (room + 120)
            shift = min(step, room)
        p.save()
        p.setClipRect(box)
        p.drawText(box.adjusted(-shift, 0, max(0, room) + 4, 0), LEFT | Qt.TextFlag.TextSingleLine, text)
        p.restore()


class Playing(Screen):
    """The "While Playing Screen", laid out like the one that comes with Rockbox for the Y1."""

    def turn(self, steps: int) -> None:
        self.system.louder(steps * 3)

    def select(self) -> None:
        self.system.push(Lyrics(self.system))

    def about(self):
        return self.system.player.song

    def paint(self, p, ink, paper) -> None:
        player, song = self.system.player, self.system.player.song
        if song is None:
            return
        tags = song.tags or {}
        for y in range(8, 42, 5):
            for x, w in ((4, 18), (54, 106), (304, 106), (460, 18)):
                p.fillRect(x, y, w, 2, ink)
        p.setPen(ink)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(24, 8, 26, 32)
        p.setBrush(ink)
        if player.playing:
            p.drawPolygon([QPoint(32, 15), QPoint(43, 24), QPoint(32, 33)])
        else:
            p.fillRect(31, 16, 5, 17, ink)
            p.fillRect(40, 16, 5, 17, ink)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(414, 8, 42, 32)
        p.drawRect(419, 16, 29, 15)
        for x in range(4):
            p.fillRect(422 + x * 7, 19, 4, 10, ink)
        p.setFont(font(20))
        p.drawText(QRect(160, 6, 144, 28), CENTER, time.strftime("%H:%M"))
        p.drawText(QRect(10, 42, 460, 26), LEFT, f"{player.place + 1} of {len(player.queue)}")
        cover = self.system.cover(song)
        if cover is not None:
            p.drawImage(QRect(11, 80, 140, 140), cover)
        else:
            p.drawRect(11, 80, 139, 139)
            p.setFont(font(16))
            p.drawText(QRect(11, 80, 140, 140), CENTER, "No cover")
        p.setFont(font())
        box = QRect(166, 76, 306, 36)
        for text in (tags.get("title") or song.name, tags.get("artist") or "", tags.get("album") or ""):
            self._slide(p, box, text)
            box.translate(0, 38)
        p.setFont(font(20))
        kind = suffix(song.name).lstrip(".")
        rate = f"{tags['bitrate'] // 1000}k" if tags.get("bitrate") else ""
        x = 172
        for word in filter(None, (kind, rate)):
            w = p.fontMetrics().horizontalAdvance(word) + 18
            p.setBrush(ink)
            p.drawRoundedRect(x, 194, w, 30, 5, 5)
            p.setPen(paper)
            p.drawText(QRect(x, 194, w, 30), CENTER, word)
            p.setPen(ink)
            x += w + 10
        p.drawText(QRect(172, 232, 200, 28), LEFT, f"({(tags.get('size') or 0) // 1024}Kb)")
        p.drawText(QRect(350, 206, 120, 30), RIGHT, f"Vol {player.volume}")
        p.setBrush(Qt.BrushStyle.NoBrush)
        for edge in range(4):
            p.drawRect(20 + edge, 272 + edge, 437 - 2 * edge, 28 - 2 * edge)
        length, now = player.length, player.position
        p.fillRect(26, 278, int(426 * min(1, now / length)) if length else 0, 17, ink)
        p.setFont(font())
        p.drawText(QRect(8, 318, 200, 32), LEFT, _clock(now))
        p.drawText(QRect(272, 318, 200, 32), RIGHT, "-" + _clock(max(0, length - now)))

    def _slide(self, p, box: QRect, text: str) -> None:
        room = p.fontMetrics().horizontalAdvance(text) - box.width()
        shift = 0
        if room > 0:
            shift = min(max(0, int((time.monotonic() % ((room + 160) / 50)) * 50) - 60), room)
        p.save()
        p.setClipRect(box)
        p.drawText(box.adjusted(-shift, 0, max(0, room) + 4, 0), LEFT | Qt.TextFlag.TextSingleLine, text)
        p.restore()


class Lyrics(Screen):
    """What the lrcplayer plugin does with a lyrics file."""

    def __init__(self, system, file: File | None = None):
        super().__init__(system)
        self.follow, self.song = file is None, None  # without a file: the lyrics of whatever is playing
        self._open(file)

    def _open(self, file: File | None) -> None:
        self.file, self.shift, self.lines = file, 0, []
        if file:
            try:
                self.lines = rockbox.read_lyrics(Path(file.source).read_text("utf-8", "replace"))
            except OSError:
                pass

    def select(self) -> None:
        self.back()

    def turn(self, steps: int) -> None:
        self.shift += steps

    def about(self):
        return self.file

    def _belongs(self) -> bool:
        song = self.system.player.song
        return bool(song and rockbox.lyrics_file(self.system.card, song) is self.file)

    def paint(self, p, ink, paper) -> None:
        p.setFont(font())
        song = self.system.player.song
        if self.follow and song is not self.song:
            self.song = song
            self._open(rockbox.lyrics_file(self.system.card, song) if song else None)
        if not self.lines:
            p.drawText(QRect(0, 0, WIDTH, HEIGHT), CENTER, "No lyrics for this song")
            return
        timed, now = self.lines[0][0] is not None and self._belongs(), -1
        if timed:
            place = self.system.player.position
            now = sum(at <= place for at, _ in self.lines) - 1
            middle = max(0, now)
        else:
            self.shift = max(0, min(self.shift, len(self.lines) - 1))
            middle = self.shift
        rows = []
        for index in range(max(0, middle - 4), min(len(self.lines), middle + 12)):
            size = p.fontMetrics().boundingRect(QRect(0, 0, WIDTH - 20, 1000), CENTER | Qt.TextFlag.TextWordWrap, self.lines[index][1] or " ")
            rows.append((index, max(34, size.height() + 10)))
        y = 150 - sum(h for i, h in rows if i < middle)
        for index, tall in rows:
            box = QRect(10, y, WIDTH - 20, tall)
            if index == now:
                p.fillRect(0, y, WIDTH, tall, ink)
            p.setPen(paper if index == now else ink)
            p.drawText(box, CENTER | Qt.TextFlag.TextWordWrap, self.lines[index][1])
            y += tall
        p.setPen(ink)


class Picture(Screen):
    def __init__(self, system, file: File):
        super().__init__(system)
        data = cover_inside(file.source) if file.inside else _read(file.source)
        self.file, self.image = file, QImage.fromData(data or b"")

    def about(self):
        return self.file

    def paint(self, p, ink, paper) -> None:
        if self.image.isNull():
            p.setFont(font())
            p.drawText(QRect(0, 0, WIDTH, HEIGHT), CENTER, "Cannot show this picture")
            return
        small = self.image.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.fillRect(0, 0, WIDTH, HEIGHT, QColor("black"))
        p.drawImage((WIDTH - small.width()) // 2, (HEIGHT - small.height()) // 2, small)


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def _read(path: str) -> bytes | None:
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


class System(QObject):
    """Rockbox itself: the screens on top of each other, and what the buttons do."""
    changed = Signal()

    def __init__(self, options: dict):
        super().__init__()
        self.options, self.card = options, rockbox.Card()
        self.player = Player(options["volume"], options["shuffle"], options["repeat"])
        self.player.changed.connect(self._playing_changed)
        self.player.problem.connect(self.splash)
        self.message, self.asleep, self.busy = "", False, "Starting"
        self.last_folder, self._cover = "", (None, None, "")
        self.quiet = QTimer(self, singleShot=True, interval=1400)
        self.quiet.timeout.connect(self._hush)
        self.stack: list[Screen] = []
        self.home()

    # Screens ---------------------------------------------------------------------------
    @property
    def screen(self) -> Screen:
        return self.stack[-1]

    def home(self) -> None:
        at = self.stack[0].at if self.stack else 0
        entries = [("Files", self._files), ("Database", self._database),
                   ("Now Playing" if self.player.song else "Resume Playback", self._resume), ("Settings", self._settings),
                   ("Playlists", self._playlists), ("FM Radio", None), ("Plugins", self._plugins), ("System", None), ("Shortcuts", None)]
        self.stack = [ListScreen(self, "Rockbox", [(name, action, None) for name, action in entries], at)]
        self.changed.emit()

    def push(self, screen: Screen) -> None:
        self.stack.append(screen)
        self.changed.emit()

    def pop(self) -> None:
        if len(self.stack) > 1:
            self.stack.pop()
        if len(self.stack) == 1:
            self.home()
        self.changed.emit()

    def splash(self, text: str) -> None:
        self.message = text
        self.quiet.start()
        self.changed.emit()

    def _hush(self) -> None:
        self.message = ""
        self.changed.emit()

    def load(self, card: rockbox.Card) -> None:
        self.player.stop()
        self.card, self.busy, self.last_folder, self.stack = card, "", "", []
        self._cover = (None, None, "")
        self.home()

    # Buttons -------------------------------------------------------------------------------
    def press(self, name: str) -> None:
        if self.asleep:                              # the first press only wakes the screen
            self.asleep = False
        elif self.busy:
            return
        elif name in ("up", "down"):
            self.screen.turn(-1 if name == "up" else 1)
        elif name == "center":
            self.screen.select()
        elif name == "sleep":
            self.asleep = True
        elif name == "back":
            self.screen.back()
        elif name == "play":
            self.player.toggle() if self.player.song else self._resume()
        elif name == "stop":
            self.player.stop()
        elif self.player.song and name in ("next", "previous", "forward", "rewind"):
            {"next": self.player.next, "previous": self.player.previous,
             "forward": lambda: self.player.skip(4), "rewind": lambda: self.player.skip(-4)}[name]()
        self.changed.emit()

    def louder(self, by: int) -> None:
        self.player.set_volume(self.player.volume + by)
        self.options["volume"] = self.player.volume
        self.changed.emit()

    # Files -----------------------------------------------------------------------------------
    def _files(self) -> None:
        folder, trail = self.card.root, [self.card.root]
        for part in filter(None, self.last_folder.split("/")):
            folder = folder.folders.get(part)
            if folder is None:
                break
            trail.append(folder)
        for index, folder in enumerate(trail):
            self._open(folder, trail[index + 1] if index + 1 < len(trail) else None)

    def _open(self, folder: Folder, on: Folder | None = None) -> None:
        rows = []
        for entry in self.card.listing(folder, self.options["show"] == "Music"):
            if isinstance(entry, Folder):
                rows.append((entry.name + "/", lambda e=entry: self._open(e), entry))
            else:                                    # endings are hidden, as Rockbox comes
                rows.append((entry.name[:entry.name.rfind(".")], lambda e=entry: self._start(e, folder), entry))
        self.last_folder = folder.path
        start = next((i for i, r in enumerate(rows) if r[2] is on), 0)
        screen = ListScreen(self, folder.name or "Files", rows, start)
        screen.back = lambda: self._leave(folder)
        self.push(screen)

    def _leave(self, folder: Folder) -> None:
        self.last_folder = folder.path.rpartition("/")[0]
        self.pop()

    def _start(self, file: File, folder: Folder) -> None:
        kind = suffix(file.name)
        if kind in rockbox.MUSIC:
            self.play(self.card.in_folder(folder), file)
        elif kind in rockbox.LYRICS:
            self.push(Lyrics(self, file))
        elif kind in rockbox.PICTURES or kind == ".png":
            self.push(Picture(self, file))
        else:
            self._play_list(file)

    def play(self, songs: list[File], first: File | None = None) -> None:
        if not songs:
            self.splash("Nothing to play")
            return
        self.player.play(songs, first)
        if self.player.song:
            self.push(Playing(self))

    def _resume(self) -> None:
        self.push(Playing(self)) if self.player.song else self.splash("Nothing to resume")

    def _playing_changed(self) -> None:
        if not self.player.song and any(isinstance(s, Playing) for s in self.stack):
            self.stack = [s for s in self.stack if not isinstance(s, Playing)]
        self.changed.emit()

    # Playlists and plugins ------------------------------------------------------------------------
    def _playlists(self) -> None:
        folder = self.card.folder("/Playlists")
        found = [f for f in self.card.listing(folder, True) if suffix(f.name) in (".m3u", ".m3u8")] if folder else []
        self.push(ListScreen(self, "Playlists", [("View Current Playlist", self._current, None)] + [
            (f.name.rsplit(".", 1)[0], lambda f=f: self._play_list(f), f) for f in found]))

    def _current(self) -> None:
        songs = self.player.queue
        rows = [(f"{i}. {s.name.rsplit('.', 1)[0]}", lambda i=i: (self.player._go(i - 1), self.push(Playing(self))), s)
                for i, s in enumerate(songs, 1)]
        self.push(ListScreen(self, "Current Playlist", rows, self.player.place)) if rows else self.splash("The playlist is empty")

    def _play_list(self, file: File) -> None:
        here, songs = file.path.rsplit("/", 1)[0], []
        for line in (_read(file.source) or b"").decode("utf-8-sig", "replace").splitlines():
            line = line.strip().replace("\\", "/")
            if line and not line.startswith("#"):
                parts: list[str] = []
                for part in (line if line.startswith("/") else f"{here}/{line}").split("/"):
                    parts = parts[:-1] if part == ".." else parts + [part] if part not in ("", ".") else parts
                song = self.card.file("/" + "/".join(parts))
                if song and song.tags is not None:
                    songs.append(song)
        self.play(songs, songs[0] if songs and not self.player.shuffle else None)

    def _plugins(self) -> None:
        self.push(ListScreen(self, "Plugins", [("Games", None, None), ("Applications", lambda: self.push(ListScreen(
            self, "Applications", [("lrcplayer", self._lyrics, None)])), None), ("Demos", None, None)]))

    def _lyrics(self) -> None:
        song = self.player.song
        self.push(Lyrics(self)) if song else self.splash("Play a song first")

    # Database ---------------------------------------------------------------------------------------
    def _database(self) -> None:
        self._menu("Database", rockbox.DATABASE)

    def _menu(self, title: str, entries: list) -> None:
        def action(name, to):
            if to is None:
                return None
            if to == "shuffle":
                return self._shuffle
            if to in ("names", "titles", "lengths"):
                return lambda: self._tracks(name, to)
            if isinstance(to[0], tuple):
                return lambda: self._menu(name, to)
            return lambda: self._level(name, self.card.songs, to)
        self.push(ListScreen(self, title, [(name, action(name, to), None) for name, to in entries]))

    def _level(self, title: str, songs: list[File], levels: list) -> None:
        if not levels:
            self._songs(title, rockbox.by_label(songs), rockbox.song_label)
            return
        found = rockbox.groups(songs, levels[0])
        if title == "Year":
            found.pop(rockbox.UNTAGGED, None)        # Rockbox only lists years above 0
        rows = [("<All tracks>", lambda: self._songs("<All tracks>", rockbox.by_label(songs), rockbox.song_label), None)] if songs else []
        if found:
            pick = lambda: self._level(name := random.choice(list(found)), found[name], levels[1:])
            rows.append(("<Random>", pick, None))
        rows += [(name, lambda name=name: self._level(name, found[name], levels[1:]), None) for name in found]
        self.push(ListScreen(self, title, rows))

    def _songs(self, title: str, songs: list[File], label: Callable[[File], str]) -> None:
        self.push(ListScreen(self, title, [(label(s), lambda s=s: self.play(songs, s), s) for s in songs]))

    def _tracks(self, title: str, how: str) -> None:
        name = lambda s: str((s.tags or {}).get("title") or rockbox.UNTAGGED)
        label = {"names": lambda s: s.name, "titles": name,
                 "lengths": lambda s: f"{name(s)} - {rockbox.clock((s.tags or {}).get('duration'))}"}[how]
        self._songs(title, rockbox.by_label(self.card.songs, label), label)

    def _shuffle(self) -> None:
        songs = list(self.card.songs)
        random.shuffle(songs)
        self.play(songs, songs[0] if songs else None)

    # Settings ------------------------------------------------------------------------------------------
    def _settings(self) -> None:
        def sub(title, *names):
            return lambda: self.push(ListScreen(self, title, [(n, lambda n=n, k=k, c=c: self._choice(n, k, c), None) for n, k, c in names]))
        self.push(ListScreen(self, "Settings", [
            ("Sound Settings", None, None),
            ("Playback Settings", sub("Playback Settings", ("Shuffle", "shuffle", ("No", "Yes")), ("Repeat", "repeat", ("Off", "All", "One"))), None),
            ("General Settings", sub("File View", ("Show Files", "show", ("Supported", "Music"))), None),
            ("Theme Settings", sub("Theme Settings", ("Browse Theme Files", "theme", ("Light", "Dark"))), None)]))

    def _choice(self, title: str, key: str, choices: tuple) -> None:
        def take(value):
            self.options[key] = value == "Yes" if key == "shuffle" else value
            if key == "shuffle":
                self.player.set_shuffle(self.options[key])
            elif key == "repeat":
                self.player.repeat = value
            self.pop()
        now = {True: "Yes", False: "No"}.get(self.options[key], self.options[key])
        self.push(ListScreen(self, title, [(c, lambda c=c: take(c), None) for c in choices], choices.index(now)))

    # Covers -----------------------------------------------------------------------------------------------
    def cover(self, song: File) -> QImage | None:
        """The picture Rockbox would show. It looks inside the song first, and only a JPEG counts there."""
        if self._cover[0] is not song:
            data, image, where = cover_inside(song.source), QImage(), ""
            if data and data[:2] == b"\xff\xd8":
                image, where = QImage.fromData(data), "inside the song"
            if image.isNull() and (found := rockbox.cover_file(self.card, song)):
                raw = cover_inside(found.source) if found.inside else _read(found.source)
                image, where = QImage.fromData(raw or b""), found.path
            if image.isNull():
                where = "none, the one inside is not a JPEG" if data else "none"
            else:
                image = image.scaled(140, 140, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._cover = (song, None if image.isNull() else image, where)
        return self._cover[1]

    def cover_from(self, song: File) -> str:
        self.cover(song)
        return self._cover[2]

    # Drawing -------------------------------------------------------------------------------------------------
    def picture(self) -> QImage:
        image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
        ink, paper = (QColor("black"), QColor("white")) if self.options["theme"] == "Light" else (QColor("white"), QColor("black"))
        image.fill(QColor("black") if self.asleep else paper)
        if self.asleep:
            return image
        p = QPainter(image)
        p.setPen(ink)
        if self.busy:
            p.setFont(font(30))
            p.drawText(QRect(0, 90, WIDTH, 60), CENTER, "Rockbox")
            p.setFont(font(20))
            p.drawText(QRect(20, 170, WIDTH - 40, 90), CENTER | Qt.TextFlag.TextWordWrap, self.busy)
        else:
            self.screen.paint(p, ink, paper)
        if self.message:
            p.setFont(font(20))
            size = p.fontMetrics().boundingRect(QRect(0, 0, 400, 200), CENTER | Qt.TextFlag.TextWordWrap, self.message)
            box = QRect(0, 0, size.width() + 40, size.height() + 30)
            box.moveCenter(QRect(0, 0, WIDTH, HEIGHT).center())
            p.fillRect(box, paper)
            p.setPen(ink)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(box)
            p.drawText(box, CENTER | Qt.TextFlag.TextWordWrap, self.message)
        p.end()
        return image
