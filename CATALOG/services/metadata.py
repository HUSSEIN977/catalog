"""Read tags from audio files. This module only ever opens files for reading."""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4

from utils.text import parse_year


@dataclass
class TrackInfo:
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    track_no: int | None = None
    track_total: int | None = None
    disc_no: int | None = None
    disc_total: int | None = None
    date: str | None = None
    year: int | None = None
    genre: str | None = None
    composer: str | None = None
    comment: str | None = None
    compilation: bool = False
    duration: float | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    format: str = ""
    has_lyrics: bool = False
    artwork: bytes | None = None        # artwork and lyrics stay last: they are not database columns
    lyrics: str | None = None


def _join(values, sep: str = ";") -> str | None:
    if values is None:
        return None
    if not isinstance(values, (list, tuple)):
        values = [values]
    return sep.join(s for s in (str(v).strip().strip("\x00") for v in values) if s) or None


def _pair(value) -> tuple[int | None, int | None]:
    if isinstance(value, tuple):
        first, total = (list(value) + [0, 0])[:2]
        return first or None, total or None
    numbers = re.match(r"\s*(\d+)(?:\s*/\s*(\d+))?", str(value or ""))
    if not numbers:
        return None, None
    return int(numbers[1]) or None, int(numbers[2] or 0) or None


def _front(pictures) -> bytes | None:
    pictures = [p for p in pictures if p.data]
    return next((p.data for p in pictures if p.type == 3), pictures[0].data if pictures else None)


def _read_mp4(tags, info: TrackInfo) -> None:
    get = tags.get
    info.title, info.artist = _join(get("©nam")), _join(get("©ART"))
    info.album, info.album_artist = _join(get("©alb")), _join(get("aART"))
    info.date, info.genre = _join(get("©day")), _join(get("©gen"))
    info.composer, info.comment = _join(get("©wrt")), _join(get("©cmt"), "\n")
    info.track_no, info.track_total = _pair((get("trkn") or [None])[0])
    info.disc_no, info.disc_total = _pair((get("disk") or [None])[0])
    info.compilation = bool(get("cpil"))
    info.lyrics = _join(get("©lyr"), "\n")
    info.has_lyrics = bool(info.lyrics)
    info.artwork = bytes(get("covr")[0]) if get("covr") else None


def main_comment(tags):
    """The comment people see. iTunes keeps technical data in comments with a description."""
    return next((c for c in tags.getall("COMM") if not c.desc), None)


def _read_id3(tags, info: TrackInfo) -> None:
    def text(frame):
        return _join(tags[frame].text) if frame in tags else None

    info.title, info.artist, info.album = text("TIT2"), text("TPE1"), text("TALB")
    info.album_artist, info.composer = text("TPE2"), text("TCOM")
    info.date = text("TDRC") or text("TYER") or text("TDRL")
    info.genre = _join(tags["TCON"].genres) if "TCON" in tags else None
    info.track_no, info.track_total = _pair(text("TRCK"))
    info.disc_no, info.disc_total = _pair(text("TPOS"))
    info.compilation = text("TCMP") == "1"
    comment = main_comment(tags)
    info.comment = _join(comment.text, "\n") if comment else None
    info.lyrics = next((s for s in (str(f.text).strip() for f in tags.getall("USLT")) if s), None)
    info.has_lyrics = bool(info.lyrics) or bool(tags.getall("SYLT"))
    info.artwork = _front(tags.getall("APIC"))


def _read_vorbis(audio, info: TrackInfo) -> None:
    get = audio.tags.get if audio.tags is not None else (lambda *_: None)
    info.title, info.artist, info.album = _join(get("title")), _join(get("artist")), _join(get("album"))
    info.album_artist = _join(get("albumartist") or get("album artist"))
    info.date, info.genre = _join(get("date") or get("year")), _join(get("genre"))
    info.composer = _join(get("composer"))
    info.comment = _join(get("comment") or get("description"), "\n")
    info.track_no, info.track_total = _pair(_join(get("tracknumber")))
    info.disc_no, info.disc_total = _pair(_join(get("discnumber")))
    info.track_total = info.track_total or _pair(_join(get("tracktotal") or get("totaltracks")))[0]
    info.disc_total = info.disc_total or _pair(_join(get("disctotal") or get("totaldiscs")))[0]
    info.compilation = _join(get("compilation")) == "1"
    info.lyrics = _join(get("lyrics") or get("unsyncedlyrics") or get("syncedlyrics"), "\n")
    info.has_lyrics = bool(info.lyrics)
    pictures = list(getattr(audio, "pictures", []))
    for block in get("metadata_block_picture") or []:
        try:
            pictures.append(Picture(base64.b64decode(block)))
        except Exception:  # one broken picture must not hide the rest of the tags
            continue
    info.artwork = _front(pictures)


def _read_asf(tags, info: TrackInfo) -> None:
    get = tags.get
    info.title, info.artist = _join(get("Title")), _join(get("Author"))
    info.album, info.album_artist = _join(get("WM/AlbumTitle")), _join(get("WM/AlbumArtist"))
    info.date, info.genre = _join(get("WM/Year")), _join(get("WM/Genre"))
    info.composer, info.comment = _join(get("WM/Composer")), _join(get("Description"))
    info.track_no, info.track_total = _pair(_join(get("WM/TrackNumber")))
    info.disc_no, info.disc_total = _pair(_join(get("WM/PartOfSet")))
    info.lyrics = _join(get("WM/Lyrics"), "\n")
    info.has_lyrics = bool(info.lyrics)
    for picture in get("WM/Picture") or []:
        # type (1 byte), data length (4), two UTF-16 strings each ending in a double null, data
        raw = bytes(picture.value)
        size, position = int.from_bytes(raw[1:5], "little"), 5
        for _ in range(2):
            while raw[position:position + 2] not in (b"\0\0", b""):
                position += 2
            position += 2
        info.artwork = raw[position:position + size] or None
        break


def read_track(path: Path | str) -> TrackInfo:
    """Read one file. Raises ValueError with a readable reason when it cannot be read."""
    path = Path(path)
    if path.stat().st_size == 0:
        raise ValueError("The file is empty.")
    try:
        audio = mutagen.File(path)
    except Exception as error:
        raise ValueError(f"The tags could not be read: {error}") from error
    if audio is None:
        raise ValueError("The contents are not a recognised audio format.")

    info = TrackInfo(format=path.suffix.lstrip(".").upper())
    stream = audio.info
    info.duration = float(getattr(stream, "length", 0) or 0) or None
    info.bitrate = int(getattr(stream, "bitrate", 0) or 0) or None
    info.sample_rate = int(getattr(stream, "sample_rate", 0) or 0) or None
    if info.bitrate is None and info.duration:
        info.bitrate = int(path.stat().st_size * 8 / info.duration)
    if isinstance(audio, MP4):
        info.format = "ALAC" if str(getattr(stream, "codec", "")).startswith("alac") else info.format
        _read_mp4(audio.tags or {}, info)
    elif isinstance(audio, FLAC) or type(audio).__module__.startswith("mutagen.ogg"):
        _read_vorbis(audio, info)
    elif type(audio).__module__ == "mutagen.asf":
        _read_asf(audio.tags or {}, info)
    elif isinstance(audio.tags, ID3):
        _read_id3(audio.tags, info)
    info.year = parse_year(info.date)
    return info
