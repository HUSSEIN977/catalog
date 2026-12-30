"""Match an album's files to a MusicBrainz release and suggest tags. Nothing here writes to files."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from database import Database
from services import albums
from services.artwork_providers.base import Release
from services.artwork_providers.musicbrainz import MusicBrainzProvider
from services.http_client import DAY, Cancelled, HttpClient, NetworkError
from services.metadata_tools import Change, save_proposals
from utils.text import base_title, normalize, parse_year

API = "https://musicbrainz.org/ws/2/release/"
ACCEPT = 72         # below this a title is not considered the same track


@dataclass
class RemoteTrack:
    disc: int
    discs: int
    number: int
    total: int
    title: str
    length: float | None


@dataclass
class Match:
    release: Release
    album_artist: str
    date: str
    original_date: str
    genre: str
    tracks: list[RemoteTrack]
    pairs: list[tuple[dict, RemoteTrack | None, int]] = field(default_factory=list)   # file, track, score
    score: int = 0

    @property
    def matched(self) -> int:
        return sum(remote is not None for _, remote, _ in self.pairs)


def track_score(local: dict, remote: RemoteTrack) -> int:
    mine = local["title"] or local["path"].replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    score = max(fuzz.ratio(normalize(mine), normalize(remote.title)),
                fuzz.ratio(normalize(base_title(mine)), normalize(base_title(remote.title))) - 3)
    if local["duration"] and remote.length:
        gap = abs(local["duration"] - remote.length)
        score -= 0 if gap <= 5 else 6 if gap <= 15 else 15 if gap <= 40 else 30
    return max(0, round(score))


def pair_tracks(local: list[dict], remote: list[RemoteTrack]) -> list[tuple[dict, RemoteTrack | None, int]]:
    """Best one-to-one pairing, highest scores first."""
    options = sorted(((track_score(l, r), i, j) for i, l in enumerate(local) for j, r in enumerate(remote)),
                     key=lambda o: (-o[0], o[1], o[2]))
    chosen, used = {}, set()
    for score, i, j in options:
        if score < ACCEPT:
            break
        if i not in chosen and j not in used:
            chosen[i] = (remote[j], score)
            used.add(j)
    return [(l, *chosen.get(i, (None, 0))) for i, l in enumerate(local)]


class MetadataMatcher:
    def __init__(self, db: Database, http: HttpClient):
        self.db, self.http = db, http
        self.provider = MusicBrainzProvider(http)

    def releases(self, artist: str, album: str, tracks: list[dict], cancel=None) -> list[Release]:
        """Likely releases, best first: right name, official, big enough, and from the same year."""
        self.http.allow("online_tags")
        page = self.provider.find_releases(artist, album, "", 0, cancel)
        years = {str(t["year"]) for t in tracks if t["year"]}

        def rank(release: Release):
            return (release.confidence + (4 if release.year in years else 0)
                    - (0 if release.status == "Official" else 8)
                    - (15 if release.track_count < len(tracks) else 0))

        return sorted((r for r in page.releases if r.confidence >= 55), key=lambda r: (-rank(r), r.date or "9999"))

    def match(self, release: Release, tracks: list[dict], cancel=None) -> Match:
        self.http.allow("online_tags")
        data = self.http.get_json(f"{API}{release.id}?inc=recordings+artist-credits+release-groups+genres&fmt=json",
                                  cancel, max_age=30 * DAY) or {}
        group = data.get("release-group") or {}
        genres = sorted((group.get("genres") or []) + (data.get("genres") or []), key=lambda g: -g.get("count", 0))
        media = data.get("media") or []
        remote = []
        for disc in media:
            entries = disc.get("tracks") or []
            for track in entries:
                length = track.get("length") or (track.get("recording") or {}).get("length")
                remote.append(RemoteTrack(int(disc.get("position", 1)), len(media), int(track.get("position", 0)),
                                          int(disc.get("track-count", len(entries))), track.get("title", ""),
                                          length / 1000 if length else None))
        result = Match(release, release.artist, data.get("date", "") or release.date,
                       group.get("first-release-date", ""), genres[0]["name"].title() if genres else "", remote)
        result.pairs = pair_tracks(tracks, remote)
        found = [score for _, track, score in result.pairs if track]
        coverage = sum(found) / len(tracks) if tracks else 0
        result.score = round(coverage * 0.7 + release.confidence * 0.3)
        return result

    @staticmethod
    def suggest(match: Match) -> list[Change]:
        """Changes for matched files. Existing text is only filled in, never argued with."""
        changes = []
        for local, remote, score in match.pairs:
            if remote is None:
                continue
            sure = min(match.score, score)

            def add(name, value):
                if value and value != local[name]:
                    changes.append(Change(local, name, value, "MusicBrainz", sure, sure >= 80))

            add("track_no", remote.number)
            add("track_total", remote.total)
            add("disc_no", remote.disc)
            add("disc_total", remote.discs)
            if not local["album_artist"]:
                add("album_artist", match.album_artist)
            if not local["genre"]:
                add("genre", match.genre)
            if not local["title"]:
                add("title", remote.title)
            if not parse_year(local["date"]):
                add("date", match.original_date or match.date)
        return changes

    def best(self, artist: str, album: str, tracks: list[dict], cancel=None, tries: int = 2) -> Match | None:
        best = None
        for release in self.releases(artist, album, tracks, cancel)[:tries]:
            found = self.match(release, tracks, cancel)
            if best is None or found.score > best.score:
                best = found
            if best.score >= 92:
                break
        return best

    def lookup_many(self, album_ids: list[int], cancel, progress=lambda *_: None, again: bool = False) -> dict:
        """Queue of lookups. Suggestions are saved as it goes, so it can be stopped and continued."""
        totals = {"found": 0, "unsure": 0, "failed": 0, "skipped": 0, "last_error": ""}
        in_a_row = 0
        for index, album_id in enumerate(album_ids, 1):
            if cancel.is_set():
                break
            album = albums.album(self.db, album_id)
            if not album or (not again and self.db.value("SELECT 1 FROM lookups WHERE album_id=?", (album_id,))):
                totals["skipped"] += 1
                continue
            progress(index, len(album_ids), f"{album['artist']}: {album['title']}")
            tracks = albums.album_tracks(self.db, album_id)
            try:
                match = self.best("" if album["compilation"] else album["artist"], album["title"], tracks, cancel)
                in_a_row = 0
            except Cancelled:
                break
            except NetworkError as error:
                totals["failed"] += 1
                totals["last_error"] = str(error)
                in_a_row += 1
                if in_a_row >= 3:           # offline or the server is down: stop instead of failing them all
                    break
                continue
            good = match is not None and match.score >= 65 and match.matched > 0
            totals["found" if good else "unsure"] += 1
            if good:
                save_proposals(self.db, self.suggest(match))
            note = f"{match.release.title}, {match.release.summary()}" if good else "No confident match"
            with self.db.write() as con:
                con.execute("INSERT OR REPLACE INTO lookups VALUES (?,?,?,?)", (album_id, time.time(), int(good), note))
        return totals
