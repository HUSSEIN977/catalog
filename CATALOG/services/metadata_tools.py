"""Suggestions that need no internet: likely mistakes, capitals, and album artists."""
from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass

from database import Database
from services import albums
from utils.text import title_case

_PLACEHOLDER = re.compile(r"^(unknown( artist| album)?|untitled|track ?\d+|no (title|artist|album)|various)$", re.I)
_WEB = re.compile(r"(https?://|www\.|\.(com|net|org)\b)", re.I)


@dataclass
class Change:
    track: dict
    field: str
    value: object
    source: str
    confidence: int = 100
    ticked: bool = True

    @property
    def current(self):
        return self.track[self.field]


def issues(db: Database) -> dict[int, list[str]]:
    """Track id -> what looks wrong with its tags."""
    found: dict[int, list[str]] = defaultdict(list)
    everything = albums.tracks(db)
    numbers = db.setting("track_numbers") == "1"
    this_year = time.localtime().tm_year
    by_album: dict[int, list[dict]] = defaultdict(list)
    for track in everything:
        notes = found[track["id"]]
        if track["album_id"]:
            by_album[track["album_id"]].append(track)
        if not numbers:
            pass
        elif (track["track_no"] or 0) > 40 and not track["track_total"]:
            notes.append("Track number looks like a playlist position")
        elif track["track_total"] and (track["track_no"] or 0) > track["track_total"]:
            notes.append("Track number is higher than the number of tracks")
        if track["year"] and not 1900 <= track["year"] <= this_year + 1:
            notes.append("Release year looks wrong")
        for field, name in (("title", "Title"), ("artist", "Artist"), ("album", "Album")):
            value = track[field] or ""
            if _PLACEHOLDER.match(value.strip()):
                notes.append(f"{name} is a placeholder")
            if _WEB.search(value):
                notes.append(f"{name} contains a web address")
            if value != " ".join(value.split()):
                notes.append(f"{name} has extra spaces")
        if track["title"] and track["artist"] and re.match(
                rf"(\d+\s*[-.]\s+)?{re.escape(track['artist'])}\s+-\s+", track["title"], re.I):
            notes.append("Title repeats the artist")
    for members in by_album.values():
        places = Counter((t["disc_no"] or 1, t["track_no"]) for t in members if t["track_no"])
        years = {t["year"] for t in members if t["year"]}
        for track in members:
            if numbers and places[(track["disc_no"] or 1, track["track_no"])] > 1:
                found[track["id"]].append("Another track on this album has the same number")
            if len(years) > 1:
                found[track["id"]].append("Release years differ within the album")
    return {track: notes for track, notes in found.items() if notes}


def album_artists(db: Database, tracks: list[dict]) -> list[Change]:
    """Fill empty album artists with the artist CATALOG already files the album under."""
    names = {row["id"]: row["artist"] for row in db.all("SELECT id, artist FROM albums")}
    return [Change(t, "album_artist", names[t["album_id"]], "Album grouping") for t in tracks
            if not t["album_artist"] and t["album_id"] in names and names[t["album_id"]] != "Unknown artist"]


def capitals(tracks: list[dict]) -> list[Change]:
    changes = []
    for track in tracks:
        for field in ("title", "artist", "album", "album_artist"):
            stylised = "artist" in field and str(track[field]).isupper()      # ABBA, TUL8TE
            if track[field] and not stylised:
                better = title_case(" ".join(track[field].split()))
                if better != track[field]:
                    changes.append(Change(track, field, better, "Capital letters"))
    return changes


def save_proposals(db: Database, changes: list[Change]) -> None:
    with db.write() as con:
        con.executemany("INSERT OR REPLACE INTO proposals VALUES (?,?,?,?,?,?)",
                        [(c.track["id"], c.field, str(c.value), c.source, c.confidence, time.time()) for c in changes])


def load_proposals(db: Database) -> list[Change]:
    """Saved suggestions that would still change something."""
    from services.tags import clean
    tracks, numbers = {t["id"]: t for t in albums.tracks(db)}, db.setting("track_numbers") == "1"
    result = []
    for row in db.all("SELECT * FROM proposals"):
        track = tracks.get(row["track_id"])
        if track is None or not numbers and row["field"] in ("track_no", "track_total", "disc_no", "disc_total"):
            continue
        value = clean(row["field"], row["value"])
        if value is not None and value != track[row["field"]]:
            result.append(Change(track, row["field"], value, row["source"], row["confidence"],
                                 ticked=row["confidence"] >= 80))
    result.sort(key=lambda c: (c.track["artist"] or "", c.track["album"] or "", c.track["path"], c.field))
    return result


def drop_proposals(db: Database, pairs: list[tuple[int, str]]) -> None:
    with db.write() as con:
        con.executemany("DELETE FROM proposals WHERE track_id=? AND field=?", pairs)
