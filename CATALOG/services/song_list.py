"""Read a list of songs from a spreadsheet, a text file or a log, and find those songs in the library. Deletes nothing."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree

from database import Database
from services import albums
from services.lyrics import decode
from services.spotify_import import _HEADERS, MAYBE, SURE, Finder, _seconds
from utils.text import base_title, normalize

FILES = "Lists (*.csv *.xlsx *.txt *.tsv *.log *.m3u *.m3u8)"
LARGEST = 100_000_000
_COLUMNS = {name: _HEADERS[name] for name in ("title", "artist", "album", "duration")} | {
    "path": ("path", "filepath", "fullpath", "file", "filename", "location"),
    "status": ("status", "state", "action", "result")}
_SONG = r"\.(?:mp3|m4a|flac|ogg|opus|wav|aac|wma|aiff?|mp4)\b"
_PATH = re.compile(rf"(?:[A-Za-z]:[\\/]|\\\\|/)[^\"<>|*?\t]*?{_SONG}", re.I)
_CELL = re.compile(r"([A-Z]+)\d*")


@dataclass
class SongList:
    entries: list[dict]
    statuses: list[str] = field(default_factory=list)         # what a status column holds, when it tells rows apart


@dataclass
class Match:
    track: dict
    score: int
    entry: dict | None                    # the line of the list it was found by

    @property
    def sure(self) -> bool:
        return self.score >= SURE


def _sheet(path: Path) -> list[list[str]]:
    """The first sheet of an Excel file."""
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        with zipfile.ZipFile(path) as book:
            if sum(i.file_size for i in book.infolist()) > 4 * LARGEST:
                raise ValueError("This spreadsheet is too large.")
            names = book.namelist()
            shared = []
            if "xl/sharedStrings.xml" in names:
                shared = ["".join(t.text or "" for t in item.iter(space + "t"))
                          for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).iter(space + "si")]
            sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                            key=lambda n: int(re.search(r"\d+", n)[0]))
            if not sheets:
                raise ValueError("No sheet was found in this file.")
            rows = []
            for line in ElementTree.fromstring(book.read(sheets[0])).iter(space + "row"):
                cells: list[str] = []
                for cell in line.iter(space + "c"):
                    place, letters = 0, _CELL.match(cell.get("r") or "")
                    for letter in letters[1] if letters else "":
                        place = place * 26 + ord(letter) - 64
                    place = min(place - 1, 500) if letters else len(cells)
                    value = cell.findtext(space + "v") or ""
                    if cell.get("t") == "s":
                        value = shared[int(value)] if value else ""
                    elif cell.get("t") == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(space + "t"))
                    cells += [""] * (place + 1 - len(cells))
                    cells[place] = value
                rows.append(cells)
            return rows
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError) as error:
        raise ValueError("This spreadsheet could not be read. Save it as CSV and try again.") from error


def _line(text: str) -> dict | None:
    """One line of a plain list: a file, or 'Artist - Title'. A log may have other words around the file."""
    text = text.strip().strip('"')
    if not text:
        return None
    entry = {"title": "", "artist": "", "album": "", "duration": None, "path": "", "status": "", "line": text}
    found = _PATH.search(text)
    if found:
        entry["path"] = found[0]
        return entry
    if re.search(_SONG + "$", text, re.I):
        entry["path"] = text
    return entry | _named(PureWindowsPath(text).name if entry["path"] else text)


def _named(text: str) -> dict:
    """Artist and title from '0012 - Artist - Title.m4a'."""
    text = re.sub(_SONG + "$", "", text, flags=re.I)
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", text) if p.strip()]
    if len(parts) > 2 and re.fullmatch(r"\d{1,4}\.?", parts[0]):
        parts = parts[1:]
    return {"artist": parts[0], "title": " - ".join(parts[1:])} if len(parts) > 1 else {"artist": "", "title": text.strip()}


def read(path: Path | str) -> SongList:
    path = Path(path)
    kind = path.suffix.lower()
    if kind in (".xls", ".ods", ".numbers"):
        raise ValueError("Save this spreadsheet as .xlsx or CSV first.")
    if path.stat().st_size > LARGEST:
        raise ValueError("This file is too large to be a song list.")
    text = ""
    if kind == ".xlsx":
        rows = _sheet(path)
    else:
        text = decode(path.read_bytes()).lstrip("\ufeff")
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first.count)
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)) if kind not in (".m3u", ".m3u8") else []
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    headers = [normalize(cell) for cell in rows[0]] if rows else []
    columns = {name: headers.index(next(o for o in options if o in headers))
               for name, options in _COLUMNS.items() if any(o in headers for o in options)}
    if "title" in columns or "path" in columns:
        entries = []
        for row in rows[1:]:
            entry = {name: row[place].strip() if (place := columns.get(name)) is not None and place < len(row) else ""
                     for name in _COLUMNS}
            if entry["title"] or entry["path"]:
                entry["line"] = ", ".join(v for v in (entry["title"], entry["artist"]) if v) or entry["path"]
                entry["duration"] = _seconds(entry["duration"], headers[columns["duration"]]) if entry["duration"] else None
                if not entry["title"]:
                    entry |= _named(PureWindowsPath(entry["path"]).name)
                entries.append(entry)
    else:                                                    # no column names: every line is a song
        lines = [" - ".join(c.strip() for c in row if c.strip()) for row in rows] if kind == ".xlsx" else text.splitlines()
        entries = [e for e in map(_line, (l for l in lines if not l.startswith("#EXT"))) if e]
    if not entries:
        raise ValueError("No songs were found in this file.")
    statuses = sorted({e["status"] for e in entries}, key=str.casefold)
    return SongList(entries, statuses if len(statuses) > 1 else [])


def match(db: Database, entries: list[dict], cancel, progress=lambda *_: None) -> tuple[list[Match], list[Match], list[dict]]:
    """Songs that are in the list, songs that are not (with what they resemble), and lines without a song in the library."""
    tracks = albums.tracks(db)
    finder, by_path, by_file = Finder(tracks), {}, defaultdict(list)
    for track in tracks:
        by_path[str(PureWindowsPath(track["path"])).casefold()] = track
        by_file[PureWindowsPath(track["path"]).name.casefold()].append(track)
    inside: dict[int, Match] = {}
    close: dict[int, Match] = {}                             # the best likeness to any line, for a list of songs to keep
    lost = []

    def note(where, track, score, entry):
        if track["id"] not in where or score > where[track["id"]].score:
            where[track["id"]] = Match(track, score, entry)

    for done, entry in enumerate(entries, 1):
        if cancel.is_set():
            return [], [], []
        if done % 100 == 0:
            progress(done, len(entries), "Finding these songs in your library")
        found = []
        if entry["path"]:
            path = PureWindowsPath(entry["path"])
            exact = by_path.get(str(path).casefold())
            found = [(100, exact)] if exact else [(95, t) for t in by_file.get(path.name.casefold(), ())]
        if not found and entry["title"]:
            found = [(score, track) for score, track in finder.matches(entry) if score >= MAYBE]
        for score, track in found:
            note(close, track, score, entry)
        sure = [pair for pair in found if pair[0] >= SURE]
        if sure and entry["album"]:                          # the list names the album: only that copy is meant
            album = normalize(base_title(entry["album"]))
            named = [pair for pair in sure if normalize(base_title(pair[1]["album"])) == album]
            found = [(s, t) if not named or any(t is n for _, n in named) else (SURE - 1, t) for s, t in sure]
        elif sure:
            found = sure
        for score, track in found:
            note(inside, track, score, entry)
        if not found:
            lost.append(entry)
    order = lambda m: (not m.sure, normalize(m.track["artist"]), normalize(m.track["title"]), m.track["path"])
    outside = [close.get(t["id"]) or Match(t, 0, None) for t in tracks]
    outside = [m for m in outside if not m.sure]
    return sorted(inside.values(), key=order), sorted(outside, key=lambda m: (m.score > 0, *order(m)[1:])), lost
