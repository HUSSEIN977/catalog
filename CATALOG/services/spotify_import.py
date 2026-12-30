"""Compare an exported Spotify list with the library. It only compares; nothing is downloaded."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from pathlib import Path

from rapidfuzz import fuzz, process

from database import Database
from services import albums
from services.duplicates import marks
from services.lyrics import decode
from services.metadata_tools import Change
from services.tags import clean
from utils.text import base_title, format_duration, normalize, parse_year, split_artists, title_case

OWNED, POSSIBLE, MISSING = "owned", "possible", "missing"
SURE, MAYBE = 88, 62
_HEADERS = {
    "uri": ("trackuri", "spotifyuri", "uri", "spotifyid", "trackid", "id"),
    "title": ("trackname", "title", "track", "name", "song", "songname"),
    "artist": ("artistnames", "artistname", "artists", "artist"),
    "album": ("albumname", "album", "albumtitle"),
    "date": ("releasedate", "albumreleasedate", "albumdate", "year", "releaseyear", "date"),
    "duration": ("durationms", "trackdurationms", "duration", "length", "time"),
    "genre": ("genres", "genre", "artistgenres"),
    "mood": ("mood", "moods", "feeling"),
    "energy": ("energy",), "valence": ("valence", "happiness", "positivity"), "dance": ("danceability", "dance"),
    "instrumental": ("instrumentalness",),
}
MOODS = ("Party", "Happy", "Energetic", "Intense", "Chill", "Moody", "Relaxed", "Calm", "Mellow", "Sad")
_CAPITALS = {"r&b": "R&B", "edm": "EDM", "uk": "UK", "us": "US", "idm": "IDM", "ccm": "CCM", "dnb": "DnB"}


def _seconds(value: str, header: str) -> float | None:
    value = value.strip()
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", value):
        total = 0
        for part in value.split(":"):
            total = total * 60 + int(part)
        return float(total)
    try:
        number = float(value)
    except ValueError:
        return None
    return (number / 1000 if header.endswith("ms") or number > 10_000 else number) or None


def _part(value: str) -> float | None:
    """A measure from 0 to 1. Some exports write it from 0 to 100."""
    try:
        number = float(value.replace(",", "."))
    except ValueError:
        return None
    return number / 100 if number > 1 else number


def mood(entry: dict) -> str:
    """The mood the list names, or one worked out from Spotify's measures of energy, positivity and dancing."""
    if entry["mood"]:
        return title_case(re.split(r"[,;|]", entry["mood"])[0].strip())
    energy, positive, dance, instrumental = (_part(entry[k]) for k in ("energy", "valence", "dance", "instrumental"))
    if energy is None or positive is None:
        return ""
    if (dance or 0) >= .72 and energy >= .6:
        return "Party"
    if positive >= .6 and energy >= .5:
        return "Happy"
    if energy >= .7:
        return "Energetic" if positive >= .35 else "Intense"
    if energy >= .45:
        return "Chill" if positive >= .4 else "Moody"
    if positive >= .45:
        return "Relaxed"
    if (instrumental or 0) > .5:
        return "Calm"
    return "Mellow" if positive >= .25 else "Sad"


def read_csv(path: Path | str) -> tuple[list[dict], int]:
    """The songs in the file, and how many rows had no title or artist."""
    path = Path(path)
    if path.stat().st_size > 100_000_000:
        raise ValueError("This file is too large to be a song list.")
    text = decode(path.read_bytes())
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    headers = [normalize(h) for h in next(rows, [])]
    columns = {}
    for name, options in _HEADERS.items():
        place = next((headers.index(o) for o in options if o in headers), None)
        if place is not None:
            columns[name] = place
    if "title" not in columns or "artist" not in columns:
        raise ValueError("This file needs a column for the track name and one for the artist name.")
    songs, skipped = [], 0
    for row in rows:
        if not any(cell.strip() for cell in row):
            continue
        entry = {name: row[place].strip() if (place := columns.get(name)) is not None and place < len(row) else ""
                 for name in _HEADERS}
        if not entry["title"] or not entry["artist"]:
            skipped += 1
            continue
        entry["duration"] = _seconds(entry["duration"], headers[columns["duration"]]) if entry["duration"] else None
        entry["mood"] = mood(entry)
        for measure in ("energy", "valence", "dance", "instrumental"):
            del entry[measure]
        songs.append(entry)
    return songs, skipped


def load(db: Database, path: Path | str, add: bool = False) -> tuple[int, int]:
    """Replace the saved list with this file, or add the file to it. Your decisions about songs in it are kept."""
    songs, skipped = read_csv(path)
    if not songs:
        raise ValueError("No songs were found in this file.")
    identity = lambda e: e["uri"] or "|".join(normalize(e[k]) for k in ("title", "artist", "album"))
    decided = {identity(r): r for r in db.all("SELECT * FROM spotify WHERE decided=1")}
    read = len(songs)
    if add:
        new = {identity(s) for s in songs}
        songs = [r for r in db.all("SELECT * FROM spotify ORDER BY id") if identity(r) not in new] + songs
    by_uri, by_name = {}, {}
    with db.write() as con:
        con.execute("DELETE FROM spotify")
        for number, song in enumerate(songs, 1):
            name = (normalize(song["title"]), normalize(split_artists(song["artist"])[0] if split_artists(song["artist"]) else song["artist"]))
            twin = by_uri.get(song["uri"]) if song["uri"] else None
            twin = twin or by_name.get(name)
            by_name.setdefault(name, number)
            if song["uri"]:
                by_uri.setdefault(song["uri"], number)
            old = decided.get(identity(song), {})
            con.execute("INSERT INTO spotify VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (number, song["uri"], song["title"], song["artist"], song["album"], song["date"], song["duration"],
                         song["genre"], twin, old.get("track_id"), old.get("score", 0), old.get("state", MISSING),
                         old.get("decided", 0), song["mood"]))
        con.execute("INSERT INTO settings VALUES ('spotify_file',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(path),))
    return read, skipped


def score(entry: dict, track: dict, artist_penalty: int = 0) -> int:
    """0 to 100: how sure it is that the library track is this song."""
    first, second = normalize(base_title(entry["title"])), normalize(base_title(track["title"]))
    if re.findall(r"\d+", first) != re.findall(r"\d+", second):
        return 0
    value = max(fuzz.ratio(normalize(entry["title"]), normalize(track["title"])), fuzz.ratio(first, second) - 2)
    if min(len(first), len(second)) < 5 and first != second:
        return 0
    difference = marks(entry) ^ marks(track)
    value -= 18 if difference - {"remaster"} else 4 if difference else 0
    if entry["duration"] and track["duration"]:
        gap = abs(entry["duration"] - track["duration"])
        value -= 0 if gap <= 3 else 5 if gap <= 8 else min(30, 8 + gap / 2)
    else:
        value -= 4
    if entry["album"] and track["album"] and fuzz.ratio(normalize(base_title(entry["album"])), normalize(base_title(track["album"]))) < 80:
        value -= 3
    return max(0, min(100, round(value - artist_penalty)))


class Finder:
    """Looks songs up in the library by artist and title."""

    def __init__(self, tracks: list[dict]):
        self.by_artist, self.by_title, self.near = defaultdict(list), defaultdict(list), {}
        for track in tracks:
            if track["title"]:
                self.by_title[normalize(base_title(track["title"]))].append(track)
                for name in {normalize(n) for n in split_artists(track["artist"])}:
                    self.by_artist[name].append(track)
        self.names = list(self.by_artist)

    def matches(self, entry: dict) -> list[tuple[int, dict]]:
        """Every track that could be this song, with its score."""
        by_artist, near = self.by_artist, self.near
        wanted = [normalize(n) for n in split_artists(entry["artist"])]
        if len(wanted) == 1 and "," in entry["artist"] and wanted[0] not in by_artist:
            wanted += [normalize(n) for n in entry["artist"].split(",") if n.strip()]     # some exports use commas
        candidates = {}
        for name in wanted:
            for track in by_artist.get(name, ()):
                candidates[track["id"]] = (track, 0)
            if name not in by_artist:
                if name not in near:
                    near[name] = process.extractOne(name, self.names, scorer=fuzz.ratio, score_cutoff=85) if len(name) > 4 else None
                if near[name]:
                    for track in by_artist[near[name][0]]:
                        candidates.setdefault(track["id"], (track, 8))
        for track in self.by_title.get(normalize(base_title(entry["title"])), ()):
            candidates.setdefault(track["id"], (track, 32))                                  # same title, other artist
        return [(score(entry, track, penalty), track) for track, penalty in candidates.values()]


def compare(db: Database, cancel, progress=lambda *_: None) -> None:
    """Find the best library track for every song you have not decided yourself."""
    finder = Finder(albums.tracks(db))
    entries, results = db.all("SELECT * FROM spotify WHERE decided=0"), []
    for done, entry in enumerate(entries, 1):
        if cancel.is_set():
            return
        if done % 100 == 0:
            progress(done, len(entries), "Comparing with your library")
        best = max(((value, -track["id"], track) for value, track in finder.matches(entry)), key=lambda c: c[:2], default=(0, 0, None))
        state = OWNED if best[0] >= SURE else POSSIBLE if best[0] >= MAYBE else MISSING
        results.append((best[2]["id"] if state != MISSING else None, best[0] if state != MISSING else 0, state, entry["id"]))
    with db.write() as con:
        con.executemany("UPDATE spotify SET track_id=?, score=?, state=? WHERE id=? AND decided=0", results)
        con.execute("UPDATE spotify SET state='missing', score=0, decided=0 WHERE state<>'missing' AND track_id IS NULL")


def differences(entry: dict, track: dict | None) -> list[str]:
    """What the list and your file disagree about."""
    if track is None:
        return []
    found = []
    if normalize(entry["title"]) != normalize(track["title"]):
        found.append(f"Title: {track['title']}")
    if {normalize(n) for n in split_artists(entry["artist"])} != {normalize(n) for n in split_artists(track["artist"])}:
        found.append(f"Artist: {', '.join(split_artists(track['artist']))}")
    if entry["album"] and normalize(entry["album"]) != normalize(track["album"]):
        found.append(f"Album: {track['album'] or 'empty'}")
    year = parse_year(entry["date"])
    if year and year != track["year"]:
        found.append(f"Year: {track['year'] or 'empty'}, list says {year}")
    if entry["duration"] and track["duration"] and abs(entry["duration"] - track["duration"]) > 5:
        found.append(f"Length: {format_duration(track['duration'])}, list says {format_duration(entry['duration'])}")
    return found


def entries(db: Database) -> list[dict]:
    """The whole list, each song with its library track and what differs."""
    tracks = {t["id"]: t for t in albums.tracks(db)}
    result = db.all("SELECT * FROM spotify ORDER BY id")
    copies = Counter(r["duplicate_of"] for r in result if r["duplicate_of"])
    for entry in result:
        entry["track"] = tracks.get(entry["track_id"])
        entry["repeated"] = bool(entry["duplicate_of"] or copies[entry["id"]])
        entry["differences"] = differences(entry, entry["track"])
    return result


def decide(db: Database, ids: list[int], same: bool) -> None:
    """Confirm or reject the suggested tracks."""
    with db.write() as con:
        for entry in ids:
            con.execute("UPDATE spotify SET state='owned', decided=1 WHERE id=? AND track_id IS NOT NULL" if same else
                        "UPDATE spotify SET state='missing', track_id=NULL, score=0, decided=1 WHERE id=?", (entry,))


def genre_name(text: str) -> str:
    """The first, most fitting genre: 'vocal jazz,big band' -> 'Vocal Jazz'."""
    first = re.split(r"[,;|]", text)[0].strip()
    return " ".join(_CAPITALS.get(word.lower(), word) for word in title_case(first).split())


def suggestions(db: Database) -> list[Change]:
    """Fill empty genres, dates and albums from the list. The review window decides what is written."""
    result, seen = [], set()
    for entry in entries(db):
        track = entry["track"]
        if entry["state"] != OWNED or track is None:
            continue
        for name, value in (("genre", genre_name(entry["genre"])), ("date", entry["date"]), ("album", entry["album"])):
            if value and not track[name] and (track["id"], name) not in seen:
                seen.add((track["id"], name))
                result.append(Change(track, name, value, "Spotify list", entry["score"]))
    return result


CERTAIN = 92                  # from here on a different value is ticked for you; below it you decide


def details(db: Database) -> list[Change]:
    """Everything the list knows better than your files: empty fields to fill and values to correct. Writes nothing."""
    rows = defaultdict(list)
    for entry in entries(db):
        if entry["state"] == OWNED and entry["track"]:
            rows[entry["track"]["id"]].append(entry)
    result = []
    for found in rows.values():
        track = found[0]["track"]
        # A song can be listed on several albums. The row for the album you have speaks for the song.
        best = max(found, key=lambda e: (e["decided"], normalize(e["album"]) == normalize(track["album"]), e["score"], -e["id"]))
        genre = genre_name(best["genre"]) or next((genre_name(e["genre"]) for e in found if e["genre"]), "")
        known = {normalize(g) for e in found for g in re.split(r"[,;|]", e["genre"])}
        for name, value in (("title", best["title"]), ("artist", best["artist"]), ("album", best["album"]),
                            ("date", best["date"]), ("genre", genre)):
            try:
                value = clean(name, value)
            except ValueError:
                continue                                  # not a date
            now = track[name]
            if not value or value == now:
                continue
            if name == "genre" and now and normalize(now) in known:
                continue                                  # yours is one of the genres in the list
            if name == "date" and now and (value == f"{now}-01-01" or now.startswith(value)):
                continue                                  # the list only knows the year, or less than the file
            result.append(Change(track, name, value, "Your CSV", best["score"],
                                 ticked=not now or bool(best["decided"]) or best["score"] >= CERTAIN))
    result.sort(key=lambda c: (list(_ORDER).index(c.field), c.current is None, normalize(c.track["artist"]), c.track["path"]))
    return result


_ORDER = ("title", "artist", "album", "genre", "date")      # what deserves a look comes first


def save_missing(db: Database, path: Path | str) -> int:
    rows = [e for e in entries(db) if e["state"] == MISSING and not e["duplicate_of"]]
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(["Track Name", "Artist Name(s)", "Album Name", "Release Date", "Duration", "Track URI"])
        out.writerows([e["title"], e["artist"], e["album"], e["date"], format_duration(e["duration"]) if e["duration"] else "", e["uri"]]
                      for e in rows)
    return len(rows)
