"""Plays the songs. A temporary copy is played, so your own file is never held open."""
from __future__ import annotations

import random
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaDevices, QMediaPlayer

from y1.rockbox import File

STATE = QMediaPlayer.PlaybackState


class Player(QObject):
    changed = Signal()
    problem = Signal(str)

    def __init__(self, volume: int, shuffle: bool, repeat: str):
        super().__init__()
        self.order: list[File] = []                  # as the player lists them
        self.queue: list[File] = []                  # as they play
        self.place, self.failures = -1, 0
        self.volume, self.shuffle, self.repeat = volume, shuffle, repeat
        self.media = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.media.setAudioOutput(self.output)
        self.devices = QMediaDevices(self)
        self.devices.audioOutputsChanged.connect(lambda: self.output.setDevice(QMediaDevices.defaultAudioOutput()))
        self.folder = tempfile.TemporaryDirectory(prefix="y1-", ignore_cleanup_errors=True)
        self.count = 0
        self.media.mediaStatusChanged.connect(self._status)
        self.media.errorOccurred.connect(self._failed)
        self.media.playbackStateChanged.connect(lambda _: self.changed.emit())
        self.set_volume(volume)

    @property
    def song(self) -> File | None:
        return self.queue[self.place] if 0 <= self.place < len(self.queue) else None

    @property
    def playing(self) -> bool:
        return self.media.playbackState() == STATE.PlayingState

    @property
    def position(self) -> float:
        return self.media.position() / 1000

    @property
    def length(self) -> float:
        return self.media.duration() / 1000 or ((self.song.tags or {}).get("duration") or 0 if self.song else 0)

    def play(self, songs: list[File], first: File | None = None) -> None:
        """A new playlist. With shuffle on, the chosen song still comes first."""
        self.order, self.queue, self.failures = list(songs), list(songs), 0
        if self.shuffle:
            random.shuffle(self.queue)
            if first:
                self.queue.remove(first)
                self.queue.insert(0, first)
        self._go(self.queue.index(first) if first else 0)

    def _go(self, place: int) -> None:
        self.place = place
        self.media.stop()
        self.count += 1
        copy = Path(self.folder.name, f"{self.count}{Path(self.song.source).suffix}")
        try:
            for old in Path(self.folder.name).iterdir():
                try:
                    old.unlink()
                except OSError:                      # still being let go of, so the next song clears it
                    pass
            shutil.copyfile(self.song.source, copy)
        except OSError:
            self._failed()
            return
        self.media.setSource(QUrl.fromLocalFile(str(copy)))
        self.media.play()
        self.changed.emit()

    def toggle(self) -> None:
        if self.song:
            self.media.pause() if self.playing else self.media.play()

    def next(self) -> None:
        if self.place + 1 < len(self.queue):
            self._go(self.place + 1)
        elif self.repeat != "Off" and self.queue:
            self._go(0)
        else:
            self.stop()

    def previous(self) -> None:
        if self.position > 3 or self.place <= 0:
            self.media.setPosition(0)
        else:
            self._go(self.place - 1)

    def skip(self, seconds: float) -> None:
        self.media.setPosition(int(max(0, min(self.length - 1, self.position + seconds)) * 1000))

    def stop(self) -> None:
        self.queue, self.order, self.place = [], [], -1
        self.media.stop()
        self.media.setSource(QUrl())
        self.changed.emit()

    def close(self) -> None:
        self.stop()
        self.folder.cleanup()

    def set_volume(self, percent: int) -> None:
        self.volume = max(0, min(100, percent))
        self.output.setVolume(QAudio.convertVolume(self.volume / 100, QAudio.VolumeScale.LogarithmicVolumeScale,
                                                   QAudio.VolumeScale.LinearVolumeScale))

    def set_shuffle(self, on: bool) -> None:
        """Mix or restore the playlist around the song that is playing."""
        self.shuffle, song = on, self.song
        if song is None:
            return
        self.queue = list(self.order)
        if on:
            random.shuffle(self.queue)
            self.queue.remove(song)
            self.queue.insert(0, song)
        self.place = self.queue.index(song)

    def _status(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.failures = 0
            self._go(self.place) if self.repeat == "One" else self.next()

    def _failed(self, *_) -> None:
        if self.song is None:
            return
        self.problem.emit(f"Cannot play {self.song.name}")
        self.failures += 1
        if self.failures < 5 and self.place + 1 < len(self.queue):
            self._go(self.place + 1)
        else:
            self.stop()
