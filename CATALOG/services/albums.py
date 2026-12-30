"""Group tracks into albums, and the library queries the UI needs."""
from __future__ import annotations

import time
from collections import Counter, defaultdict

import config
from database import Database
from utils.text import normalize, split_artists

VARIOUS = {normalize(n) for n in ("Various Artists", "Various", "VA", "V.A.")}


def _groups(tracks: list[dict]) -> list[list[dict]]:
    """Tracks sharing an album title belong together when they share any credited artist.

    'Kanye West' and 'Twista;Kanye West' are one album; two unrelated 'Greatest Hits' are not.
    An album-artist tag, when present, decides on its own.
    """
    groups: list[tuple[set, list]] = []
    for track in tracks:
        names = split_artists(track["album_artist"]) or split_artists(track["artist"])
        if track["compilation"] and not track["album_artist"]:
            names = ["Various Artists"]
        keys = {normalize(n) for n in names} or {""}
        merged = [track]
        remaining = []
        for group_keys, members in groups:
            if group_keys & keys:
                keys |= group_keys
                merged = members + merged
            else:
                remaining.append((group_keys, members))
        groups = remaining + [(keys, merged)]
    return [members for _, members in groups]


def _lead_artist(members: list[dict]) -> str:
    tagged = Counter(t["album_artist"] for t in members if split_artists(t["album_artist"]))
    if tagged:
        return split_artists(tagged.most_common(1)[0][0])[0]
    if any(t["compilation"] for t in members):
        return "Various Artists"
    names, credits, leads = {}, Counter(), Counter()
    for track in members:
        for position, name in enumerate(split_artists(track["artist"])):
            key = normalize(name)
            names.setdefault(key, name)
            credits[key] += 1
            leads[key] += position == 0
    if not credits:
        return "Unknown artist"
    return names[max(credits, key=lambda k: (credits[k], leads[k]))]


def regroup(db: Database) -> None:
    """Rebuild album membership, keeping album ids so artwork choices survive a rescan."""
    by_title: dict[str, list[dict]] = defaultdict(list)
    for track in db.all("SELECT id, album_id, album, album_artist, artist, year, compilation, "
                        "scanned_at FROM tracks WHERE album IS NOT NULL AND error IS NULL ORDER BY path"):
        by_title[normalize(track["album"])].append(track)
    known = {row["key"]: row["id"] for row in db.all("SELECT id, key FROM albums")}
    keys_by_id = {v: k for k, v in known.items()}

    albums = {}
    for title_key, tracks in by_title.items():
        for members in _groups(tracks):
            artist = _lead_artist(members)
            albums.setdefault(f"{normalize(artist)}|{title_key}", (artist, []))[1].extend(members)

    with db.write() as con:
        con.execute("UPDATE tracks SET album_id=NULL WHERE album IS NULL OR error IS NOT NULL")
        claimed: set[int] = set()
        for key, (artist, members) in albums.items():
            title = Counter(t["album"] for t in members).most_common(1)[0][0]
            years = [t["year"] for t in members if t["year"]]
            year = Counter(years).most_common(1)[0][0] if years else None
            compilation = int(normalize(artist) in VARIOUS)
            scanned = max(t["scanned_at"] for t in members)
            album_id = known.get(key)
            if album_id is None:
                # The lead artist or title changed: carry the old album over if nothing else owns it.
                previous = Counter(t["album_id"] for t in members if t["album_id"])
                for candidate, _ in previous.most_common():
                    if candidate not in claimed and keys_by_id.get(candidate) not in albums:
                        album_id = candidate
                        break
            if album_id is None:
                album_id = con.execute(
                    "INSERT INTO albums (key,title,artist,year,compilation,scanned_at) "
                    "VALUES (?,?,?,?,?,?)", (key, title, artist, year, compilation, scanned)).lastrowid
            else:
                con.execute("UPDATE albums SET key=?,title=?,artist=?,year=?,compilation=?,scanned_at=? "
                            "WHERE id=?", (key, title, artist, year, compilation, scanned, album_id))
            claimed.add(album_id)
            con.executemany("UPDATE tracks SET album_id=? WHERE id=? AND album_id IS NOT ?",
                            [(album_id, t["id"], album_id) for t in members])
        con.execute("DELETE FROM albums WHERE id NOT IN (SELECT album_id FROM tracks WHERE album_id "
                    "IS NOT NULL) AND id NOT IN (SELECT album_id FROM album_artwork)")


# Library queries ----------------------------------------------------------
LIVE = "t.missing=0 AND t.error IS NULL"
_DUPLICATES = ("t.match_key IN (SELECT match_key FROM tracks WHERE missing=0 AND error IS NULL "
               "AND match_key IS NOT NULL GROUP BY match_key HAVING COUNT(*)>1)")
FILTERS: dict[str, tuple[str, str]] = {
    "all": ("All songs", LIVE),
    "any": ("Missing any tag", f"{LIVE} AND (t.title IS NULL OR t.artist IS NULL OR t.album IS NULL OR "
            "t.album_artist IS NULL OR t.track_no IS NULL OR t.year IS NULL OR t.genre IS NULL)"),
    "title": ("Missing title", f"{LIVE} AND t.title IS NULL"),
    "artist": ("Missing artist", f"{LIVE} AND t.artist IS NULL"),
    "album": ("Missing album", f"{LIVE} AND t.album IS NULL"),
    "album_artist": ("Missing album artist", f"{LIVE} AND t.album_artist IS NULL"),
    "track_no": ("Missing track number", f"{LIVE} AND t.track_no IS NULL"),
    "year": ("Missing release date", f"{LIVE} AND t.year IS NULL"),
    "genre": ("Missing genre", f"{LIVE} AND t.genre IS NULL"),
    "artwork": ("Missing artwork", f"{LIVE} AND t.art_hash IS NULL"),
    "lowres": ("Low resolution artwork", f"{LIVE} AND t.art_hash IS NOT NULL AND "
               f"MIN(t.art_width, t.art_height) < {config.LOW_RES_ARTWORK}"),
    "lyrics": ("Missing lyrics", f"{LIVE} AND t.has_lyrics=0 AND t.lyrics_file IS NULL"),
    "duplicates": ("Possible duplicates", f"{LIVE} AND {_DUPLICATES}"),
    "errors": ("Unreadable files", "t.missing=0 AND t.error IS NOT NULL"),
    "gone": ("Files no longer found",
             "t.missing=1 AND t.path NOT IN (SELECT path FROM removed WHERE restored=0)"),
}
COMPLETENESS_FIELDS = ("title", "artist", "album", "album_artist", "track_no", "year", "genre", "artwork")


def _where(db: Database, name: str) -> str:
    sql = FILTERS[name][1]
    return sql.replace("t.track_no IS NULL OR ", "") if name == "any" and db.setting("track_numbers") != "1" else sql


def tracks(db: Database, filter_name: str = "all") -> list[dict]:
    order = "t.match_key, t.path" if filter_name == "duplicates" else "t.artist COLLATE NOCASE, t.album COLLATE NOCASE, t.disc_no, t.track_no, t.path"
    return db.all(f"SELECT t.* FROM tracks t WHERE {_where(db, filter_name)} ORDER BY {order}")


def album_tracks(db: Database, album_id: int) -> list[dict]:
    return db.all(f"SELECT t.* FROM tracks t WHERE t.album_id=? AND {LIVE} "
                  "ORDER BY t.disc_no, t.track_no, t.path", (album_id,))


_ALBUMS = f"""
SELECT a.id, a.title, a.artist, a.year, a.compilation, a.scanned_at, a.selected_id,
       COUNT(t.id) AS track_count, SUM(t.duration) AS duration, MAX(t.art_hash) AS embedded_hash,
       COUNT(DISTINCT t.art_hash) AS art_versions,
       COALESCE((SELECT w.sha256 FROM album_artwork aw JOIN artwork w ON w.id=aw.artwork_id
                 WHERE aw.id=a.selected_id), MAX(t.art_hash)) AS cover
FROM albums a JOIN tracks t ON t.album_id=a.id AND {LIVE}
"""


def _with_color(sql: str) -> str:
    return f"SELECT x.*, c.color FROM ({sql}) x LEFT JOIN covers c ON c.hash=x.cover"


def albums(db: Database) -> list[dict]:
    return db.all(_with_color(_ALBUMS + " GROUP BY a.id") +
                  " ORDER BY x.artist COLLATE NOCASE, x.year, x.title COLLATE NOCASE")


def recent_albums(db: Database, limit: int = 12) -> list[dict]:
    return db.all(_with_color(_ALBUMS + " GROUP BY a.id") + " ORDER BY x.scanned_at DESC, x.id DESC LIMIT ?",
                  (limit,))


def album(db: Database, album_id: int) -> dict | None:
    return db.one(_with_color(_ALBUMS + " WHERE a.id=? GROUP BY a.id"), (album_id,))


def dashboard(db: Database) -> dict:
    count = lambda name: db.value(f"SELECT COUNT(*) FROM tracks t WHERE {_where(db, name)}")
    totals = db.one(f"SELECT COUNT(*) tracks, COALESCE(SUM(size),0) size, COALESCE(SUM(duration),0) duration "
                    f"FROM tracks t WHERE {LIVE}")
    artists, genres = set(), set()
    for row in db.connection.execute(f"SELECT DISTINCT artist FROM tracks t WHERE {LIVE}"):
        artists.update(normalize(n) for n in split_artists(row[0])[:1])
    for row in db.connection.execute(f"SELECT DISTINCT genre FROM tracks t WHERE {LIVE}"):
        genres.update(normalize(n) for n in split_artists(row[0]))
    counts = {name: count(name) for name in FILTERS}
    total = totals["tracks"]
    filled = [1 - counts[f] / total for f in COMPLETENESS_FIELDS if f != "track_no" or db.setting("track_numbers") == "1"] if total else []
    return {
        **totals, "artists": len(artists), "genres": len(genres), "counts": counts,
        "albums": db.value(f"SELECT COUNT(DISTINCT album_id) FROM tracks t WHERE {LIVE}"),
        "formats": db.all(f"SELECT format, COUNT(*) count, SUM(size) size FROM tracks t WHERE {LIVE} "
                          "GROUP BY format ORDER BY count DESC"),
        "completeness": sum(filled) / len(filled) if filled else 0,
        "generated_at": time.time(),
    }
