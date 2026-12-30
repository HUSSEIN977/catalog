"""Read, edit, match and save lyrics."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from database import Database
from services import albums, file_writer, tags
from services.metadata import read_track
from utils.files import replace
from utils.text import base_title, normalize, safe_filename

_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_TAG = re.compile(r"^\[([a-z#]+):(.*)\]\s*$", re.I)
_WORD = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
LIMIT = 2_000_000


@dataclass
class Line:
    time: float | None
    text: str

    @property
    def plain(self) -> str:
        return " ".join(_WORD.sub("", self.text).split())


@dataclass
class Lyrics:
    lines: list[Line] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def timed(self) -> int:
        return sum(line.time is not None for line in self.lines)


def decode(data: bytes) -> str:
    """Text from any common encoding, including older Arabic Windows files."""
    for mark, name in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(mark):
            return data.decode(name, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        arabic = data.decode("cp1256", "replace")
        letters = [c for c in arabic if ord(c) > 127]
        if letters and sum("\u0600" <= c <= "\u06ff" for c in letters) > 0.7 * len(letters):
            return arabic
        return data.decode("cp1252", "replace")


def parse(text: str) -> Lyrics:
    result, offset, timed = Lyrics(), 0.0, []
    for raw in text.lstrip("\ufeff").splitlines():
        raw = raw.strip()
        stamps, rest = [], raw
        while match := _STAMP.match(rest):
            minutes, seconds, part = match.groups()
            stamps.append(int(minutes) * 60 + int(seconds) + (int(part) / 10 ** len(part) if part else 0))
            rest = rest[match.end():].lstrip()
        if stamps:
            timed += [Line(stamp, rest) for stamp in stamps]
            continue
        tag = _TAG.match(raw)
        if tag:
            name, value = tag[1].lower(), tag[2].strip()
            if name == "offset":
                offset = int(value) / 1000 if re.fullmatch(r"[+-]?\d+", value) else 0.0
            else:
                result.tags[name] = value
            continue
        result.lines.append(Line(None, raw))
    if timed:
        # A positive offset tag means the words appear sooner. It is worked into the times once, then dropped,
        # because players disagree about its direction.
        for line in timed:
            line.time = max(0.0, line.time - offset)
        loose = [line for line in result.lines if line.text]
        result.lines = sorted(timed, key=lambda line: line.time) + loose
    else:
        while result.lines and not result.lines[0].text:
            result.lines.pop(0)
        while result.lines and not result.lines[-1].text:
            result.lines.pop()
    return result


def stamp(seconds: float) -> str:
    hundredths = max(0, round(seconds * 100))
    return f"{hundredths // 6000:02}:{hundredths // 100 % 60:02}.{hundredths % 100:02}"


def render(lyrics: Lyrics) -> str:
    lines = [f"[{name}:{value}]" for name, value in lyrics.tags.items()] if lyrics.timed else []
    lines += [f"[{stamp(line.time)}]{line.text}" if line.time is not None else line.text for line in lyrics.lines]
    return "\n".join(lines).strip() + "\n"


def shift(lyrics: Lyrics, seconds: float) -> None:
    for line in lyrics.lines:
        if line.time is not None:
            line.time = max(0.0, line.time + seconds)


def current_line(lyrics: Lyrics, seconds: float) -> int:
    """The line being sung at this moment, or -1 before the first."""
    found, best = -1, -1.0
    for index, line in enumerate(lyrics.lines):
        if line.time is not None and best <= line.time <= seconds + 0.01:
            found, best = index, line.time
    return found


def load(track: dict) -> tuple[Lyrics, str]:
    """The lyrics to edit and where they came from: a file beside the song wins over embedded text."""
    song = Path(track["path"])
    for path in (song.with_suffix(".lrc"), song.with_suffix(".txt")):
        if path.is_file():
            return read_file(path), f"From {path.name}"
    text = read_track(song).lyrics
    return (parse(text), "Embedded in the song") if text else (Lyrics(), "No lyrics yet")


def read_file(path: Path | str) -> Lyrics:
    path = Path(path)
    if path.stat().st_size > LIMIT:
        raise ValueError(f"{path.name} is too large to be a lyrics file.")
    data = path.read_bytes()
    if b"\0" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError(f"{path.name} is not a text file.")
    return parse(decode(data))


def target(track: dict, lyrics: Lyrics) -> Path:
    """Timed lyrics go to an .lrc. Plain lyrics go to a .txt, unless an .lrc is already there."""
    song = Path(track["path"])
    lrc = song.with_suffix(".lrc")
    return lrc if lyrics.timed or lrc.exists() else song.with_suffix(".txt")


def _bytes(db: Database, lyrics: Lyrics) -> bytes:
    # Rockbox reads an .lrc as UTF-8 only when it starts with a byte order mark.
    return render(lyrics).encode("utf-8-sig" if db.setting("lyrics_bom") == "1" else "utf-8")


def save(db: Database, track: dict, lyrics: Lyrics, batch: str | None = None) -> Path:
    """Save beside the song. An older lyrics file is backed up and can be brought back."""
    if not any(line.text for line in lyrics.lines):
        raise ValueError("There are no lyrics to save.")
    path = target(track, lyrics)
    file_writer.write_text_file(db, track, path, _bytes(db, lyrics), "Save lyrics", batch or file_writer.new_batch())
    with db.write() as con:
        con.execute("UPDATE tracks SET lyrics_file=? WHERE id=?", (str(path), track["id"]))
    return path


def embed(db: Database, track_id: int, lyrics: Lyrics, compact: bool) -> None:
    """Write the lyrics into the song's own tags."""
    track = db.one("SELECT * FROM tracks WHERE id=?", (track_id,))
    change = {"lyrics": tags.clean("lyrics", render(lyrics))}
    file_writer.change_file(db, track, lambda path: tags.write(path, change), change, "Embed lyrics",
                            file_writer.new_batch(), compact)


def match_files(db: Database, paths: list[Path]) -> list[tuple[Path, dict | None, int]]:
    """Find the song each lyrics file belongs to, from its file name and its own title tags."""
    songs = []
    for track in albums.tracks(db):
        artist = (track["artist"] or "").replace(";", " ")
        songs.append((track, normalize(Path(track["path"]).stem), normalize(f"{artist}{base_title(track['title'])}"),
                      normalize(f"{(track['artist'] or '').split(';')[0]}{base_title(track['title'])}"),
                      normalize(base_title(track["title"]))))
    exact = {stem: track for track, stem, *_ in songs}
    result = []
    for path in paths:
        name = re.sub(r"^\d{1,3}\s*[-._ ]\s*", "", path.stem)
        keys = {normalize(path.stem), normalize(name)}
        found = next((exact[k] for k in keys if k in exact), None)
        if found:
            result.append((path, found, 100))
            continue
        try:
            info = read_file(path).tags
        except (OSError, ValueError):
            result.append((path, None, 0))
            continue
        if info.get("ti"):
            keys.add(normalize(f"{info.get('ar', '')}{base_title(info['ti'])}"))
        best, score = None, 0
        for track, stem, full, lead, title in songs:
            for key in keys:
                value = max(fuzz.ratio(key, stem), fuzz.ratio(key, full), fuzz.ratio(key, lead))
                if key == title:               # only the title is known, so the artist is a guess
                    value = max(value, 75)
                if value > score:
                    best, score = track, value
        result.append((path, best if score >= 70 else None, round(score) if score >= 70 else 0))
    return result


def export_all(db: Database, folder: Path, cancel: threading.Event, progress=lambda *_: None) -> file_writer.ApplyReport:
    """Copy every song's lyrics to a separate folder, as Artist/Album/Song.lrc."""
    songs = [t for t in albums.tracks(db) if t["has_lyrics"] or t["lyrics_file"]]

    def work(track):
        lyrics, _ = load(track)
        if not lyrics.lines:
            raise ValueError("No readable lyrics were found.")
        place = folder / safe_filename(track["album_artist"] or track["artist"], "Unknown artist") / safe_filename(
            track["album"], "Unknown album")
        place.mkdir(parents=True, exist_ok=True)
        name = safe_filename(Path(track["path"]).stem, limit=120) + (".lrc" if lyrics.timed else ".txt")
        data, path = _bytes(db, lyrics), place / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"A different file named {name} is already there, so it was kept.")
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        replace(temporary, path)

    return file_writer.run_batch(songs, work, cancel, progress)
