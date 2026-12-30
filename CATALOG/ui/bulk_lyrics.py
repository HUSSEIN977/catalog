"""Look for the lyrics of many songs at once: choose how many, watch it run, review what was found."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QDialog, QSpinBox

from services import lyrics_search
from ui.context import Context
from ui.widgets.common import button, column, label, row, title
from utils.text import plural

AMOUNTS = (100, 200, 500, 1000)
PER_MINUTE = 150             # measured


class BulkLyricsDialog(QDialog):
    def __init__(self, parent, context: Context, start):
        """start(songs, again) begins the search on the Lyrics page, so this window can close."""
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Find lyrics for many songs")
        self.start = start
        self.songs = songs = lyrics_search.waiting(context.db)
        self.again = not songs["new"]                    # everything was checked once: offer the ones without a result
        self.pool = songs["none"] if self.again else songs["new"]
        layout = column(self, (24, 22, 24, 20), 12)
        layout.addWidget(title("Find lyrics for many songs", 22))
        total = sum(len(s) for s in songs.values())
        facts = [f"{plural(total, 'song')} {'has' if total == 1 else 'have'} no lyrics yet."]
        if songs["new"]:
            facts.append(f"{len(songs['new']):,} have not been checked.")
        if songs["none"]:
            facts.append(f"{len(songs['none']):,} were checked and nothing was found.")
        if self.again and self.pool:
            facts.append("Every song was checked once. You can check those again, in case someone has added them since.")
        layout.addWidget(label(" ".join(facts), wrap=True))
        self.amount = QSpinBox()
        self.amount.setRange(min(1, len(self.pool)), max(1, len(self.pool)))
        self.amount.setGroupSeparatorShown(True)
        self.amount.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.amount.setFixedWidth(100)
        self.amount.setAccessibleName("How many songs")
        self.choices, group = {}, QButtonGroup(self)
        line = row()
        for number in (*(n for n in AMOUNTS if n < len(self.pool)), len(self.pool)):
            item = button(f"All {number:,}" if number == len(self.pool) else f"{number:,}",
                          lambda n=number: self.amount.setValue(n))
            item.setCheckable(True)
            group.addButton(item)
            self.choices[number] = item
            line.addWidget(item)
        group.setExclusive(False)
        line.addWidget(label("or type a number", "muted"))
        line.addWidget(self.amount)
        line.addStretch(1)
        self.time = label("", "muted", wrap=True)
        if self.pool:
            layout.addLayout(line)
            layout.addWidget(self.time)
        layout.addWidget(label("Only each song's title and artist are sent to LRCLIB. You review everything before it is saved, "
                               "and you can stop at any time without losing what was found.", "muted", wrap=True))
        layout.addSpacing(6)
        waiting = len(songs["found"])
        self.review = button(f"Review {plural(waiting, 'song')} found earlier", lambda: self._go(songs["found"], False),
                             enabled=waiting > 0)
        self.review.setVisible(waiting > 0)
        self.go = button("", lambda: self._go(self.pool[:self.amount.value()], self.again), "primary", enabled=bool(self.pool))
        layout.addLayout(row(self.review, None, button("Close", self.reject), self.go))
        self.amount.valueChanged.connect(self._changed)
        self.amount.setValue(min(100, len(self.pool)))
        self._changed(self.amount.value())
        self.go.setDefault(True)
        self.setMinimumWidth(660)

    def _changed(self, number: int) -> None:
        for amount, item in self.choices.items():
            item.setChecked(amount == number)
        self.go.setText(f"Find lyrics for {plural(number, 'song')}" if self.pool else "Nothing left to check")
        minutes = max(1, round(number / PER_MINUTE))
        self.time.setText(f"Takes about {plural(minutes, 'minute')}, longer when LRCLIB is busy. "
                          "You can keep using CATALOG meanwhile.")

    def _go(self, songs: list[dict], again: bool) -> None:
        self.start(songs, again)
        self.accept()
