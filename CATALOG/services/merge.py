"""Bring several versions of one album together: which songs are the same, which copy stays, and what its tags become."""
from __future__ import annotations

from dataclasses import dataclass, field

from database import Database
from services import albums, duplicates
from services.metadata_tools import Change
from services.shelf import version_key
from utils.text import normalize, split_artists

_NOT_THE_SAME = {duplicates.LIVE, duplicates.VERSION, duplicates.LENGTH}
_LOSSLESS = {"FLAC", "WAV", "ALAC"}
KEEP = {"quality": "The best sound quality", "main": "The one from the main album", "remaster": "The remastered one"}


@dataclass(eq=False)
class Song:
    """One file in the merge. `copies` is shared by all files that hold the same song."""
    track: dict
    main: bool
    copies: list["Song"] = field(default_factory=list)
    keep: bool = True


def related(db: Database, album: dict) -> list[dict]:
    """Albums to merge with: other versions of this one first, then the rest of the artist's."""
    names = {normalize(n) for n in split_artists(album["artist"])}
    others = [a for a in albums.albums(db) if a["id"] != album["id"]]
    for other in others:
        other["version"] = version_key(other) == version_key(album)
        other["shared"] = bool(names & {normalize(n) for n in split_artists(other["artist"])})
    return sorted(others, key=lambda a: (not a["version"], not a["shared"], normalize(a["artist"]), normalize(a["title"])))


def sets(db: Database) -> list[list[dict]]:
    """Albums that are there in several editions, each set with the fullest edition first."""
    found: dict[str, list[dict]] = {}
    for album in albums.albums(db):
        if album["artist"] != "Unknown artist":
            found.setdefault(version_key(album), []).append(album)
    return [sorted(s, key=lambda a: (-a["track_count"], len(a["title"]))) for s in found.values() if len(s) > 1]


def same_song(a: dict, b: dict) -> bool:
    """Copies and remasters of one recording. Live, remix and other versions are songs of their own."""
    found = duplicates.compare(a, b)
    return found is not None and found[0] not in _NOT_THE_SAME


def songs(db: Database, main_id: int, other_ids: list[int], prefer: str = "quality") -> list[Song]:
    result: list[Song] = []
    for album_id in [main_id, *other_ids]:
        for track in albums.album_tracks(db, album_id):
            song = Song(track, album_id == main_id)
            twin = next((s for s in result if same_song(s.track, track)), None)
            song.copies = twin.copies if twin else []
            song.copies.append(song)
            result.append(song)
    choose(result, prefer)
    return result


def choose(found: list[Song], prefer: str) -> None:
    """Keep one copy of every song."""
    def rank(song: Song):
        track = song.track
        quality = (track["format"] in _LOSSLESS, track["bitrate"] or 0)
        remastered = "remaster" in f"{track['title']} {track['album']}".casefold()
        return {"quality": (quality, song.main), "main": (song.main, quality), "remaster": (remastered, quality)}[prefer]
    for song in found:
        best = max(song.copies, key=rank)
        song.keep = song is best


def changes(found: list[Song], title: str, artist: str, numbers: bool = True) -> list[Change]:
    """The tag changes that put every kept song on one album."""
    result = []
    for song in found:
        if not song.keep:
            continue
        wanted = {"album": title}
        if not song.main:
            if artist and artist != "Unknown artist":
                wanted["album_artist"] = artist
            twin = next((s.track for s in song.copies if s.main), None)
            if numbers and twin and twin["track_no"]:            # it takes the place of the copy on the main album
                wanted |= {k: twin[k] for k in ("track_no", "track_total", "disc_no", "disc_total") if twin[k]}
        result += [Change(song.track, name, value, "Merge") for name, value in wanted.items() if song.track[name] != value]
    return result
