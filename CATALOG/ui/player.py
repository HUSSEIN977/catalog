"""Plays songs. One player for the whole app, so two songs never sound at once."""
from __future__ import annotations

import json
import random
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import QSizePolicy, QSlider, QStyle, QStyleOptionSlider, QWidget

from services import albums
from ui import theme
from ui.widgets.common import Cover, button, column, label, row
from utils.text import display_artist, format_duration

PLAYING = QMediaPlayer.PlaybackState.PlayingState


class Player(QObject):
    changed = Signal()                     # another song, or play and pause
    moved = Signal(int)                    # milliseconds
    problem = Signal(str)

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.queue: list[dict] = []
        self.place, self.repeat, self.failures = -1, False, 0
        self.media: QMediaPlayer | None = None
        self.start_at = 0                  # where to begin once the file is open
        self.held: bool | None = None      # the file was let go of; True when it should go on by itself

    # What is happening ----------------------------------------------------------
    @property
    def track(self) -> dict | None:
        return self.queue[self.place] if 0 <= self.place < len(self.queue) else None

    @property
    def playing(self) -> bool:
        return self.media is not None and self.media.playbackState() == PLAYING

    @property
    def position(self) -> int:
        return self.start_at or (self.media.position() if self.media else 0)

    def is_on(self, track: dict | None) -> bool:
        return bool(track and self.track and track["id"] == self.track["id"])

    # Control ----------------------------------------------------------------------
    def play(self, tracks: list[dict], start: int = 0, at: int = 0, mixed: bool = False) -> None:
        """Play these songs from `start`, or all of them mixed."""
        first = tracks[start] if 0 <= start < len(tracks) else None
        queue = [t for t in tracks if not t["error"] and not t["missing"]]
        if not queue:
            self.problem.emit("There is nothing to play here")
            return
        if mixed:
            random.shuffle(queue)
        self.queue, self.failures = queue, 0
        self._go(next((i for i, t in enumerate(queue) if t is first), 0) if not mixed else 0, at)

    def add(self, tracks: list[dict]) -> None:
        if self.track is None:
            self.play(tracks)
        else:
            self.queue += [t for t in tracks if not t["error"] and not t["missing"]]
            self.changed.emit()

    def toggle(self) -> None:
        if self.track is None:
            return
        if self.playing:
            self.media.pause()
        elif self.held is not None or self.media.source().isEmpty():
            self._go(self.place, self.start_at)
        else:
            self.media.play()

    def next(self) -> None:
        if self.place + 1 < len(self.queue):
            self._go(self.place + 1)
        elif self.repeat and self.queue:
            self._go(0)
        else:
            self.stop()

    def previous(self) -> None:
        if self.position > 4000 or self.place <= 0:
            self.seek(0)
        else:
            self._go(self.place - 1)

    def seek(self, position: int) -> None:
        if self.held is not None or (self.media and self.start_at):
            self.start_at = position
        elif self.media:
            self.media.setPosition(position)
        self.moved.emit(position)

    def mix(self) -> None:
        """Shuffle what is still to come."""
        rest = self.queue[self.place + 1:]
        random.shuffle(rest)
        self.queue[self.place + 1:] = rest
        self.changed.emit()

    def stop(self) -> None:
        self.queue, self.place, self.held, self.start_at = [], -1, None, 0
        if self.media:
            self.media.stop()
            self.media.setSource(QUrl())
        self.changed.emit()

    def set_volume(self, percent: int) -> None:
        self.db.set_setting("volume", percent)
        if self.media:
            self.output.setVolume(self._loudness(percent))

    @staticmethod
    def _loudness(percent: int) -> float:
        return QAudio.convertVolume(percent / 100, QAudio.VolumeScale.LogarithmicVolumeScale, QAudio.VolumeScale.LinearVolumeScale)

    # Files that are about to change --------------------------------------------------
    def let_go(self) -> None:
        """Close the song's file so it can be changed. The place in the song is remembered."""
        if self.track is not None and self.held is None:
            going, at = self.playing, self.position
            self.held, self.start_at = going, at
            self.media.stop()
            self.media.setSource(QUrl())
            self.changed.emit()

    def resume(self) -> None:
        """Go on after files were changed. Songs that are gone leave the queue."""
        if not self.queue:
            return
        rows = self._rows([t["id"] for t in self.queue])
        now = self.track
        self.queue = [rows[t["id"]] for t in self.queue if t["id"] in rows]
        place = next((i for i, t in enumerate(self.queue) if t["id"] == now["id"]), None)
        if place is None:
            self.stop()
            return
        self.place = place
        if self.held:
            self._go(place, self.start_at)
        else:
            self.changed.emit()

    # From one day to the next ---------------------------------------------------------------
    def save(self) -> None:
        """Keep the songs and the place in the current one, for restore()."""
        kept = {"ids": [t["id"] for t in self.queue], "place": self.place, "at": self.position} if self.track else ""
        self.db.set_setting("last_songs", json.dumps(kept) if kept else "")

    def restore(self) -> None:
        """Put the saved songs back, paused where they were."""
        try:
            kept = json.loads(self.db.setting("last_songs") or "null")
            ids, place, at = [int(i) for i in kept["ids"]], int(kept["place"]), int(kept["at"])
            now = ids[place]
        except (ValueError, TypeError, KeyError, IndexError):
            return
        rows = self._rows(ids)
        if self.track is None and now in rows:              # without that song there is nothing to go on with
            self.queue = [rows[i] for i in ids if i in rows]
            self.place = sum(i in rows for i in ids[:place])
            self.held, self.start_at = False, at
            self.changed.emit()

    def _rows(self, ids: list[int]) -> dict[int, dict]:
        rows = {}
        for start in range(0, len(ids), 900):
            part = ids[start:start + 900]
            marks = ",".join("?" * len(part))
            rows |= {t["id"]: t for t in self.db.all(f"SELECT * FROM tracks WHERE missing=0 AND id IN ({marks})", part)}
        return rows

    # Inside -----------------------------------------------------------------------------
    def _open(self) -> None:
        self.media, self.output = QMediaPlayer(self), QAudioOutput(self)
        self.output.setVolume(self._loudness(int(self.db.setting("volume") or 80)))
        self.media.setAudioOutput(self.output)
        self.devices = QMediaDevices(self)
        self.devices.audioOutputsChanged.connect(lambda: self.output.setDevice(QMediaDevices.defaultAudioOutput()))
        self.media.positionChanged.connect(self._moved)
        self.media.playbackStateChanged.connect(lambda _: self.held is None and self.changed.emit())
        self.media.mediaStatusChanged.connect(self._status)
        self.media.errorOccurred.connect(self._failed)

    def _go(self, place: int, at: int = 0) -> None:
        if self.media is None:
            self._open()
        self.place, self.held, self.start_at = place, None, at
        track = self.track
        if not Path(track["path"]).is_file():
            self._skip(f"{track['title'] or Path(track['path']).stem} is no longer in its folder")
            return
        source = QUrl.fromLocalFile(track["path"])
        self.media.stop()
        if self.media.source() == source:
            self.media.setPosition(at)
            self.start_at = 0
        else:
            self.media.setSource(source)
        self.media.play()
        self.changed.emit()

    def _moved(self, position: int) -> None:
        if not self.start_at and self.held is None:
            if position > 500:
                self.failures = 0
            self.moved.emit(position)

    def _status(self, status) -> None:
        state = QMediaPlayer.MediaStatus
        if status in (state.LoadedMedia, state.BufferedMedia) and self.start_at and self.held is None:
            at, self.start_at = self.start_at, 0
            self.media.setPosition(at)
        elif status == state.EndOfMedia:
            self.next()

    def _failed(self, _, text: str) -> None:
        if self.track and self.held is None:
            self._skip(f"{self.track['title'] or 'This song'} cannot be played: {text}")

    def _skip(self, text: str) -> None:
        self.failures += 1
        self.problem.emit(text)
        if self.failures < min(5, len(self.queue)) and self.place + 1 < len(self.queue):
            self._go(self.place + 1)
        else:
            self.stop()


class Seek(QSlider):
    """A slider that goes where you click."""

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                room = max(1, self.width() - handle.width())
                value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                                       int(event.position().x() - handle.width() / 2), room)
                self.setValue(value)
                self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class PlayerBar(QWidget):
    """The song that is on, along the bottom of the window. Hidden until something plays."""

    def __init__(self, context):
        super().__init__()
        self.context, self.player, self.shown = context, context.player, None
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cover = Cover(52)
        self.name, self.artist = label("", size=14), label("", "muted")
        for item in (self.name, self.artist):
            item.setMinimumWidth(40)
            item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        words = column(margins=(0, 0, 0, 0), spacing=2)
        words.addWidget(self.name)
        words.addWidget(self.artist)
        self.buttons = {}
        for key, tip, action in (("previous", "Previous song", self.player.previous), ("play", "Play", self.player.toggle),
                                 ("next", "Next song", self.player.next), ("shuffle", "Shuffle the songs still to come", self._mix),
                                 ("repeat", "Repeat", self._repeat), ("lyrics", "Lyrics", self._lyrics),
                                 ("albums", "Show the album", self._album), ("close", "Stop playing", self.player.stop)):
            item = self.buttons[key] = button("", action, "play" if key == "play" else "tool", tip)
            item.setAccessibleName(tip)
            item.setFixedSize(*((44, 44) if key == "play" else (34, 34)))
            item.setIconSize(QSize(22, 22) if key == "play" else QSize(18, 18))
        self.buttons["repeat"].setCheckable(True)
        self.seek, self.now, self.left = Seek(), label("0:00", "muted"), label("", "muted")
        self.seek.setAccessibleName("Place in the song")
        self.seek.sliderMoved.connect(self.player.seek)
        self.volume = Seek()
        self.volume.setRange(0, 100)
        self.volume.setValue(int(context.db.setting("volume") or 80))
        self.volume.setFixedWidth(84)
        self.volume.setAccessibleName("Volume")
        self.volume.setToolTip("Volume")
        self.volume.valueChanged.connect(self.player.set_volume)
        self.heart = button("♡", self._like, "tool")
        self.heart.setFixedWidth(34)
        context.liked_changed.connect(self._show_like)
        tools = self.buttons
        layout = row(self.cover, spacing=12)
        layout.setContentsMargins(28, 9, 28, 9)
        layout.addLayout(words, 3)
        layout.addLayout(row(tools["previous"], tools["play"], tools["next"], spacing=6))
        layout.addLayout(row(self.now, self.seek, self.left, spacing=10), 5)
        layout.addLayout(row(self.heart, tools["shuffle"], tools["repeat"], tools["lyrics"], tools["albums"], self.volume, tools["close"], spacing=4))
        self.setLayout(layout)
        self.player.changed.connect(self._show)
        self.player.moved.connect(self._moved)
        context.covers.ready.connect(lambda digest: self.shown and digest == self.shown[1] and self._show())
        self.icons()
        self.hide()

    def icons(self) -> None:
        for key, item in self.buttons.items():
            name = "pause" if key == "play" and self.player.playing else key
            item.setIcon(theme.icon(name, theme.DARK if key == "play" else theme.TEXT, theme.LABEL))

    def _show(self) -> None:
        track = self.player.track
        self.setVisible(track is not None)
        if track is None:
            self.shown = None
            return
        if self.shown is None or self.shown[0] != track["id"]:
            album = albums.album(self.context.db, track["album_id"]) if track["album_id"] else None
            self.shown = (track["id"], album["cover"] if album else track["art_hash"], album["color"] if album else None)
            self.name.setText(track["title"] or Path(track["path"]).stem)
            self.artist.setText(display_artist(track["artist"]))
            self.name.setToolTip(self.name.text())
            self.artist.setToolTip(self.artist.text())
            self.seek.setRange(0, int((track["duration"] or 0) * 1000))
            self.left.setText(format_duration(track["duration"]))
            self._moved(self.player.position)
        self._show_like()
        self.cover.set(self.context.covers.get(self.shown[1]), self.shown[2])
        self.buttons["play"].setToolTip("Pause" if self.player.playing else "Play")
        self.buttons["play"].setAccessibleName("Pause" if self.player.playing else "Play")
        self.buttons["albums"].setEnabled(bool(track["album_id"]))
        self.icons()

    def _moved(self, position: int) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        self.now.setText(format_duration(position // 1000))

    def _like(self):
        if self.player.track is not None:
            self.context.toggle_like(self.player.track["id"])

    def _show_like(self):
        track = self.player.track
        liked = bool(track and track["id"] in self.context.liked())
        self.heart.setText("♥" if liked else "♡")
        self.heart.setStyleSheet("color: #ee92ad;" if liked else "")
        hint = "Remove from Liked Songs" if liked else "Add to Liked Songs"
        self.heart.setToolTip(hint)
        self.heart.setAccessibleName(hint)

    def _repeat(self) -> None:
        self.player.repeat = self.buttons["repeat"].isChecked()
        self.context.message.emit("The songs start again after the last one" if self.player.repeat else "Repeat is off")

    def _mix(self) -> None:
        self.player.mix()
        self.context.message.emit("The songs still to come are shuffled")

    def _lyrics(self) -> None:
        self.context.show_lyrics.emit(self.player.track["id"])

    def _album(self) -> None:
        self.context.show_album.emit(self.player.track["album_id"])
