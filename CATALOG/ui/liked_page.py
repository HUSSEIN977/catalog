from PySide6.QtWidgets import QWidget

from services import albums
from ui.library import TrackTable
from ui.widgets.common import button, column, label, row, title
from utils.text import plural


class LikedPage(QWidget):
    def __init__(self, context):
        super().__init__()
        self.context = context
        self.table = TrackTable(context, hearts=True)
        for index in range(self.table.tracks.columnCount()):
            self.table.setColumnHidden(index, index not in (0, 1, 2, 8, self.table.heart_column))
        self.count = label("", "muted")
        self.play = button("Play", self.table.play, "primary")
        layout = column(self)
        layout.addLayout(row(title("Liked Songs"), self.count, None, self.play))
        layout.addWidget(self.table, 1)
        context.liked_changed.connect(self.refresh)
        context.library_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        ids = self.context.liked()
        tracks = {t["id"]: t for t in albums.tracks(self.context.db)} if ids else {}
        self.table.tracks.set_tracks([tracks[i] for i in ids if i in tracks])
        self.search(self.table.tracks.query)

    def search(self, text):
        self.table.tracks.filter(text)
        count = len(self.table.tracks.shown)
        self.count.setText(plural(count, "song"))
        self.play.setEnabled(bool(count))
