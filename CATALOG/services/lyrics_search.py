"""Find lyrics on LRCLIB, a free community lyrics service with an open API for music programs."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlencode

from rapidfuzz import fuzz

from database import Database
from services import albums, lyrics
from services.http_client import DAY, Cancelled, HttpClient, NetworkError
from services.spotify_import import score
from utils.text import base_title, normalize, split_artists

API = "https://lrclib.net/api/search?"
_KEEP = ("trackName", "artistName", "albumName", "duration", "instrumental", "plainLyrics", "syncedLyrics")
SURE, MAYBE = 90, 75
CLOSE = 3                 # seconds of difference in length before the line times may be off


@dataclass
class Found:
    track: dict
    title: str
    artist: str
    album: str
    duration: float | None
    text: str
    synced: bool
    score: int
    ticked: bool = False

    @property
    def gap(self) -> float | None:
        return abs(self.duration - self.track["duration"]) if self.duration and self.track["duration"] else None

    @property
    def sure(self) -> bool:
        return self.score >= SURE and self.gap is not None and (self.gap <= CLOSE or not self.synced)


def _has_words(text: str | None) -> bool:
    return bool(text) and any(line.text for line in lyrics.parse(text).lines)


def _judge(track: dict, item: dict) -> int:
    entry = {"title": item.get("trackName") or "", "artist": item.get("artistName") or "",
             "album": item.get("albumName") or "", "duration": item.get("duration")}
    theirs, ours = normalize(entry["artist"]), [normalize(n) for n in split_artists(track["artist"])]
    if any(name == theirs or (len(name) > 3 and name in theirs) for name in ours):
        penalty = 0
    else:
        penalty = 6 if any(fuzz.ratio(name, theirs) >= 85 for name in ours) else 35
    return score(entry, track, penalty)


def search(http: HttpClient, track: dict, title: str = "", artist: str = "", cancel=None,
           max_age: float = 30 * DAY) -> list[Found]:
    """Lyrics for one song, best first. Only the title and artist are sent."""
    title = title or base_title(track["title"])
    artist = artist or next(iter(split_artists(track["artist"])), "")
    if not title:
        return []

    def trim(data):
        """Answers can hold 20 full versions; five good ones are enough to remember."""
        items = [{k: i.get(k) for k in _KEEP} for i in data if i.get("plainLyrics") or i.get("syncedLyrics")]
        items.sort(key=lambda i: (_judge(track, i), bool(i["syncedLyrics"])), reverse=True)
        return items[:5]

    # The length is part of the address so that two versions of a song do not share a trimmed answer.
    query = {"track_name": title, "artist_name": artist}
    url = API + urlencode(query) + f"#{round(track['duration'] or 0)}"
    http.allow("online_lyrics")
    found = []
    for item in http.get_json(url, cancel, max_age, trim=trim) or []:
        # Some timed lyrics on LRCLIB hold only times and no words.
        timed = item["syncedLyrics"] if _has_words(item["syncedLyrics"]) else ""
        text = timed or item["plainLyrics"]
        if not _has_words(text):
            continue
        found.append(Found(track, item["trackName"] or "", item["artistName"] or "", item["albumName"] or "",
                           item["duration"], text, bool(timed), _judge(track, item)))
    # Synced lyrics win over slightly better matching plain ones, if their times can fit.
    found.sort(key=lambda f: f.score + (5 if f.synced and (f.gap or 0) <= CLOSE else 0), reverse=True)
    return found


def waiting(db: Database) -> dict[str, list[dict]]:
    """Songs without lyrics: never checked, found but not saved yet, and checked without a result (oldest first)."""
    known = {r["track_id"]: r for r in db.all("SELECT * FROM lyrics_lookups")}
    songs = {"new": [], "found": [], "none": []}
    for track in albums.tracks(db, "lyrics"):
        row = known.get(track["id"])
        songs["new" if row is None else "found" if row["found"] else "none"].append(track)
    songs["none"].sort(key=lambda t: known[t["id"]]["at"])
    return songs


def remember(db: Database, track: dict, found: bool) -> None:
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO lyrics_lookups SELECT id, ?, ? FROM tracks WHERE id=?",
                    (time.time(), int(found), track["id"]))


def find_many(http: HttpClient, tracks: list[dict], cancel, progress=lambda *_: None, checked_one=lambda *_: None,
              workers: int = 1, max_age: float = 30 * DAY) -> tuple[list[Found], int, str]:
    """The best lyrics for each song, how many songs were checked, and why it ended early if it did.

    Several songs can wait for their answers at once; the pause between requests stays the same.
    """
    result, checked, failures, stopped = [], 0, 0, threading.Event()

    def look(track):
        if cancel.is_set() or stopped.is_set():
            raise Cancelled
        return search(http, track, cancel=cancel, max_age=max_age)

    with ThreadPoolExecutor(workers) as pool:
        answers = [pool.submit(look, track) for track in tracks]
        for number, (track, answer) in enumerate(zip(tracks, answers), 1):
            try:
                options = answer.result()
            except Cancelled:
                break
            except NetworkError as error:
                failures += 1
                if failures == 3:
                    stopped.set()
                    result.sort(key=lambda f: (-f.ticked, -f.score))
                    return result, checked, str(error)
                continue
            except BaseException:
                stopped.set()
                raise
            failures = 0
            checked += 1
            good = bool(options) and options[0].score >= MAYBE
            if good:
                options[0].ticked = options[0].sure
                result.append(options[0])
            checked_one(track, good)
            progress(number, len(tracks), track["title"] or "")
    result.sort(key=lambda f: (-f.ticked, -f.score))
    return result, checked, ""
