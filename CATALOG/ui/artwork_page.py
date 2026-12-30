"""The artwork browser: search online, bring your own, choose, then apply."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QCompleter, QFileDialog, QInputDialog, QLineEdit, QMenu, QMessageBox, QProgressBar,
                               QSplitter, QStackedWidget, QTabBar, QWidget)

from services import albums, artwork_apply
from services.artwork_manager import IMAGE_FILTER
from services.artwork_providers.base import Candidate
from services.artwork_search import SearchResult
from ui.artwork_preview import AdjustDialog, ApplyDialog, PreviewDialog, show_report
from ui.context import Context
from ui.images import png_bytes, to_qimage
from ui.widgets.artwork_grid import ArtworkGrid, Tile
from ui.widgets.common import Cover, Empty, button, column, label, row, title
from utils.text import format_size, plural

ONLINE, SAVED = 0, 1


class ArtworkPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context, self.tasks = context, context.tasks
        self.album: dict | None = None
        self.search_task = None
        self.last_search: tuple[str, int] = ("", 0)      # keywords, offset
        self.next_offset: int | None = None
        self.by_digest: dict[str, Tile] = {}
        self.choices: dict[str, int] = {}
        self.setAcceptDrops(True)

        layout = column(self, (0, 14, 0, 0), 0)
        split = QSplitter()
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        split.addWidget(self._album_panel())
        split.addWidget(self._browser())
        split.setSizes([300, 900])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        QShortcut(QKeySequence.StandardKey.Paste, self, activated=self.paste,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        context.library_changed.connect(self._reload_choices)
        context.artwork_changed.connect(self._artwork_changed)
        context.covers.ready.connect(self._cover_ready)
        context.waiting.connect(lambda text: self.search_task and self.status.setText(text))
        self._reload_choices()
        self._show_album()
        self._search_state()

    # Layout -------------------------------------------------------------
    def _album_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(270)
        panel.setMaximumWidth(380)
        layout = column(panel, (28, 10, 20, 18), 8)
        self.picker = QLineEdit()
        self.picker.setPlaceholderText("Choose an album")
        self.picker.setClearButtonEnabled(True)
        self.names = QStringListModel()
        completer = QCompleter(self.names, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(12)
        completer.activated.connect(self._picked)
        self.picker.setCompleter(completer)
        self.cover = Cover(232)
        self.name = title("", 21)
        self.name.setWordWrap(True)
        self.artist, self.facts = label("", wrap=True), label("", "muted", wrap=True)
        self.apply_button = button("Apply to album", self.apply, "primary",
                                   "Write the chosen cover into this album's music files, after a preview")
        self.restore_button = button("Restore original", self.restore,
                                     tip="Go back to the cover this album came with")
        layout.addWidget(self.picker)
        layout.addSpacing(6)
        for item in (self.cover, self.name, self.artist, self.facts):
            layout.addWidget(item)
        layout.addSpacing(6)
        layout.addWidget(self.apply_button)
        layout.addWidget(self.restore_button)
        layout.addStretch(1)
        return panel

    def _browser(self) -> QWidget:
        panel = QWidget()
        layout = column(panel, (24, 10, 28, 14), 10)
        self.words = QLineEdit()
        self.words.setPlaceholderText("Or type your own keywords, for example: sade diamond life vinyl")
        self.words.setClearButtonEnabled(True)
        self.words.returnPressed.connect(self.search)
        self.words.textChanged.connect(lambda _: self._search_label())
        self.search_button = button("Search online", self.search, "primary")
        self.again_button = button("Search again", lambda: self.search(fresh=True),
                                   tip="Ask the online sources again instead of using saved results")
        self.import_button = button("Import")
        menu = QMenu(self)
        menu.addAction("Image from this computer", self.import_files)
        menu.addAction("Image from a web address", self.import_url)
        menu.addAction("Paste from clipboard", self.paste).setShortcut(QKeySequence.StandardKey.Paste)
        self.import_button.setMenu(menu)
        layout.addLayout(row(self.words, self.search_button, self.again_button, self.import_button))

        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab("Online results")
        self.tabs.addTab("Saved for this album")
        self.status, self.bar = label("", "muted"), QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(120)
        self.stop_button = button("Stop", self._stop, "flat")
        self.retry_button = button("Retry", self._retry)
        layout.addLayout(row(self.tabs, None, self.status, self.bar, self.stop_button, self.retry_button))

        self.online, self.saved = ArtworkGrid(), ArtworkGrid()
        self.empty = Empty("", "")
        self.grids = QStackedWidget()
        for item in (self.online, self.saved, self.empty):
            self.grids.addWidget(item)
        layout.addWidget(self.grids, 1)
        self.more_button = button("Load more releases", self._more)
        layout.addLayout(row(self.more_button, None))

        self.choice = QWidget()
        self.choice.setObjectName("panel")
        self.choice.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.choice_text, self.choice_facts = label("", wrap=True), label("", "muted", wrap=True)
        text = column(margins=(0, 0, 0, 0), spacing=2)
        text.addWidget(self.choice_text)
        text.addWidget(self.choice_facts)
        self.preview_button = button("Preview", lambda: self._preview(self._tile()))
        self.favorite_button = button("Favorite", self._favorite)
        self.adjust_button = button("Adjust", self._adjust, tip="Crop or resize into a new version")
        self.download_button = button("Download", self._download, tip="Save the full-size image for this album")
        self.use_button = button("Use this cover", self._use, "primary",
                                 "Show and export this cover in CATALOG. Your music files stay as they are.")
        bar = row()
        bar.setContentsMargins(14, 10, 14, 10)
        bar.addLayout(text, 1)
        for item in (self.preview_button, self.favorite_button, self.adjust_button, self.download_button,
                     self.use_button):
            bar.addWidget(item)
        self.choice.setLayout(bar)
        layout.addWidget(self.choice)

        self.tabs.currentChanged.connect(lambda _: self._show_grid())
        for grid in (self.online, self.saved):
            grid.picked.connect(lambda _: self._show_choice())
            grid.opened.connect(self._preview)
        self.online.clicked.connect(lambda index: self._retry_thumb(index))
        return panel

    # Album --------------------------------------------------------------
    def _reload_choices(self) -> None:
        def show(found):
            self.choices = {}
            for album in found:
                name = f"{album['artist']}: {album['title']}"
                if name in self.choices:
                    name += f" ({album['year']}, {plural(album['track_count'], 'track')}, {album['id']})"
                self.choices[name] = album["id"]
            self.names.setStringList(list(self.choices))
            if self.album:
                self._reload_album()

        self.tasks.start(lambda _: albums.albums(self.context.db), show)

    def _picked(self, name: str) -> None:
        if name in self.choices:
            self.open(self.choices[name], search=False)

    def open(self, album_id: int, search: bool = True) -> None:
        """Show an album. 'Change cover' also starts the online search straight away."""
        same = bool(self.album and self.album["id"] == album_id)
        self.album = albums.album(self.context.db, album_id)
        self.context.follow_album(self.album)
        if same and self.online.art.tiles:
            self._reload_album()
            return
        self._stop()
        self.words.clear()
        self.picker.clear()
        self.online.art.clear()
        self.by_digest.clear()
        self.next_offset, self.last_search = None, ("", 0)
        self.status.clear()
        self.retry_button.hide()
        self.tabs.setCurrentIndex(ONLINE)
        self._show_album()
        if not self.album:
            return
        self.tasks.start(lambda _: self.context.artwork.capture_original(album_id),
                         lambda _: self._is(album_id) and self._load_saved(), self._warn)
        if search:
            self.search()

    def _is(self, album_id: int) -> bool:
        return bool(self.album and self.album["id"] == album_id)

    def _reload_album(self) -> None:
        self.album = albums.album(self.context.db, self.album["id"])
        self._show_album()

    def _artwork_changed(self, album_id: int) -> None:
        if self._is(album_id):
            self._reload_album()

    def _show_album(self) -> None:
        album = self.album
        for item in (self.search_button, self.again_button, self.import_button, self.words):
            item.setEnabled(bool(album))
        self._search_label()
        self.name.setText(album["title"] if album else "No album chosen")
        self.artist.setText(album["artist"] if album else "Pick one above, or open an album and choose Change cover.")
        self.cover.set(self.context.covers.get(album["cover"]) if album else None, album["color"] if album else None)
        self.restore_button.setEnabled(bool(album and (album["selected_id"] or artwork_apply.restorable(
            self.context.db, album["id"]))))
        self.apply_button.setEnabled(bool(album and album["selected_id"]))
        if not album:
            self.facts.clear()
        self._load_saved()

    def _cover_ready(self, digest: str) -> None:
        if self.album and digest == self.album["cover"]:
            self.cover.set(self.context.covers.get(digest), self.album["color"])

    def _load_saved(self, pick: int | None = None) -> None:
        """Rebuild the saved tab from the database."""
        items = self.context.artwork.items(self.album["id"]) if self.album else []
        selected = self.album["selected_id"] if self.album else None
        old = {t.item["id"]: t.pixmap for t in self.saved.art.tiles}
        chosen = self.saved.tile()
        keep = pick or (chosen.item["id"] if chosen else None)
        tiles = []
        for index, item in enumerate(items):
            current = item["id"] == selected or (selected is None and item["kind"] == "original"
                                                 and item["sha256"] == self.album["cover"])
            tiles.append(Tile((index,), (item["source"], f"{item['width']} × {item['height']} {item['format']}"),
                              item=item, pixmap=old.get(item["id"]), current=current))
        self.saved.art.clear(tiles)
        self.tabs.setTabText(SAVED, f"Saved for this album ({len(tiles)})" if tiles else "Saved for this album")
        for tile in tiles:
            if tile.current:
                item = tile.item
                self.facts.setText(f"{item['width']} × {item['height']} {item['format']}, {format_size(item['bytes'])}\n"
                                   f"{item['source']}")
            if tile.pixmap is None:
                self._load_tile(self.saved, tile, lambda task, t=tile: self.context.artwork.data(t.item))
            if tile.item["id"] == keep:
                self.saved.pick(tile)
        if self.album and not any(t.current for t in tiles):
            self.facts.setText("" if self.album["cover"] else "This album has no cover yet.")
        self._show_grid()

    # Search -------------------------------------------------------------
    def _search_label(self) -> None:
        self.search_button.setText("Search with keywords" if self.words.text().strip() else "Search online")

    def search(self, fresh: bool = False) -> None:
        if self.album:
            self.context.http.fresh_since = time.time() if fresh else 0.0
            self._run(self.words.text().strip(), 0)

    def _more(self) -> None:
        if self.next_offset is not None:
            self._run(self.last_search[0], self.next_offset)

    def _retry(self) -> None:
        self._run(*self.last_search)

    def _run(self, words: str, offset: int) -> None:
        self._stop()
        self.last_search = (words, offset)
        if not offset:
            self.online.art.clear()
            self.by_digest.clear()
        self.next_offset = None
        self.tabs.setCurrentIndex(ONLINE)
        self.status.setText("Searching MusicBrainz")
        self.bar.setRange(0, 0)
        artist, name = self.album["artist"], self.album["title"]
        if self.album["compilation"]:
            artist = ""

        def work(task):
            return self.context.search.search(
                artist, name, words, offset, task.cancelled,
                on_candidates=lambda found: task.post(self._found, found, task),
                on_progress=lambda done, total: task.post(self._progress, done, total))

        self.search_task = self.tasks.start(work, self._finished, self._search_failed)
        self._search_state()

    def _search_state(self) -> None:
        running = self.search_task is not None
        self.bar.setVisible(running)
        self.stop_button.setVisible(running)
        self.retry_button.hide()
        self._show_grid()

    def _stop(self) -> None:
        if self.search_task:
            self.search_task.cancel()
            self.search_task = None
            self.status.setText("Search stopped")
            self._search_state()

    def _progress(self, done: int, total: int) -> None:
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.status.setText(f"Checked {done} of {plural(total, 'release')}")

    def _found(self, candidates: list[Candidate], task) -> None:
        for candidate in candidates:
            release = candidate.release
            front = "front" not in candidate.cover_type.lower()
            tile = Tile((front, -release.confidence, release.date or "9999", candidate.image_url),
                        (f"{candidate.cover_type}, {release.confidence}% match",
                         release.summary() or "No release details"), candidate=candidate)
            self.online.art.add(tile)
            self._load_thumb(tile, task)
        self._show_grid()

    def _load_thumb(self, tile: Tile, task=None) -> None:
        tile.failed = False

        def load(_):
            data, tile_digest = self.context.search.thumbnail(tile.candidate.thumb_url, task and task.cancelled)
            return to_qimage(data, 400), tile_digest

        def show(result):
            if self.online.art.place(tile) < 0:
                return
            image, tile.digest = result
            twin = self.by_digest.get(tile.digest)
            if twin and twin is not tile:
                # The same picture on another release: keep the better match and mention the other.
                keep, drop = (twin, tile) if twin.order <= tile.order or self.online.tile() is twin else (tile, twin)
                keep.candidate.also_on += [drop.candidate.release, *drop.candidate.also_on]
                self.online.art.remove(drop)
                self.by_digest[tile.digest] = keep
                if drop is tile:
                    return
            self.by_digest[tile.digest] = tile
            tile.pixmap = QPixmap.fromImage(image)
            self.online.art.changed(tile)

        self.tasks.start(load, show, lambda _: self._tile_failed(self.online, tile), pool="images")

    def _load_tile(self, grid: ArtworkGrid, tile: Tile, load) -> None:
        def show(image: QImage):
            if grid.art.place(tile) >= 0:
                tile.pixmap = QPixmap.fromImage(image)
                grid.art.changed(tile)

        self.tasks.start(lambda task: to_qimage(load(task), 400), show, lambda _: self._tile_failed(grid, tile),
                         pool="local")

    @staticmethod
    def _tile_failed(grid: ArtworkGrid, tile: Tile) -> None:
        if grid.art.place(tile) >= 0:
            tile.failed = True
            grid.art.changed(tile)

    def _retry_thumb(self, index) -> None:
        tile = self.online.art.tiles[index.row()] if index.row() < len(self.online.art.tiles) else None
        if tile and tile.failed:
            self._load_thumb(tile)
            self.online.art.changed(tile)

    def _finished(self, result: SearchResult) -> None:
        self.search_task = None
        self.next_offset = result.next_offset
        text = f"{plural(result.images, 'image')} on {plural(result.releases, 'release')}"
        if result.total > result.releases:
            text += f" of {result.total:,}"
        if not result.exact and result.releases:
            text = "No exact title match, showing similar. " + text
        self.status.setText(text)
        self._search_state()
        if result.failed:
            self.status.setText(f"{text}. {plural(result.failed, 'release')} could not be checked")
            self.retry_button.show()
        if not self.online.art.tiles:
            self._show_grid(nothing=True)

    def _search_failed(self, error: Exception) -> None:
        self.search_task = None
        self.status.clear()
        self._search_state()
        self.retry_button.show()
        self._show_grid(problem=str(error))

    def _show_grid(self, nothing: bool = False, problem: str = "") -> None:
        grid = self.online if self.tabs.currentIndex() == ONLINE else self.saved
        online = grid is self.online
        self.more_button.setVisible(online and self.next_offset is not None and self.search_task is None)
        if grid.art.tiles:
            self.grids.setCurrentWidget(grid)
        else:
            if not self.album:
                texts = "Choose an album", "Then search online for its covers, or bring your own."
            elif not online:
                texts = "Nothing saved yet", "Covers you download or import for this album are kept here."
            elif self.search_task:
                texts = "Searching", "Covers appear here as each release is checked."
            elif problem:
                texts = "The search did not finish", problem
            elif nothing:
                texts = "No covers found", ("Try fewer or different keywords, or import an image of your own. "
                                            "You can drop one anywhere on this page.")
            else:
                texts = "Ready to search", "Search online for this album, or drop an image here."
            self.empty.heading.setText(texts[0])
            self.empty.text.setText(texts[1])
            self.grids.setCurrentWidget(self.empty)
        self._show_choice()

    # The chosen image -----------------------------------------------------
    def _tile(self) -> Tile | None:
        return (self.online if self.tabs.currentIndex() == ONLINE else self.saved).tile()

    def _show_choice(self) -> None:
        tile = self._tile()
        self.choice.setVisible(tile is not None)
        if not tile:
            return
        item = tile.item
        self.download_button.setVisible(item is None)
        self.adjust_button.setVisible(item is not None)
        self.favorite_button.setText("Remove favorite" if item and item["favorite"] else "Favorite")
        self.use_button.setEnabled(not tile.current)
        self.use_button.setText("In use" if tile.current else "Use this cover")
        if item:
            self.choice_text.setText(item["source"])
            facts = [f"{item['width']} × {item['height']} {item['format']}", format_size(item["bytes"]),
                     item["cover_type"] if item["kind"] == "online" else "", item["release_info"],
                     "Added " + time.strftime("%d %b %Y", time.localtime(item["added_at"]))]
        else:
            candidate, release = tile.candidate, tile.candidate.release
            self.choice_text.setText(f"{release.artist}: {release.title}")
            known = tile.details
            if known is None:
                size = "Checking size"
                self._load_details(tile)
            elif known.get("width"):
                size = f"{known['width']} × {known['height']} {known['format']}"
                size += f", {format_size(known['bytes'])}" if known.get("bytes") else ""
            else:
                size = "Size shown after download"
            facts = [size, candidate.cover_type, release.summary(), release.label, candidate.comment, candidate.source]
        text = ", ".join(f for f in facts if f)
        size = item or tile.details or {}
        current = next((t.item for t in self.saved.art.tiles if t.current), None)
        if current and not tile.current and size.get("width") and \
                min(size["width"], size["height"]) < min(current["width"], current["height"]):
            text = f"Smaller than your current cover ({current['width']} × {current['height']}). {text}"
        self.choice_facts.setText(text)

    def _load_details(self, tile: Tile) -> None:
        tile.details = {}

        def show(found: dict):
            tile.details = found
            if self._tile() is tile:
                self._show_choice()

        self.tasks.start(lambda task: self.context.search.details(tile.candidate, task.cancelled), show,
                         lambda _: show({}))
        self.choice_facts.setText("Checking size")

    def _preview(self, tile: Tile | None) -> None:
        if not tile:
            return
        if tile.item:
            heading, load = tile.item["source"], lambda _: self.context.artwork.data(tile.item)
            facts = tile.lines[1]
        else:
            heading = f"{tile.candidate.release.artist}: {tile.candidate.release.title}"
            facts = f"{tile.lines[0]}, {tile.lines[1]}"
            load = lambda task: self.context.search.thumbnail(tile.candidate.preview_url, task.cancelled)[0]
        PreviewDialog(self, self.context, heading, facts, load,
                      None if tile.current else lambda: self._use(tile)).open()

    def _save(self, tile: Tile, then) -> None:
        """Make sure the full image is stored locally, then continue with its saved row."""
        if tile.item:
            then(tile.item)
            return
        album_id = self.album["id"]
        self.choice.setEnabled(False)

        def progress(done, total):
            self.choice_facts.setText(f"Downloading {format_size(done)}" + (f" of {format_size(total)}" if total else ""))

        def saved(item):
            self.choice.setEnabled(True)
            then(item)

        def failed(error):
            self.choice.setEnabled(True)
            self._show_choice()
            self._warn(error)

        self.tasks.start(lambda task: self.context.artwork.download(
            album_id, tile.candidate, task.cancelled, lambda *step: task.post(progress, *step)), saved, failed)

    def _download(self) -> None:
        def done(item):
            self.context.message.emit(f"Downloaded {item['width']} × {item['height']} {item['format']}")
            if self._is(item["album_id"]):
                self._load_saved()
        self._save(self._tile(), done)

    def _favorite(self) -> None:
        def done(item):
            self.context.artwork.set_favorite(item["id"], not item["favorite"])
            self.context.message.emit("Removed from favorites" if item["favorite"] else "Added to favorites")
            if self._is(item["album_id"]):
                self._load_saved(item["id"])
        self._save(self._tile(), done)

    def _use(self, tile: Tile | None = None) -> None:
        def done(item):
            self.context.artwork.select(item["album_id"], item["id"])
            self.context.message.emit("Cover chosen. Your music files have not been changed.")
            self.context.artwork_changed.emit(item["album_id"])
        tile = tile or self._tile()
        if tile:
            self._save(tile, done)

    def _adjust(self) -> None:
        item = self._tile().item

        def save(change):
            self.tasks.start(lambda _: self.context.artwork.save_adjusted(item, change), self._imported, self._warn)

        self.tasks.start(lambda _: to_qimage(self.context.artwork.data(item), 1600),
                         lambda image: AdjustDialog(self, item, image, save).open(), self._warn)

    # Bringing your own images ---------------------------------------------
    def _import(self, work) -> None:
        if not self.album:
            self.context.message.emit("Choose an album first")
            return
        album_id = self.album["id"]
        self.tasks.start(lambda task: work(album_id, task), self._imported, self._warn)

    def _imported(self, item: dict) -> None:
        self.context.message.emit(f"Saved {item['width']} × {item['height']} {item['format']}")
        if self._is(item["album_id"]):
            self.tabs.setCurrentIndex(SAVED)
            self._load_saved(item["id"])

    def import_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import artwork", str(Path.home() / "Pictures"), IMAGE_FILTER)
        for path in paths:
            self._import(lambda album, _, p=path: self.context.artwork.import_file(album, p))

    def import_url(self) -> None:
        url, accepted = QInputDialog.getText(self, "Import from the web", "Address of the image itself:")
        if accepted and url.strip():
            self._import(lambda album, task: self.context.artwork.import_url(album, url, task.cancelled))

    def paste(self) -> None:
        if not self._take(QGuiApplication.clipboard().mimeData()):
            self.context.message.emit("There is no image on the clipboard")

    def _take(self, mime) -> bool:
        """Import whatever image a paste or drop carries: files first, then pixels, then a link."""
        files = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        links = [u.toString() for u in mime.urls() if u.scheme() in ("http", "https")]
        if files:
            for path in files:
                self._import(lambda album, _, p=path: self.context.artwork.import_file(album, p))
        elif mime.hasImage():
            image = QImage(mime.imageData())
            if image.isNull():
                return False
            self._import(lambda album, _: self.context.artwork.import_bytes(album, png_bytes(image), "Pasted image"))
        elif links:
            self._import(lambda album, task: self.context.artwork.import_url(album, links[0], task.cancelled))
        else:
            return False
        return True

    def dragEnterEvent(self, event):
        if self.album and (event.mimeData().hasUrls() or event.mimeData().hasImage()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self._take(event.mimeData()):
            event.acceptProposedAction()

    # Applying and restoring -------------------------------------------------
    def apply(self) -> None:
        item = next((i for i in self.context.artwork.items(self.album["id"])
                     if i["id"] == self.album["selected_id"]), None)
        if item:
            ApplyDialog(self, self.context, self.album, item).open()

    def restore(self) -> None:
        album_id, changed = self.album["id"], artwork_apply.restorable(self.context.db, self.album["id"])
        text = "CATALOG will show the cover this album came with. Your saved alternatives stay available."
        if changed:
            text += (f"\n\n{plural(len(changed), 'music file')} will also be put back from backup, exactly as before "
                     "CATALOG changed them. Any file edited by another program since then is left alone.")
        if QMessageBox.question(self, "Restore original", text + "\n\nContinue?") != QMessageBox.StandardButton.Yes:
            return
        self.restore_button.setEnabled(False)

        def done(report):
            if not report.failed:
                self.context.artwork.select(album_id, None)
            if changed:
                show_report(self, report, "restored", "Restored")
            else:
                self.context.message.emit("Original cover restored")
            self.context.artwork_changed.emit(album_id)

        self.context.files_changing()
        self.tasks.start(lambda task: artwork_apply.restore(self.context.db, album_id, task.cancelled), done,
                         self._warn, critical=True)

    def _warn(self, error: Exception) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, "Artwork", str(error), parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()
