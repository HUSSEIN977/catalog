"""What each album still needs before it is ready for the player. Reads the catalog only."""
from __future__ import annotations

from database import Database
from services import albums, metadata_tools, spotify_import

JOBS = {
    "numbers": "Track numbers to fix",
    "genres": "Genres and dates to fill from your Spotify list",
    "artwork": "Covers to find",
    "lyrics": "Lyrics to find",
    "duplicates": "Duplicates to compare",
}
_NUMBER_NOTES = ("Track number looks like a playlist position", "Track number is higher than the number of tracks")


def unresolved(groups: list) -> list:
    """Duplicate groups where more than one copy would still be kept."""
    return [g for g in groups if sum(not t["leave_out"] for t in g.tracks) > 1]


def board(db: Database, groups: list | None = None) -> dict[str, list[dict]]:
    """Job -> its albums, those with the most songs first. Without duplicate groups, nothing is called ready yet."""
    songs = albums.tracks(db)
    home = {t["id"]: t["album_id"] for t in songs}
    notes = metadata_tools.issues(db)
    no_lyrics = {r["track_id"] for r in db.all("SELECT track_id FROM lyrics_lookups WHERE found=0")}
    wanted = {
        "numbers": set() if db.setting("track_numbers") != "1" else {home[i] for i, found in notes.items() if any(n in _NUMBER_NOTES for n in found)},
        "genres": {c.track["album_id"] for c in spotify_import.suggestions(db)},
        "artwork": {t["album_id"] for t in songs if not t["art_hash"]},
        # Songs that were looked up without a result are done: there is nothing more to find for now.
        "lyrics": {t["album_id"] for t in songs
                   if not t["has_lyrics"] and not t["lyrics_file"] and t["id"] not in no_lyrics},
        "duplicates": {t["album_id"] for g in unresolved(groups or []) for t in g.tracks},
    }
    for row in db.all("SELECT * FROM left_alone"):
        wanted.get(row["job"], set()).discard(row["album_id"])
    everything = sorted(albums.albums(db), key=lambda a: -a["track_count"])
    for album in everything:
        if album["selected_id"]:
            wanted["artwork"].discard(album["id"])
    result = {job: [a for a in everything if a["id"] in ids] for job, ids in wanted.items()}
    busy = set().union(*wanted.values())
    result["ready"] = [a for a in everything if a["id"] not in busy] if groups is not None else []
    return result


def leave_alone(db: Database, album_id: int, job: str) -> None:
    """Take an album off one shelf for good, without changing anything in it."""
    with db.write() as con:
        con.execute("INSERT OR IGNORE INTO left_alone VALUES (?,?)", (album_id, job))


def left_alone(db: Database) -> int:
    return db.value("SELECT COUNT(*) FROM left_alone") or 0


def bring_back(db: Database) -> None:
    with db.write() as con:
        con.execute("DELETE FROM left_alone")
