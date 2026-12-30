"""A button that opens a list where several things can be ticked, with a search box when the list is long."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QLineEdit, QListWidget, QListWidgetItem, QPushButton

from ui import theme
from ui.widgets.common import button, column, row
from utils.text import normalize

KEY = Qt.ItemDataRole.UserRole


class Choice(QPushButton):
    changed = Signal()

    def __init__(self, name: str, names: dict[str, str] | None = None):
        super().__init__(name)
        self.name, self.names = name, names or {}
        self.options: list[tuple[str, int]] = []
        self.chosen: set[str] = set()
        self.setObjectName("filter")
        self.setCheckable(True)                # looks chosen while the filter is in use
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._open)
        self._label()

    def set_options(self, options: list[tuple[str, int]]) -> None:
        self.options = options
        self.chosen &= {key for key, _ in options}
        self._label()

    def clear(self) -> None:
        self.chosen = set()
        self._label()

    def _text(self, key: str) -> str:
        return self.names.get(key, key)

    def _label(self) -> None:
        if len(self.chosen) == 1:
            self.setText(self._text(next(iter(self.chosen))))
        else:
            self.setText(f"{self.name}: {len(self.chosen)}" if self.chosen else self.name)
        self.setChecked(bool(self.chosen))

    def _open(self) -> None:
        self.setChecked(bool(self.chosen))
        box = QFrame(self, Qt.WindowType.Popup)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setObjectName("popup")
        theme.paint(box)
        layout = column(box, (8, 8, 8, 8), 6)
        listing = QListWidget()
        listing.setObjectName("picks")
        find = QLineEdit()
        find.setPlaceholderText(f"Find in {self.name.lower()}")
        layout.addWidget(find)
        find.setVisible(len(self.options) > 12)

        def fill(text=""):
            listing.blockSignals(True)
            listing.clear()
            wanted = normalize(text)
            for key, count in sorted(self.options, key=lambda o: o[0] not in self.chosen) if len(self.options) > 12 else self.options:
                if wanted in normalize(self._text(key)):
                    item = QListWidgetItem(f"{self._text(key)}  ({count:,})")
                    item.setData(KEY, key)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if key in self.chosen else Qt.CheckState.Unchecked)
                    listing.addItem(item)
            listing.blockSignals(False)

        def ticked(item):
            on = item.checkState() == Qt.CheckState.Checked
            (self.chosen.add if on else self.chosen.discard)(item.data(KEY))
            self._label()
            self.changed.emit()

        def flip(item):                      # a click on the words counts too, not only on the box
            item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)

        listing.itemChanged.connect(ticked)
        listing.itemActivated.connect(flip)
        pressed = {}
        listing.itemPressed.connect(lambda item: pressed.update(state=item.checkState()))
        listing.itemClicked.connect(lambda item: item.checkState() == pressed.get("state") and flip(item))
        find.textChanged.connect(fill)
        fill()
        layout.addWidget(listing)
        layout.addLayout(row(button("Clear", lambda: (self.clear(), fill(find.text()), self.changed.emit()), "flat"), None,
                             button("Done", box.close, "flat")))
        rows = min(12, max(3, len(self.options)))
        listing.setFixedSize(QSize(270, rows * 31 + 6))
        box.adjustSize()
        spot, screen = self.mapToGlobal(QPoint(0, self.height() + 4)), self.screen().availableGeometry()
        box.move(min(spot.x(), screen.right() - box.width()), min(spot.y(), screen.bottom() - box.height()))
        box.show()
        (find if find.isVisible() else listing).setFocus()
