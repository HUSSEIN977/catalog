"""One setting on a line: what it is on the left, its choices as buttons on the right."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QButtonGroup, QColorDialog, QPushButton, QWidget

from ui.widgets.common import button, column, label, row

ON_OFF = (("On", "1"), ("Off", "0"))
COLORS = (("Pink", "#ff6896"), ("Red", "#e5484d"), ("Orange", "#f2873c"), ("Gold", "#e3b341"), ("Green", "#46a86b"),
          ("Teal", "#2fa7a7"), ("Blue", "#4a7df0"), ("Purple", "#9466e8"), ("Grey", "#9a9a9a"))


def line(name: str, about: str, *side) -> QWidget:
    """A name, an explanation, and whatever belongs on the right."""
    holder, words = QWidget(), column(margins=(0, 0, 0, 0), spacing=3)
    words.addWidget(label(name, size=15))
    if about:
        words.addWidget(label(about, "muted", wrap=True))
    layout = row(spacing=28)
    layout.setContentsMargins(0, 8, 0, 8)
    layout.addLayout(words, 1)
    layout.addLayout(row(*side, spacing=6))
    holder.setLayout(layout)
    return holder


class Option(QWidget):
    """A setting with a few choices. A click saves it and puts it to work at once."""

    def __init__(self, context, key: str, name: str, about: str, choices):
        super().__init__()
        self.context, self.key, self.buttons = context, key, {}
        group = QButtonGroup(self)
        for text, value in choices:
            item = self.buttons[value] = button(text, lambda v=value: self._choose(v), "filter")
            item.setCheckable(True)
            item.setAccessibleName(f"{name}: {text}")
            group.addButton(item)
        column(self, (0, 0, 0, 0), 0).addWidget(line(name, about, *self.buttons.values()))
        self.show_choice()

    def show_choice(self) -> None:
        value = self.context.db.setting(self.key)
        self.buttons.get(value, next(iter(self.buttons.values()))).setChecked(True)

    def _choose(self, value: str) -> None:
        if value != self.context.db.setting(self.key):
            self.context.change(self.key, value)


class ColorOption(QWidget):
    """Follow the covers, or stay one colour."""

    def __init__(self, context):
        super().__init__()
        self.context, self.swatches, group = context, {}, QButtonGroup(self)
        self.follow = button("Follow the cover", lambda: self._choose(""), "filter")
        self.own = button("Other colour", self._ask, "filter")
        for item in (self.follow, self.own):
            item.setCheckable(True)
            group.addButton(item)
        for name, color in COLORS:
            item = self.swatches[color] = QPushButton()
            item.setCheckable(True)
            item.setToolTip(name)
            item.setAccessibleName(f"Colour: {name}")
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            item.setFixedSize(30, 30)
            item.setStyleSheet(f"QPushButton {{ background:{color}; border:3px solid rgba(0,0,0,90); border-radius:15px; padding:0; }}"
                               "QPushButton:hover, QPushButton:focus { border-color:rgba(255,255,255,150); }"
                               "QPushButton:checked { border-color:#ffffff; }")
            item.clicked.connect(lambda _=False, c=color: self._choose(c))
            group.addButton(item)
        layout = column(self, (0, 0, 0, 0), 0)
        layout.addWidget(line("Colours", "Take the light and the accents from the chosen album, or always keep one colour.", self.follow))
        layout.addLayout(row(*self.swatches.values(), self.own, None, spacing=8))
        layout.addSpacing(8)
        self.show_choice()

    def show_choice(self) -> None:
        now = self.context.db.setting("look_color")
        (self.follow if not now else self.swatches.get(now, self.own)).setChecked(True)

    def _choose(self, color: str) -> None:
        self.context.change("look_color", color)
        self.show_choice()

    def _ask(self) -> None:
        color = QColorDialog.getColor(QColor(self.context.db.setting("look_color") or COLORS[0][1]), self.window(), "Choose a colour")
        if color.isValid():
            self._choose(color.name())
        else:
            self.show_choice()
