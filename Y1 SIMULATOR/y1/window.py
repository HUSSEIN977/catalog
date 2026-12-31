"""The player on the left, and beside it what is on its card."""
from __future__ import annotations

import json
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from y1 import rockbox, sources
from y1.device import COLORS, Device
from y1.rockbox import Card, File
from y1.screens import System

DEFAULTS = {"source": "catalog", "folder": "", "order": "", "volume": 60, "shuffle": False, "repeat": "Off", "show": "Supported",
            "theme": "Light", "case": "Blue", "alone": False}
STYLE = """
QWidget { background: #0b0a0c; color: #f6eef2; font-family: "Century Gothic"; font-size: 15px; }
QLabel#title { font-size: 21px; font-weight: 700; }
QLabel#head { font-size: 16px; font-weight: 700; }
QLabel#quiet { color: #b9aab2; }
QComboBox, QPushButton { background: #1d191d; border: 1px solid #51444c; border-radius: 9px; padding: 8px 12px; }
QComboBox:hover, QPushButton:hover, QComboBox:focus, QPushButton:focus { border-color: #ff8fbe; }
QComboBox::drop-down { border: 0; width: 26px; }
QComboBox QAbstractItemView { background: #1d191d; selection-background-color: #ff8fbe; selection-color: #1a0610; }
QScrollArea { border: 0; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: #51444c; border-radius: 5px; min-height: 40px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def facts(card: Card) -> list[str]:
    """Things that will look different on the player from what you may expect."""
    songs, found = card.songs, []
    count = len(songs)
    if not count:
        return ["There is no music here."]
    beside = sum(rockbox.suffix(f.name) in rockbox.LYRICS + rockbox.PICTURES for f in card.by_path.values())
    if beside:
        found.append(f"{beside:,} lyrics and cover files show up in Files between your songs, so a song with lyrics seems to be there twice. "
                     "On the player, Settings, General Settings, Show Files, Music hides them.")
    lone = sum(not (s.tags or {}).get("album_artist") for s in songs)
    if lone:
        found.append(f"{lone:,} songs have no album artist. In Database, Album Artist they are all under <Untagged>. Use Artist instead, or let CATALOG correct the tags when it copies.")
    numbered = sum((s.tags or {}).get("track_no") is not None for s in songs)
    if numbered:
        found.append(f"{numbered:,} songs carry a track number. Database puts it in front of the title and sorts by it.")
    words = sum(rockbox.lyrics_file(card, s) is None for s in songs)
    if words:
        found.append(f"{words:,} songs have no lyrics file for the lyrics screen.")
    big = [f for f in _folders(card.root) if len(f.files) + len(f.folders) > rockbox.MOST_FILES]
    if big:
        found.append(f"{len(big):,} folders hold more than {rockbox.MOST_FILES:,} files. Rockbox shows no more than that.")
    return found


def _folders(folder):
    yield folder
    for inner in folder.folders.values():
        yield from _folders(inner)


class Bridge(QObject):
    done = Signal(int, object)
    failed = Signal(int, str)
    moved = Signal(int, int, int)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Y1 Simulator")
        self.setStyleSheet(STYLE)
        self.resize(1040, 880)
        self.options = DEFAULTS | self._saved()
        if self.options["case"] not in COLORS:
            self.options["case"] = "Blue"
        self.system, self.device = System(self.options), None
        self.device = Device(self.system)
        self.job, self.cancel, self.thread = 0, threading.Event(), None
        self.bridge = Bridge()
        self.bridge.done.connect(self._loaded)
        self.bridge.failed.connect(self._failed)
        self.bridge.moved.connect(self._moved)

        side = QWidget()
        panel = QVBoxLayout(side)
        panel.setContentsMargins(0, 0, 14, 0)
        panel.setSpacing(9)
        panel.addWidget(self._label("What is on the player", "title"))
        self.source = QComboBox()
        self.source.addItem("My library, as CATALOG would send it", "catalog")
        self.source.addItem("A real folder or memory card", "folder")
        self.source.setCurrentIndex(self.source.findData(self.options["source"]))
        self.source.activated.connect(self._source_changed)
        panel.addWidget(self.source)
        self.order = QComboBox()
        for template, name in sources.ORDERS.items():
            self.order.addItem(name, template)
        self.order.setCurrentIndex(max(0, self.order.findData(self.options["order"])))
        self.order.activated.connect(self._order_changed)
        self.order_name = self._label("Folder order")
        panel.addWidget(self.order_name)
        panel.addWidget(self.order)
        self.choose = QPushButton("Choose folder")
        self.choose.clicked.connect(self._choose)
        panel.addWidget(self.choose)
        self.again = QPushButton("Read again")
        self.again.setToolTip("After you changed something in CATALOG")
        self.again.clicked.connect(self.load)
        panel.addWidget(self.again)
        self.count = self._label("", "quiet")
        panel.addWidget(self.count)
        panel.addSpacing(10)
        self.here_name, self.here = self._label("Selected on the player", "head"), self._label("", "quiet")
        panel.addWidget(self.here_name)
        panel.addWidget(self.here)
        panel.addSpacing(10)
        panel.addWidget(self._label("Good to know", "head"))
        self.notes = self._label("", "quiet")
        panel.addWidget(self.notes)
        panel.addSpacing(10)
        panel.addWidget(self._label("Buttons", "head"))
        panel.addWidget(self._label("Turn the wheel: drag around it, scroll the mouse, or press Up and Down.\n"
                                    "Middle: Enter. While a song plays it shows the lyrics. Hold it to turn the screen off.\nTop: Esc, goes back.\n"
                                    "Bottom: Space, plays and pauses. Hold it to stop.\nSides: Left and Right. Hold them to wind.", "quiet"))
        panel.addWidget(self._label("Case colour"))
        self.case = QComboBox()
        self.case.addItems(COLORS)
        self.case.setCurrentText(self.options["case"])
        self.case.activated.connect(self._case_changed)
        panel.addWidget(self.case)
        panel.addStretch()
        for name, box in (("Music source", self.source), ("Folder order", self.order), ("Case colour", self.case)):
            box.setAccessibleName(name)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(side)
        scroll.setFixedWidth(400)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 18, 14, 18)
        layout.setSpacing(24)
        left = QVBoxLayout()
        left.addWidget(self.device, 1)
        self.alone = QPushButton("Show only the player")
        self.alone.clicked.connect(lambda: self._alone(not self.options["alone"]))
        left.addWidget(self.alone, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addLayout(left, 1)
        layout.addWidget(scroll)
        self.panel = scroll
        self.system.changed.connect(self._describe)
        self._shown = None
        self._fit()
        self._alone(self.options["alone"])

    @staticmethod
    def _label(text: str, name: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    # The card ---------------------------------------------------------------------------------
    def load(self) -> None:
        """Read the card in the background. A newer request replaces an older one."""
        self.cancel.set()
        self.cancel, self.job = threading.Event(), self.job + 1
        job, cancel, options = self.job, self.cancel, dict(self.options)
        self.system.player.stop()
        self.system.busy = "Reading your music"
        self.system.changed.emit()
        self.count.setText("")
        self.notes.setText("")

        def work():
            try:
                move = lambda done, total: self.bridge.moved.emit(job, done, total)
                card = (sources.from_catalog(options["order"], cancel, move) if options["source"] == "catalog"
                        else sources.from_folder(options["folder"], cancel, move))
                self.bridge.done.emit(job, card)
            except sources.Stopped:
                pass
            except Exception as error:
                self.bridge.failed.emit(job, str(error))

        before = self.thread

        def in_turn():
            if before:
                before.join()                        # both use the same private copy of the catalog
            if not cancel.is_set():
                work()

        self.thread = threading.Thread(target=in_turn, daemon=True)
        self.thread.start()

    def _moved(self, job: int, done: int, total: int) -> None:
        if job == self.job:
            self.system.busy = f"Reading your music\n{done:,} of {total:,}"

    def _loaded(self, job: int, card: Card) -> None:
        if job != self.job:
            return
        self.system.load(card)
        size = sum((s.tags or {}).get("size") or 0 for s in card.songs) / 1e9
        self.count.setText(f"{len(card.songs):,} songs, {size:.1f} GB. Nothing was copied or changed.")
        self.notes.setText("\n\n".join(facts(card)))
        self.device.setFocus()

    def _failed(self, job: int, text: str) -> None:
        if job == self.job:
            self.system.load(Card())
            self.count.setText(text)

    def _describe(self) -> None:
        if self.system.busy:
            thing = None
        else:
            thing = self.system.screen.about()
        song = self.system.player.song
        key = (thing and thing.path, song and song.path)
        if key == self._shown:
            return
        self._shown = key
        if thing is None:
            self.here.setText("Open Files or Database to see where a song is.")
            return
        text = thing.path or "/"
        if isinstance(thing, File) and thing.tags is not None:
            found = rockbox.lyrics_file(self.system.card, thing)
            text += f"\n\nLyrics: {found.path if found else 'none'}"
            if thing is song:
                text += f"\nCover: {self.system.cover_from(thing)}"
            text += f"\n\nOn this computer: {thing.source}"
        self.here.setText(text.replace("/", "/\u200b").replace("\\", "\\\u200b"))

    # Choices --------------------------------------------------------------------------------------
    def _fit(self) -> None:
        real = self.options["source"] == "folder"
        self.order.setVisible(not real)
        self.order_name.setVisible(not real)
        self.choose.setVisible(real)
        self.choose.setText(f"Folder: {self.options['folder']}" if self.options["folder"] else "Choose folder")

    def _alone(self, on: bool) -> None:
        self.options["alone"] = on
        self.panel.setVisible(not on)
        self.alone.setText("Show folders and notes" if on else "Show only the player")
        self.device.setFocus()

    def _source_changed(self) -> None:
        wanted = self.source.currentData()
        if wanted == self.options["source"]:
            return
        if wanted == "folder" and not self.options["folder"]:
            self._choose()
            if not self.options["folder"]:
                self.source.setCurrentIndex(self.source.findData(self.options["source"]))
            return
        self.options["source"] = wanted
        self._fit()
        self.load()

    def _choose(self) -> None:
        start = self.options["folder"] or str(sources.PROJECT)
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder or memory card with your music", start)
        if folder:
            self.options.update(source="folder", folder=folder)
            self._fit()
            self.load()

    def _order_changed(self) -> None:
        self.options["order"] = self.order.currentData()
        self.load()

    def _case_changed(self) -> None:
        self.options["case"] = self.case.currentText()
        self.device.update()

    # Remembering ------------------------------------------------------------------------------------
    @staticmethod
    def _saved() -> dict:
        try:
            saved = json.loads((sources.DATA / "settings.json").read_text("utf-8"))
            return {k: v for k, v in saved.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])}
        except (OSError, ValueError, AttributeError):
            return {}

    def closeEvent(self, event) -> None:
        self.cancel.set()
        self.system.player.close()
        sources.DATA.mkdir(parents=True, exist_ok=True)
        (sources.DATA / "settings.json").write_text(json.dumps(self.options, indent=1), "utf-8")
        super().closeEvent(event)
