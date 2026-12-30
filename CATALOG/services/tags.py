"""Write tag values into a file. Called by file_writer on a copy, never on the original."""
from __future__ import annotations

from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, COMM, TALB, TCMP, TCOM, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, USLT
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

from services.metadata import main_comment

FIELDS = {
    "title": "Title", "artist": "Artist", "album_artist": "Album artist", "album": "Album",
    "track_no": "Track number", "track_total": "Tracks on disc", "disc_no": "Disc number",
    "disc_total": "Number of discs", "date": "Release date", "genre": "Genre", "composer": "Composer",
    "comment": "Comments", "lyrics": "Lyrics", "compilation": "Compilation",
}
NUMBERS = {"track_no", "track_total", "disc_no", "disc_total"}
_MP4 = {"title": "©nam", "artist": "©ART", "album_artist": "aART", "album": "©alb", "date": "©day", "genre": "©gen",
        "composer": "©wrt", "comment": "©cmt", "lyrics": "©lyr"}
_ID3 = {"title": TIT2, "artist": TPE1, "album_artist": TPE2, "album": TALB, "date": TDRC, "genre": TCON,
        "composer": TCOM}
_VORBIS = {"title": "title", "artist": "artist", "album_artist": "albumartist", "album": "album", "date": "date",
           "genre": "genre", "composer": "composer", "comment": "comment", "lyrics": "lyrics"}


def clean(field: str, value):
    """Normalise a value to what reading it back will give. Raises ValueError with a reason."""
    if field == "compilation":
        return bool(value)
    text = str(value if value is not None else "").replace("\r\n", "\n").strip()
    if not text:
        return None
    if field in NUMBERS:
        if not text.isdigit() or not 0 < int(text) <= 999:
            raise ValueError(f"{FIELDS[field]} must be a whole number from 1 to 999.")
        return int(text)
    if field == "date":
        parts = text.split("-")
        ok = (len(parts) <= 3 and all(p.isdigit() for p in parts) and [len(p) for p in parts] == [4, 2, 2][:len(parts)]
              and (len(parts) < 2 or 1 <= int(parts[1]) <= 12) and (len(parts) < 3 or 1 <= int(parts[2]) <= 31))
        if not ok:
            raise ValueError("Release date must look like 1959, 1959-08 or 1959-08-17.")
    if field not in ("comment", "lyrics"):
        text = " ".join(text.split())
    return text


def _numbers(old: tuple, changes: dict, first: str, total: str) -> tuple[int, int]:
    number, count = old[0] or 0, old[1] or 0
    return (changes[first] or 0 if first in changes else number, changes[total] or 0 if total in changes else count)


def _write_mp4(audio: MP4, changes: dict) -> None:
    tags = audio.tags
    for field, key in _MP4.items():
        if field in changes:
            if changes[field] is None:
                tags.pop(key, None)
            else:
                tags[key] = [changes[field]]
    for key, first, total in (("trkn", "track_no", "track_total"), ("disk", "disc_no", "disc_total")):
        if first in changes or total in changes:
            pair = _numbers((tags.get(key) or [(0, 0)])[0], changes, first, total)
            if any(pair):
                tags[key] = [pair]
            else:
                tags.pop(key, None)
    if "compilation" in changes:
        tags["cpil"] = changes["compilation"]


def _write_id3(audio: MP3, changes: dict, info) -> None:
    tags = audio.tags
    for field, frame in _ID3.items():
        if field in changes:
            tags.delall(frame.__name__)
            if changes[field] is not None:
                tags.add(frame(encoding=3, text=changes[field]))
    if "date" in changes:
        for old in ("TYER", "TDAT", "TDRL"):
            tags.delall(old)
    for frame, first, total in ((TRCK, "track_no", "track_total"), (TPOS, "disc_no", "disc_total")):
        if first in changes or total in changes:
            number, count = _numbers((getattr(info, first), getattr(info, total)), changes, first, total)
            tags.delall(frame.__name__)
            if number or count:
                tags.add(frame(encoding=3, text=f"{number}/{count}" if count else str(number)))
    if "comment" in changes:
        old = main_comment(tags)
        if old:
            del tags[old.HashKey]
        if changes["comment"]:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=changes["comment"]))
    if "lyrics" in changes:
        tags.delall("USLT")
        if changes["lyrics"]:
            tags.add(USLT(encoding=3, lang="und", desc="", text=changes["lyrics"]))
    if "compilation" in changes:
        tags.delall("TCMP")
        if changes["compilation"]:
            tags.add(TCMP(encoding=3, text="1"))


def _write_vorbis(audio: FLAC, changes: dict) -> None:
    tags = audio.tags
    values = {key: changes[field] for field, key in _VORBIS.items() if field in changes}
    extra = {"albumartist": ("album artist",), "date": ("year",), "comment": ("description",),
             "lyrics": ("unsyncedlyrics", "syncedlyrics"), "tracktotal": ("totaltracks",), "disctotal": ("totaldiscs",)}
    for first, total, key, count in (("track_no", "track_total", "tracknumber", "tracktotal"),
                                     ("disc_no", "disc_total", "discnumber", "disctotal")):
        if first in changes or total in changes:
            old = str((tags.get(key) or [""])[0]).split("/")
            number = changes[first] if first in changes else (old[0] or None)
            whole = changes[total] if total in changes else (
                old[1] if len(old) > 1 else (tags.get(count) or tags.get(extra[count][0]) or [None])[0])
            values[key], values[count] = number, whole
    if "compilation" in changes:
        values["compilation"] = "1" if changes["compilation"] else None
    for key, value in values.items():
        for name in (key, *extra.get(key, ())):
            if name in tags:
                del tags[name]
        if value is not None:
            tags[key] = str(value)


def _picture(audio, picture: bytes | None) -> None:
    from services.artwork_manager import open_image      # imported late: that module uses the catalog
    image = open_image(picture) if picture else None
    png = bool(image and image.format == "PNG")
    mime = "image/png" if png else "image/jpeg"
    if isinstance(audio, MP4):
        if picture:
            audio.tags["covr"] = [MP4Cover(picture, imageformat=MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG)]
        else:
            audio.tags.pop("covr", None)
    elif isinstance(audio, MP3):
        others = [f for f in audio.tags.getall("APIC") if picture and f.type != 3]
        audio.tags.delall("APIC")
        for frame in others:
            audio.tags.add(frame)
        if picture:
            audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=picture))
    else:
        others = [p for p in audio.pictures if picture and p.type != 3]
        audio.clear_pictures()
        if picture:
            front = Picture()
            front.type, front.mime, front.data = 3, mime, picture
            front.width, front.height, front.depth = image.width, image.height, 24
            audio.add_picture(front)
        for other in others:
            audio.add_picture(other)


def write(path: Path, changes: dict) -> None:
    """Write cleaned values. The key 'artwork' takes image bytes, or None to remove the cover."""
    from services.metadata import read_track
    audio = mutagen.File(path)
    if not isinstance(audio, (MP4, MP3, FLAC)):
        raise ValueError("Tags cannot be written in this format yet.")
    if audio.tags is None:
        audio.add_tags()
    if isinstance(audio, MP4):
        _write_mp4(audio, changes)
    elif isinstance(audio, MP3):
        _write_id3(audio, changes, read_track(path))
    else:
        _write_vorbis(audio, changes)
    if "artwork" in changes:
        _picture(audio, changes["artwork"])
    if isinstance(audio, MP3):
        if audio.tags.version[1] == 3:
            audio.tags.update_to_v23()
            audio.save(v2_version=3, v23_sep=None)
        else:
            audio.save()
    else:
        audio.save()
