"""The shelf. The chosen album stands large in its own light above one endless shelf of every album.
The bookcase shows many shelves at once, and an album opens below its own shelf."""
from __future__ import annotations

import random

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPixmap, QResizeEvent
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QComboBox, QGraphicsDropShadowEffect, QHeaderView, QLineEdit, QMenu,
                               QScrollArea, QStackedLayout, QWidget)

from services import albums, glow, language, shelf
from ui import theme
from ui.album_actions import fill_menu, play_album, to_bin
from ui.bulk_merge import merge_many
from ui.context import Context
from ui.images import as_qimage
from ui.library import TrackTable
from ui.widgets.choice import Choice
from ui.widgets.common import Cover, Empty, button, column, label, row, title
from ui.widgets.spines import Spines
from utils.text import format_duration, normalize, plural

SIZES = {"small": .8, "normal": 1.0, "large": 1.3}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ#"


class AlbumView(QWidget):
    """What the large album and the opened one in the bookcase share: facts, buttons and songs."""

    def __init__(self, context: Context):
        super().__init__()
        self.context, self.album = context, None

    def facts_of(self, album: dict) -> str:
        facts = [str(album["year"] or ""), plural(album["track_count"], "song"), format_duration(album["duration"] or 0)]
        if album["art_versions"] > 1:
            facts.append(f"{album['art_versions']} different covers in its files")
        return ", ".join(f for f in facts if f)

    def actions(self):
        more, self.menu = button("More"), QMenu(self)
        self.remove = button("Delete album", self.delete, tip="Goes to the Recycle Bin. Settings can put it back.")
        self.menu.aboutToShow.connect(lambda: (self.menu.clear(), fill_menu(self.menu, self.context, self, self.album)))
        more.setMenu(self.menu)
        self.extra = [button("Edit tags", self._edit), button("Lyrics", self._lyrics)]
        return row(button("Play", lambda: play_album(self.context, self.album), "white"), *self.extra, self.remove, more, None)

    def _make_room(self, width: int) -> None:
        """Without room for every button, tags and lyrics are found under More."""
        for item in self.extra:
            item.setVisible(width >= theme.px(500))

    def song_table(self, high: int) -> TrackTable:
        self.table = TrackTable(self.context, hearts=True)
        self.table.setObjectName("songs")
        for index in range(self.table.tracks.columnCount()):
            self.table.setColumnHidden(index, index not in (0, 4, 8, self.table.heart_column))
        self._numbers(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.hide()
        theme.rows(self.table, high)
        self.table.setAlternatingRowColors(False)
        self.table.tracks.plain = True
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._name_delete())
        self.table.tracks.modelReset.connect(self._name_delete)
        return self.table

    def _numbers(self, room: bool) -> None:
        self.table.setColumnHidden(4, not room or self.context.db.setting("track_numbers") != "1")

    def _name_delete(self) -> None:
        """The button always says what it would delete."""
        count = len(self.table.chosen())
        self.remove.setText("Delete album" if not count else "Delete song" if count == 1 else f"Delete {count:,} songs")

    def delete(self, key: bool = False) -> None:
        chosen = self.table.chosen()
        if chosen:
            to_bin(self.context, self, chosen, key=key)
        elif self.album:
            to_bin(self.context, self, albums.album_tracks(self.context.db, self.album["id"]), self.album["title"], key)

    def _edit(self) -> None:
        self.context.edit_tracks.emit([t["id"] for t in self.table.chosen() or self.table.tracks.everything])

    def _lyrics(self) -> None:
        songs = self.table.chosen() or self.table.tracks.shown
        if songs:
            self.context.show_lyrics.emit(songs[0]["id"])


class AlbumBand(AlbumView):
    """An album on a strip of glass: the cover, what it is, what you can do, and its songs."""

    def __init__(self, context: Context, close=None, songs: bool = True):
        super().__init__(context)
        self.songs = songs
        self.setObjectName("band")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.tall = 276 if songs else 176
        self.cover = Cover(self.tall - 40)
        self.name, self.artist, self.facts = title("", 25), label("", size=15), label("", wrap=True)
        self.name.setWordWrap(True)
        side = column(margins=(0, 0, 0, 0), spacing=6)
        side.addStretch(1)
        for item in (self.name, self.artist, self.facts):
            side.addWidget(item)
        layout = row(self.cover, spacing=22)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addLayout(side, 1)
        if songs:
            side.addSpacing(8)
            side.addLayout(self.actions())
            layout.addWidget(self.song_table(29), 1)
            layout.addWidget(button("Close", close), 0, Qt.AlignmentFlag.AlignTop)
        side.addStretch(1)
        self.setLayout(layout)
        context.covers.ready.connect(self._cover_ready)

    def sizeHint(self):
        return QSize(600, self.tall)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.songs:
            room = (self.width() - self.tall - 130) // 2
            self._make_room(room)
            narrow = room < theme.px(300)
            self.cover.setFixedSize(*[150 if narrow else self.tall - 40] * 2)
            self._numbers(not narrow)

    def show_album(self, album: dict, note: str = "") -> None:
        self.album = album
        self.name.setText(album["title"])
        self.artist.setText(album["artist"])
        self.facts.setText(note or self.facts_of(album))
        self.cover.set(self.context.covers.get(album["cover"]), album["color"])
        if self.songs:
            self.table.tracks.set_tracks(albums.album_tracks(self.context.db, album["id"]))

    def _cover_ready(self, digest: str) -> None:
        if self.album and digest == self.album["cover"]:
            self.cover.set(self.context.covers.get(digest), self.album["color"])


class Hero(AlbumView):
    """The chosen album, as large as the window allows. Without one, a way to pick."""
    LARGEST = 440

    def __init__(self, context: Context, close, surprise, mix):
        super().__init__(context)
        self.sharp: dict[str, QPixmap] = {}                    # the last few covers at full size
        self.stack = QStackedLayout(self)
        self.setMinimumHeight(170)
        rest = QWidget()
        idle = column(rest, (8, 0, 8, 0), 12)
        idle.addStretch(1)
        idle.addWidget(title("Pick a record", 56))
        idle.addWidget(label("The whole window takes on the light of its cover.", size=17))
        idle.addSpacing(6)
        self.surprise, self.mix = button("Surprise me", surprise, "white"), button("Shuffle everything", mix)
        idle.addLayout(row(self.surprise, self.mix, None))
        idle.addStretch(1)
        page = QWidget()
        self.cover = Cover(300)
        shadow = QGraphicsDropShadowEffect(self.cover, blurRadius=60, color=QColor(0, 0, 0, 170))
        shadow.setOffset(0, 16)
        self.cover.setGraphicsEffect(shadow)
        self.name, self.artist, self.facts = title("", 56), label("", size=19), label("", "muted", 14, wrap=True)
        self.name.setWordWrap(True)
        about = QWidget()
        words = column(about, (0, 0, 0, 0), 5)
        for item in (self.name, self.artist, self.facts):
            words.addWidget(item)
        words.addSpacing(10)
        words.addLayout(self.actions())
        words.addStretch(1)
        self.side = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.side.setSpacing(16)
        self.side.addWidget(about)
        self.side.addWidget(self.song_table(32), 1)
        self.shut = button("", close, "tool", "Close this album")
        self.shut.setAccessibleName("Close this album")
        self.shut.setIcon(theme.icon("close"))
        self.shut.setFixedSize(34, 34)
        layout = row(spacing=44)
        layout.setContentsMargins(8, 10, 0, 0)
        layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(self.side, 1)
        layout.addWidget(self.shut, 0, Qt.AlignmentFlag.AlignTop)
        page.setLayout(layout)
        self.stack.addWidget(rest)
        self.stack.addWidget(page)
        context.covers.ready.connect(self._cover_ready)

    def show_album(self, album: dict | None) -> None:
        self.album = album
        self.stack.setCurrentIndex(1 if album else 0)
        if not album:
            return
        self.name.setText(album["title"])
        self.artist.setText(album["artist"])
        self.facts.setText(self.facts_of(album))
        self.table.tracks.set_tracks(albums.album_tracks(self.context.db, album["id"]))
        self.table.scrollToTop()
        self._fit()
        self._picture()

    def _picture(self) -> None:
        """The small cover at once, then the full one from the music file."""
        album, digest = self.album, self.album["cover"]
        self.cover.set(self.sharp.get(digest) or self.context.covers.get(digest), album["color"])
        if digest and digest not in self.sharp:
            def load(_):
                image = glow.full_cover(self.context.db, album)
                return as_qimage(image) if image else QImage()
            self.context.tasks.start(load, lambda image: self._sharpen(digest, image), lambda _: None, pool="local")

    def _sharpen(self, digest: str, image: QImage) -> None:
        if image.isNull():
            return
        while len(self.sharp) >= 6:
            del self.sharp[next(iter(self.sharp))]
        self.sharp[digest] = QPixmap.fromImage(image)
        self._cover_ready(digest)

    def _cover_ready(self, digest: str) -> None:
        if self.album and digest == self.album["cover"]:
            self.cover.set(self.sharp.get(digest) or self.context.covers.get(digest), self.album["color"])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        width, height = self.width(), self.height()
        size = max(120, min(self.LARGEST, height - 34, int(width * .34)))
        tall = height >= 360                                   # songs below the name, or beside it when there is no room
        self.cover.setFixedSize(size, size)
        way = QBoxLayout.Direction.TopToBottom if tall else QBoxLayout.Direction.LeftToRight
        self.side.setDirection(way)
        self.side.setStretch(0, 0 if tall else 1)
        self.table.setMaximumWidth(620 if tall else 16777215)
        self._numbers(tall)
        room = width - size - 110
        room = room if tall else (room - 16) // 2
        self._make_room(room)
        largest = 56 if tall else 32
        for points in range(largest, 19, -2):                  # the largest letters that fit on two lines
            font = theme.heading(points)
            metrics = QFontMetrics(font)
            box = metrics.boundingRect(0, 0, room, 9999, Qt.TextFlag.TextWordWrap, self.name.text())
            if box.height() <= metrics.lineSpacing() * 2 + 2 and box.width() <= room:
                break
        self.name.setProperty("letters", points)
        self.name.setFont(font)


class Strip(QScrollArea):
    """The endless shelf. The mouse wheel moves along it."""

    def __init__(self, spines: Spines):
        super().__init__()
        self.spines = spines
        self.setWidget(spines)
        spines.setAutoFillBackground(False)                    # or the shelf would be black instead of glass
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.horizontalScrollBar().setSingleStep(60)

    def fit(self, tall: int) -> None:
        self.spines.tall = tall
        self.spines.set_albums(self.spines.albums, list(self.spines.parts.items()))
        self.setFixedHeight(self.spines.height() + self.horizontalScrollBar().sizeHint().height() + 2)

    def wheelEvent(self, event):
        turn = event.angleDelta()
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - (turn.y() if abs(turn.y()) > abs(turn.x()) else turn.x()) * 2)
        event.accept()

    def go_to(self, place: int, middle: bool = True) -> None:
        spot = self.spines.rect_of(place)
        self.horizontalScrollBar().setValue(int(spot.center().x() - self.viewport().width() / 2 if middle else spot.left() - 2))

    def sees(self, place: int) -> bool:
        spot, left = self.spines.rect_of(place), self.horizontalScrollBar().value()
        return left <= spot.left() and spot.right() <= left + self.viewport().width()


class ShelfPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.query, self.request, self.wanted = context, "", 0, None
        self.everything: list[dict] = []
        self.shown: list[dict] = []
        self.parts: list[tuple[int, str]] = []
        self.language, self.filters = (), {}
        self.reading = False
        self.many = context.db.setting("shelf_view") == "bookcase"
        self.stack = QStackedLayout(self)
        holder = QWidget()
        column(holder, (36, 14, 36, 0)).addWidget(Empty(
            "Fill your shelf", "Choose the folder that holds your music. CATALOG reads the tags and covers "
            "and leaves every file exactly as it is.", "Choose music folder", context.choose_folder.emit))
        page = QWidget()
        layout = column(page, (28, 6, 28, 14), 9)
        self.hero = Hero(context, self.close_album, self._surprise, self._mix)
        self.count = label("", "muted")
        self.letters = {}
        for letter in LETTERS:
            self.letters[letter] = button(letter, lambda c=letter: self._jump(c), "letter")
            self.letters[letter].setFixedWidth(23)
            self.letters[letter].setAccessibleName("Artists that start with a number or sign" if letter == "#" else
                                                   f"Artists that start with {letter}")
        self.letter_row = QWidget()
        self.letter_row.setLayout(row(*self.letters.values(), None, spacing=0))
        bar = self._filter_bar()
        self.views, group = {}, QButtonGroup(self)
        for text, many, tip in (("One shelf", False, "One long shelf below the chosen album"),
                                ("Bookcase", True, "Many shelves at once")):
            item = self.views[many] = button(text, lambda m=many: self._look(m), "filter", tip)
            item.setCheckable(True)
            item.setChecked(many == self.many)
            group.addButton(item)
        layout.addWidget(self.hero, 1)
        layout.addLayout(row(*self.views.values(), button("Vinyl grid", lambda: context.show_page.emit("albums"), "filter"),
                             button("Artists", lambda: context.show_page.emit("artists"), "filter"),
                             button("Merge albums", lambda: merge_many(context, self), "filter", "Find albums that are there in several editions"), None,
                             self.count, self.sort, self.group, spacing=6))
        layout.addLayout(bar)
        layout.addWidget(self.letter_row)
        self.none = label("", "muted")
        self.none.hide()
        layout.addWidget(self.none)

        self.strip = Strip(Spines(height=150, endless=True))
        self.glass = QWidget()
        self.glass.setObjectName("glass")
        self.glass.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column(self.glass, (16, 6, 16, 6), 0).addWidget(self.strip)
        layout.addWidget(self.glass)

        self.area, self.case = QScrollArea(), Spines()
        inner = QWidget()
        inner.setObjectName("page")
        body = column(inner, (0, 0, 10, 24), 0)
        body.addWidget(self.case)
        body.addStretch(1)
        self.area.setWidget(inner)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.verticalScrollBar().setSingleStep(36)
        self.area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(self.area, 1)
        self.stack.addWidget(holder)
        self.stack.addWidget(page)
        self.band = AlbumBand(context, self.close_album)
        self.band.setParent(self.case)
        self.band.hide()
        self.case.panel = self.band
        for spines in (self.strip.spines, self.case):
            spines.chosen.connect(self.open)
            spines.closed.connect(self.close_album)
            spines.asked.connect(self._menu)
            spines.unwanted.connect(self._delete)
        for panel in (self.hero, self.band):
            panel.table.installEventFilter(self)
        self._arrange()
        self.fit()
        context.library_changed.connect(self.refresh)
        context.recounted.connect(self.refresh)
        context.changed_setting.connect(lambda key: key == "vinyl_colors" and self.refresh())
        context.artwork_changed.connect(lambda _: self.refresh())
        self.refresh()

    @property
    def spines(self) -> Spines:
        return self.case if self.many else self.strip.spines

    @property
    def album(self) -> dict | None:
        return (self.band if self.many else self.hero).album

    def _arrange(self) -> None:
        self.hero.setVisible(not self.many)
        self.glass.setVisible(not self.many and bool(self.shown))
        self.area.setVisible(self.many)

    def _look(self, many: bool) -> None:
        """One shelf or the bookcase. The chosen album stays open."""
        if many == self.many:
            return
        chosen = self.album
        self.context.db.set_setting("shelf_view", "bookcase" if many else "")
        self.many = many
        self.hero.show_album(None)
        self.band.album = None
        self.case.open(-1)
        self.strip.spines.open(-1)
        self._arrange()
        self.search(self.query)
        if chosen and self.spines.place_of(chosen["id"]) >= 0:
            QTimer.singleShot(0, lambda: self.open(chosen["id"]))
        else:
            self.close_album()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_strip()

    def _fit_strip(self) -> None:
        self.strip.fit(int((150 if self.height() >= 690 else 104) * self.strip.spines.scale))

    def fit(self) -> None:
        """The size of the records, from the settings."""
        scale = SIZES.get(self.context.db.setting("shelf_size"), 1.0)
        self.strip.spines.scale = self.case.scale = scale
        self.case.tall = int(96 * scale)
        self.case._arrange()
        self.band.resizeEvent(QResizeEvent(self.band.size(), self.band.size()))
        self._fit_strip()
        self.hero._fit()
        place = self.spines.opened
        if place >= 0 and self.many:
            self.area.verticalScrollBar().setValue(self.case.top_of(place))
        elif place >= 0:
            self.strip.go_to(place)

    def _delete(self, album_id: int) -> None:
        album = next((a for a in self.shown if a["id"] == album_id), None)
        if album:
            to_bin(self.context, self, albums.album_tracks(self.context.db, album_id), album["title"], key=True)

    def eventFilter(self, watched, event):
        """Left and Right go through the albums from the list of songs too."""
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.keyPressEvent(event)
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and self.shown:
            self.spines.setFocus()
            self.spines.keyPressEvent(event)
        elif event.key() == Qt.Key.Key_Delete and self.album:
            if not event.isAutoRepeat():
                (self.band if self.many else self.hero).delete(key=True)
        else:
            super().keyPressEvent(event)

    def refresh(self) -> None:
        self.request += 1
        request = self.request
        self.context.tasks.start(lambda _: shelf.facts(self.context.db),
                                 lambda found: request == self.request and self._show(found))

    def _show(self, found: list[dict]) -> None:
        for album in found:
            album["_find"] = normalize(f"{album['artist']} {album['title']}")
        self.everything = found
        for name, item in self.filters.items():
            item.set_options(shelf.options(found, name))
        self.stack.setCurrentIndex(1 if found or self.context.db.value("SELECT 1 FROM tracks LIMIT 1") else 0)
        bars = self.area.verticalScrollBar(), self.strip.horizontalScrollBar()
        places = [bar.value() for bar in bars]
        self.search(self.query)
        for bar, place in zip(bars, places):
            bar.setValue(place)
        if self.wanted is not None:
            self.open(self.wanted)
        self._read_lyrics()

    def _read_lyrics(self) -> None:
        """New lyrics tell the language of a song. The shelf is on show meanwhile and sorts itself out afterwards."""
        if self.reading:
            return

        def done(learned):
            self.reading = False
            if learned:
                self.context.recounted.emit()

        self.reading = True
        self.context.tasks.start(lambda task: language.read_lyrics(self.context.db, task.cancelled), done, lambda _: done(False))

    def search(self, text: str) -> None:
        self.query = text
        words = [normalize(w) for w in text.split()]
        chosen = {name: item.chosen for name, item in self.filters.items()} | {"language": set(self.language)}
        used, sort, group = any(chosen.values()), self.sort.currentData(), self.group.currentData()
        shown = [a for a in self.everything if all(w in a["_find"] for w in words) and shelf.matches(a, chosen)]
        self.shown, self.parts = shelf.arrange(shown, sort, group)
        self.spines.set_albums(self.shown, self.parts)
        self.strip.fit(self.strip.spines.tall)
        self.count.setText(plural(len(shown), "record") + (f" of {len(self.everything):,}" if used or text else ""))
        self.clear.setVisible(used)
        for item in (self.shuffle, self.hero.surprise, self.hero.mix):
            item.setEnabled(bool(shown))
        self.hero.mix.setText("Shuffle everything" if len(shown) == len(self.everything) else "Shuffle these")
        self.none.setText("No album fits. Clear a filter or change the search." if self.everything else "")
        self.none.setVisible(not shown and bool(self.everything))
        self.letter_row.setVisible(sort == "artist" and group == "none")
        self._arrange()
        starts = {normalize(a["artist"])[:1] for a in shown}
        for letter, item in self.letters.items():
            item.setEnabled(any(not "a" <= s <= "z" for s in starts) if letter == "#" else letter.lower() in starts)
        self._keep_open()

    def _keep_open(self) -> None:
        """After a change of the library or the filters, show the chosen album as it is now."""
        if not self.album:
            return
        if self.many:
            if self.spines.opened >= 0:
                self.band.show_album(self.spines.albums[self.spines.opened])
            else:
                self.close_album()
        else:                                        # it stays on show while a filter hides its record
            now = next((a for a in self.everything if a["id"] == self.album["id"]), None)
            if now:
                changed = now["cover"] != self.album["cover"]
                self.hero.show_album(now)
                self.spines.open(self.spines.place_of(now["id"]))
                if changed and self.isVisible():
                    self.context.follow_album(now)
            else:
                self.close_album()

    # Filters ------------------------------------------------------------------
    def _filter_bar(self):
        self.languages, group = {}, QButtonGroup(self)
        for text, value in shelf.SPOKEN:
            item = self.languages[value] = button(text, lambda v=value: self._speak(v), "filter")
            item.setCheckable(True)
            item.setChecked(not value)
            group.addButton(item)
            item.setToolTip("" if len(value) < 2 else "Every other language, Arabic too")
        self.filters = {"vinyl_genre": Choice("Genre"), "moods": Choice("Mood"), "decade": Choice("Decade"),
                        "songs": Choice("Length"), "needs": Choice("Condition", shelf.NEEDS)}
        for item in self.filters.values():
            item.changed.connect(self._again)
        self.clear = button("Clear filters", self._clear, "flat")
        self.sort, self.group = QComboBox(), QComboBox()
        for box, names, setting, about in ((self.sort, shelf.SORTS, "shelf_sort", "Sort by"),
                                           (self.group, shelf.GROUPS, "shelf_group", "Split the shelf by")):
            for key, value in names.items():
                box.addItem(value if isinstance(value, str) else value[0], key)
            saved = self.context.db.setting(setting)
            if setting == "shelf_group" and saved == "genres":
                saved = "vinyl_genre"
            box.setCurrentIndex(max(0, box.findData(saved)))
            box.setAccessibleName(about)
            box.setToolTip(about)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            box.currentIndexChanged.connect(lambda _, b=box, s=setting: (self.context.db.set_setting(s, b.currentData()), self._again()))
        self.shuffle = button("Shuffle these", self._mix, tip="Play every song of the albums shown here in a random order")
        return row(*self.languages.values(), *self.filters.values(), self.clear, None, self.shuffle, spacing=6)

    def _speak(self, language: tuple) -> None:
        self.language = language
        self._again()
        self.spines.setFocus()

    def _clear(self) -> None:
        for item in self.filters.values():
            item.clear()
        self.languages[()].setChecked(True)
        self._speak(())

    def _again(self) -> None:
        self.area.verticalScrollBar().setValue(0)
        self.strip.horizontalScrollBar().setValue(0)
        self.search(self.query)

    def _mix(self) -> None:
        wanted = {a["id"] for a in self.shown}
        self.context.player.play([t for t in albums.tracks(self.context.db) if t["album_id"] in wanted], mixed=True)

    def _menu(self, album_id: int, point) -> None:
        album, menu = next(a for a in self.shown if a["id"] == album_id), QMenu(self)
        fill_menu(menu, self.context, self, album)
        menu.exec(point)

    def _surprise(self) -> None:
        self.open(random.choice(self.shown)["id"])

    def _jump(self, letter: str) -> None:
        place = self.spines.first_with(letter)
        if place >= 0:
            self.spines.current = place
            if self.many:
                self.area.verticalScrollBar().setValue(self.case.top_of(place))
            else:
                self.strip.go_to(place, middle=False)
            self.spines.setFocus()

    def open(self, album_id: int) -> None:
        place = self.spines.place_of(album_id)
        if place < 0 and any(a["id"] == album_id for a in self.everything):
            self._clear()                             # it is only hidden by a filter
            place = self.spines.place_of(album_id)
        if place < 0:
            self.wanted = album_id                    # opened before the shelf was filled
            return
        self.wanted = None
        album = self.spines.albums[place]
        if self.many:
            before = self.case.top_of(place) - self.area.verticalScrollBar().value()
            self.band.show_album(album)
            self.case.open(place)
            # Keep the clicked shelf where it was, unless the album would open off screen.
            QTimer.singleShot(0, lambda: self._settle(place, before))
        else:
            self.hero.show_album(album)
            self.strip.spines.open(place)
            if not self.strip.sees(place):
                self.strip.go_to(place)
        self.context.follow_album(album)

    def _settle(self, place: int, before: int) -> None:
        room = self.area.viewport().height() - self.case.step - self.band.tall - 10
        self.area.verticalScrollBar().setValue(self.case.top_of(place) - max(0, min(before, room)))

    def close_album(self) -> None:
        self.wanted = None
        spines, place = self.spines, self.spines.opened
        before = self.case.top_of(place) - self.area.verticalScrollBar().value() if self.many and place >= 0 else 0
        spines.open(-1)
        spines.current = place
        if self.many and place >= 0:
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(self.case.top_of(place) - before))
        self.band.album = None
        self.band.hide()
        self.hero.show_album(None)
        self.context.follow_album(None)

    def showEvent(self, event):
        super().showEvent(event)
        self.context.follow_album(self.album)
        if not isinstance(QApplication.focusWidget(), QLineEdit):          # the arrows work at once, unless you are searching
            self.spines.setFocus()
