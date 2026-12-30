from __future__ import annotations

import json

from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog,
                               QListWidget, QListWidgetItem, QWidget)
from PySide6.QtGui import QColor

import config
from services import albums, shelf, vinyl
from services.metadata_tools import Change
from ui.review_dialog import ReviewDialog
from ui.shelf_page import AlbumBand
from ui import theme
from ui.album_actions import delete_albums, merge_chosen
from ui.bulk_merge import merge_many
from ui.context import Context
from ui.widgets.album_grid import AlbumGrid
from ui.widgets.choice import Choice
from ui.widgets.common import button, column, label, row, title
from utils.text import plural


class AlbumsPage(QWidget):
    def __init__(self, context: Context):
        super().__init__()
        self.context = context
        layout = column(self)
        self.count, self.grid = label("", "muted"), AlbumGrid(context)
        self.toggle = button("", self._toggle)
        self.pick = button("Select", self._pick, "filter", "Click several covers, then merge or delete them together. Ctrl and Shift work too.")
        self.pick.setCheckable(True)
        self.merge = button("", lambda: merge_chosen(context, self, self.grid.chosen_albums()), "primary")
        self.remove = button("", lambda: delete_albums(context, self, self.grid.chosen_albums()))
        self.editions = button("Merge editions", lambda: merge_many(context, self), tip="Find albums that are there in several editions")
        layout.addLayout(row(title("Vinyl grid"), None, self.count, self.merge, self.remove, self.pick, self.editions, self.toggle, spacing=10))
        self.found = []
        self.filters = {key: Choice(name, shelf.NEEDS if key == "needs" else None)
                        for key, name in (("language", "Language"), ("vinyl_genre", "Genre"),
                                          ("moods", "Mood"), ("decade", "Decade"), ("needs", "Condition"))}
        for item in self.filters.values():
            item.changed.connect(self._apply_filters)
        self.group = button("Group by genre", self._group, "filter",
                            "Put records together by genre and color. No genre selection needed.")
        self.group.setCheckable(True)
        self.group.setChecked(context.db.setting("vinyl_group_by_genre") == "1")
        layout.addLayout(row(self.group, *self.filters.values(), button("Clear filters", self._clear_filters), None))
        self.order_button = button("Genre order", self._order, "filter")
        self.import_button = button("Match CSV genres", self._import_csv, "filter")
        self.write_genres = button("Review genre tags", self._review_genres, "filter")
        self.write_genres.setEnabled(bool(vinyl.csv_genres(context.db)))
        layout.addLayout(row(None, self.order_button, self.import_button, self.write_genres))
        layout.addWidget(self.grid, 1)
        self.detail = AlbumBand(context, self.close_album)
        self.detail.setFixedHeight(self.detail.sizeHint().height())
        layout.addWidget(self.detail)
        self.detail.hide()
        self.grid.chosen.connect(self.open_album)
        self.grid.selectionModel().selectionChanged.connect(lambda *_: self._chosen())
        self.grid.albums.modelReset.connect(self._chosen)
        self._chosen()
        self._view(context.db.setting("album_view") != "list")
        context.library_changed.connect(self.refresh)
        context.recounted.connect(self.refresh)
        context.changed_setting.connect(lambda key: key in ("vinyl_colors", "vinyl_csv_genres") and self.refresh())
        context.artwork_changed.connect(lambda _: self.refresh())
        self.refresh()

    def _pick(self) -> None:
        self.grid.pick(self.pick.isChecked())
        self._chosen()

    def _chosen(self) -> None:
        count = len(self.grid.chosen_albums())
        several = count > 1 or self.grid.picking
        self.merge.setVisible(several)
        self.remove.setVisible(several)
        self.merge.setEnabled(count > 1)
        self.remove.setEnabled(count > 0)
        self.merge.setText(f"Merge {count:,} albums" if count > 1 else "Merge albums")
        self.remove.setText(f"Delete {plural(count, 'album')}" if count else "Delete")

    def _view(self, grid: bool) -> None:
        self.grid.show_as_grid(grid)
        self.toggle.setText("Show as list" if grid else "Show as vinyl")
        self.toggle.setIcon(theme.icon("library" if grid else "grid"))

    def _toggle(self) -> None:
        self._view(not self.grid.as_grid)
        self.context.db.set_setting("album_view", "grid" if self.grid.as_grid else "list")

    def refresh(self) -> None:
        self.context.tasks.start(lambda _: shelf.facts(self.context.db), self._show)

    def _show(self, found: list[dict]) -> None:
        self.found = found
        if self.detail.album:
            opened = next((a for a in found if a["id"] == self.detail.album["id"]), None)
            if opened:
                self.detail.show_album(opened)
            else:
                self.close_album()
        for key, choice in self.filters.items():
            choice.set_options(shelf.options(found, key))
        self._apply_filters()

    def _group(self):
        self.context.db.set_setting("vinyl_group_by_genre", "1" if self.group.isChecked() else "0")
        self._apply_filters()
        self.grid.verticalScrollBar().setValue(0)

    def _clear_filters(self):
        for choice in self.filters.values():
            choice.clear()
        self._apply_filters()

    def _apply_filters(self):
        place = self.grid.verticalScrollBar().value()
        chosen = {key: choice.chosen for key, choice in self.filters.items()}
        shown = [album for album in self.found if shelf.matches(album, chosen)]
        if self.group.isChecked():
            names = {album["vinyl_genre"] for album in shown}
            order = {name: index for index, name in enumerate(vinyl.genre_order(self.context.db, names))}
            shown.sort(key=lambda album: order[album["vinyl_genre"]])
        self.grid.albums.set_albums(shown)
        self.grid.verticalScrollBar().setValue(place)
        self._count()

    def _count(self) -> None:
        self.count.setText(plural(len(self.grid.albums.shown), "record"))

    def search(self, text: str) -> None:
        self.grid.albums.filter(text)
        self._count()



    def open_album(self, album_id):
        album = next((item for item in self.found if item["id"] == album_id), None)
        if album is not None:
            current = self.grid.verticalScrollBar().value()
            self.detail.show_album(album)
            self.detail.show()
            self.grid.verticalScrollBar().setValue(current)

    def close_album(self):
        self.detail.hide()
        self.detail.album = None
        self.grid.setFocus()

    def _order(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Genre order")
        layout = column(dialog)
        layout.addWidget(label("The top genre appears first. Drag genres or use Move up and Move down.", wrap=True))
        listing = QListWidget()
        listing.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        colors = vinyl.palette(self.context.db)
        for name in vinyl.genre_order(self.context.db, colors.keys()):
            item = QListWidgetItem(name, listing)
            item.setForeground(QColor(colors[name]))
        listing.setCurrentRow(0)
        layout.addWidget(listing)

        def move(step):
            index = listing.currentRow()
            target = index + step
            if index >= 0 and 0 <= target < listing.count():
                listing.insertItem(target, listing.takeItem(index))
                listing.setCurrentRow(target)

        layout.addLayout(row(button("Move up", lambda: move(-1)), button("Move down", lambda: move(1)), None))
        save = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        save.accepted.connect(dialog.accept)
        save.rejected.connect(dialog.reject)
        layout.addWidget(save)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.context.db.set_setting("vinyl_genre_order", json.dumps([listing.item(i).text() for i in range(listing.count())]))
            self.group.setChecked(True)
            self._group()

    def _import_csv(self):
        db = self.context.db
        path, _ = QFileDialog.getOpenFileName(
            self, "Match CSV genres", db.setting("vinyl_csv_path") or db.setting("spotify_file") or str(config.HOME.parent),
            "CSV files (*.csv *.txt)")
        if not path:
            return
        self.import_button.setEnabled(False)

        def done(found):
            self.import_button.setEnabled(True)
            if found:
                db.set_setting("vinyl_csv_path", path)
                self.context.change("vinyl_csv_genres", json.dumps(found))
                self.write_genres.setEnabled(True)
                self.context.message.emit(f"Matched genres for {plural(len(found), 'song')}")
            elif found is not None:
                self.context.message.emit("No songs with genres matched this CSV")

        def failed(error):
            self.import_button.setEnabled(True)
            self.context.message.emit(str(error))

        self.context.tasks.start(lambda task: vinyl.match_csv(db, path, task.cancelled), done, failed, keep_result=True)

    def _review_genres(self):
        db = self.context.db
        genres = vinyl.csv_genres(db)
        changes = [Change(track, "genre", genres[str(track["id"])], "CSV genres")
                   for track in albums.tracks(db)
                   if str(track["id"]) in genres and genres[str(track["id"])] != track["genre"]]
        if changes:
            ReviewDialog(self, self.context, changes, "Review CSV genre tags", "Genres from CSV").open()
        else:
            self.context.message.emit("The matched songs already have these genre tags")
