"""Artists as a wall of portraits. Choose one to see their albums."""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QFileDialog, QMenu, QMessageBox, QStackedWidget, QStyle, QWidget

from services import albums, artist_pictures, shelf
from ui import theme
from ui.context import Context
from ui.widgets.album_grid import ALBUM, AlbumDelegate, AlbumGrid
from ui.widgets.common import Progress, button, column, label, row, title
from utils.text import normalize, plural

SORTS = {"name": ("Name", lambda a: normalize(a["name"])), "songs": ("Most songs", lambda a: -a["songs"]),
         "albums": ("Most albums", lambda a: -len(a["albums"]))}


def counts(artist: dict) -> str:
    return f"{plural(len(artist['albums']), 'album')}, {plural(artist['songs'], 'song')}"


def paint_artist(painter: QPainter, rect: QRectF, artist: dict, covers) -> None:
    """A round portrait. Without one, up to four of the artist's covers fill the circle."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    circle = QPainterPath()
    circle.addEllipse(rect)
    painter.setClipPath(circle)
    painter.fillRect(rect, QColor(artist["color"] or theme.RAISED))
    picture = covers.get(artist["picture"]) if artist["picture"] else None
    if picture is not None:
        painter.drawPixmap(rect, picture, QRectF(picture.rect()))
    else:
        parts = [covers.get(c) for c in artist["covers"]]
        parts = [p for p in parts if p is not None]
        if len(parts) >= 4:
            half = rect.width() / 2
            for i, part in enumerate(parts[:4]):
                painter.drawPixmap(QRectF(rect.left() + i % 2 * half, rect.top() + i // 2 * half, half, half), part, QRectF(part.rect()))
        elif parts:
            painter.drawPixmap(rect, parts[0], QRectF(parts[0].rect()))
        else:
            painter.setPen(QColor("#ffffff"))
            painter.setFont(theme.heading(int(rect.width() * .34)))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, artist["name"][:1].upper())
    painter.restore()


class ArtistDelegate(AlbumDelegate):
    def paint(self, painter: QPainter, option, index):
        artist = index.data(ALBUM)
        cell = option.rect.adjusted(8, 8, -8, -4)
        circle = QRectF(cell.left() + 4, cell.top(), cell.width() - 8, cell.width() - 8)
        paint_artist(painter, circle, artist, self.covers)
        painter.save()
        if option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(theme.LABEL), 3))
            painter.drawEllipse(circle.adjusted(1, 1, -1, -1))
        name = QRect(cell.left(), int(circle.bottom()) + 10, cell.width(), 20)
        for font, color, box, text in ((theme.body(14, theme.QFont.Weight.DemiBold), theme.TEXT, name, artist["name"]),
                                       (theme.body(12), theme.MUTED, name.translated(0, 21), counts(artist))):
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, QFontMetrics(font).elidedText(
                text, Qt.TextElideMode.ElideRight, box.width()))
        painter.restore()


class ArtistGrid(AlbumGrid):
    """The cover grid with artists in it."""
    opened = Signal(object)

    def __init__(self, context: Context):
        super().__init__(context)
        self.setItemDelegate(ArtistDelegate(self, context))
        self.setAccessibleName("Artists")
        self.setSelectionMode(AlbumGrid.SelectionMode.SingleSelection)

    def delete(self, _) -> None:
        self.context.message.emit("Open the artist first, then delete an album")

    def _choose(self, index) -> None:
        if index.isValid():
            self.opened.emit(index.data(ALBUM))


class Portrait(QWidget):
    def __init__(self, context: Context, size: int = 132):
        super().__init__()
        self.context, self.artist = context, None
        self.setFixedSize(size, size)
        context.covers.ready.connect(lambda _: self.update())

    def paintEvent(self, _):
        if self.artist:
            paint_artist(QPainter(self), QRectF(self.rect()), self.artist, self.context.covers)


class ArtistsPage(QWidget):
    entering = Signal()                  # an artist is about to open
    leaving = Signal()                   # back to the wall

    def __init__(self, context: Context):
        super().__init__()
        self.context, self.query, self.request, self.current = context, "", 0, None
        self.artists: list[dict] = []
        self.pages = QStackedWidget()
        column(self, (0, 0, 0, 0), 0).addWidget(self.pages)

        wall = QWidget()
        layout = column(wall)
        self.count, self.sort, self.language = label("", "muted"), QComboBox(), QComboBox()
        for key, (name, _) in SORTS.items():
            self.sort.addItem(name, key)
        for name, value in shelf.SPOKEN:
            self.language.addItem(name if value else "All languages", list(value))
        self.sort.setCurrentIndex(max(0, self.sort.findData(context.db.setting("artist_sort"))))
        for box, about in ((self.sort, "Sort artists by"), (self.language, "Language")):
            box.setAccessibleName(about)
            box.setToolTip(about)
            box.currentIndexChanged.connect(lambda _: self._filter())
        self.find = button("Get artist pictures", self._find, "primary",
                           "Looks each artist up by name on Deezer. Only the names are sent.")
        layout.addLayout(row(title("Artists"), self.count, None, self.language, self.sort, self.find, spacing=14))
        self.progress = Progress()
        layout.addWidget(self.progress)
        self.grid = ArtistGrid(context)
        self.grid.opened.connect(self._enter)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.grid, 1)
        self.pages.addWidget(wall)

        one = QWidget()
        layout = column(one)
        self.portrait, self.name, self.facts = Portrait(context), title("", 32), label("", "muted", size=14)
        self.name.setWordWrap(True)
        words = column(margins=(0, 0, 0, 0), spacing=6)
        words.addStretch(1)
        words.addWidget(self.name)
        words.addWidget(self.facts)
        words.addSpacing(6)
        more = button("Picture")
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(lambda: (self.menu.clear(), self._picture_menu(self.menu, self.current)))
        more.setMenu(self.menu)
        words.addLayout(row(button("Play", lambda: self._play(False), "white"), button("Shuffle", lambda: self._play(True)),
                            button("All artists", self.leaving.emit), more, None))
        words.addStretch(1)
        head = row(self.portrait, spacing=24)
        head.addLayout(words, 1)
        layout.addLayout(head)
        layout.addSpacing(6)
        self.albums = AlbumGrid(context)
        self.albums.chosen.connect(context.show_album)
        layout.addWidget(self.albums, 1)
        self.pages.addWidget(one)

        context.library_changed.connect(self.refresh)
        context.artwork_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        self.request += 1
        request = self.request

        def work(_):
            return artist_pictures.artists(self.context.db, shelf.facts(self.context.db)), len(artist_pictures.waiting(self.context.db))

        self.context.tasks.start(work, lambda found: request == self.request and self._show(*found))

    def _show(self, found: list[dict], waiting: int) -> None:
        for artist in found:
            artist["_find"] = normalize(" ".join([artist["name"], *artist["also"]]))
        self.artists = found
        self.find.setVisible(waiting > 0 and self.context.db.setting("online_artists") != "0")
        self._filter()
        if self.current:
            same = next((a for a in found if a["key"] == self.current["key"]), None)
            if same:
                self._fill(same)
            else:
                self.current = None
                self.pages.setCurrentIndex(0)

    def _filter(self) -> None:
        sort, language = self.sort.currentData(), self.language.currentData()
        self.context.db.set_setting("artist_sort", sort)
        shown = sorted((a for a in self.artists if not language or a["language"] in language), key=SORTS["name"][1])
        shown.sort(key=SORTS[sort][1])
        place = self.grid.verticalScrollBar().value()
        model = self.grid.albums
        model.query, model.everything = self.query, shown
        model.filter(self.query)
        QTimer.singleShot(0, self.grid, lambda: self.grid.verticalScrollBar().setValue(place))
        self.count.setText(plural(len(model.shown), "artist"))

    def search(self, text: str) -> None:
        self.query = text
        if self.isVisible():
            self.pages.setCurrentIndex(0)
        self._filter()

    @property
    def opened(self) -> dict | None:
        return self.current if self.pages.currentIndex() == 1 else None

    def show_artist(self, key: str | None) -> None:
        """One artist, or the wall when there is none or it is gone."""
        artist = next((a for a in self.artists if a["key"] == key), None)
        if artist:
            self.open(artist)
        else:
            self.pages.setCurrentIndex(0)

    def showEvent(self, event):
        super().showEvent(event)
        if self.opened:
            self.context.follow_album(self.opened["albums"][0])

    def _enter(self, artist: dict) -> None:
        self.entering.emit()
        self.open(artist)

    def open(self, artist: dict) -> None:
        self._fill(artist)
        self.pages.setCurrentIndex(1)
        self.context.follow_album(artist["albums"][0])

    def _fill(self, artist: dict) -> None:
        self.current = self.portrait.artist = artist
        self.portrait.update()
        self.name.setText(artist["name"])
        self.facts.setText(counts(artist) + (f". Also spelled {', '.join(artist['also'])}" if artist["also"] else ""))
        self.albums.albums.set_albums(sorted(artist["albums"], key=lambda a: (a["year"] or 9999, normalize(a["title"]))))

    def _play(self, mixed: bool) -> None:
        songs = [t for a in self.albums.albums.everything for t in albums.album_tracks(self.context.db, a["id"])]
        self.context.player.play(songs, mixed=mixed)

    # Pictures ---------------------------------------------------------------
    def _find(self) -> None:
        if self.progress.task:
            return
        self.find.setEnabled(False)

        def work(t):
            db = self.context.db
            return artist_pictures.find_all(db, self.context.http, artist_pictures.waiting(db), t.cancelled,
                                            lambda *s: t.post(self._step, *s))

        def done(result):
            found, checked, problem = result
            self._end()
            self.context.message.emit(problem or f"Found pictures for {found:,} of {plural(checked, 'artist')}")

        def failed(error):
            self._end()
            self.context.message.emit(str(error))

        self.progress.begin(self.context.tasks.start(work, done, failed, keep_result=True), "Looking for artist pictures")

    def _step(self, done: int, total: int, text: str) -> None:
        self.progress.step(done, total, text)
        if done % 60 == 0:
            self.refresh()                     # portraits appear while the search goes on

    def _end(self) -> None:
        self.progress.end()
        self.find.setEnabled(True)
        self.refresh()

    def _menu(self, point) -> None:
        index = self.grid.indexAt(point)
        if index.isValid():
            artist, menu = index.data(ALBUM), QMenu(self)
            menu.addAction("Open", lambda: self._enter(artist))
            self._picture_menu(menu, artist)
            menu.exec(self.grid.viewport().mapToGlobal(point))

    def _picture_menu(self, menu: QMenu, artist: dict) -> None:
        menu.addAction("Choose a picture from this computer", lambda: self._own(artist))
        menu.addAction("Look for a picture online", lambda: self._look(artist)).setEnabled(self.context.db.setting("online_artists") != "0")
        menu.addAction("Use album covers instead", lambda: self._set(artist, None)).setEnabled(bool(artist["picture"]))

    def _own(self, artist: dict) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Picture of {artist['name']}", "", "Pictures (*.jpg *.jpeg *.png *.webp *.bmp)")
        if path:
            self._set(artist, path)

    def _set(self, artist: dict, path: str | None) -> None:
        try:
            artist_pictures.choose(self.context.db, artist["name"], path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Artist picture", str(error))
        self.refresh()

    def _look(self, artist: dict) -> None:
        def done(found):
            self.context.message.emit(f"Found a picture of {artist['name']}" if found else f"No picture found for {artist['name']}")
            self.refresh()
        self.context.tasks.start(lambda t: artist_pictures.look_up(self.context.db, self.context.http, artist["name"], t.cancelled),
                                 done, lambda e: self.context.message.emit(str(e)))
