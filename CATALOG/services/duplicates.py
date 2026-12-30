"""Find exact and possible duplicates. Files are only read; nothing is ever deleted."""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from database import Database
from services import albums, fingerprint
from services.file_writer import SUPPORTED, audio_hash, file_hash
from utils.text import base_title, normalize, split_artists

log = logging.getLogger(__name__)
EXACT, SAME_AUDIO, TWICE = "Identical files", "Same audio, saved twice", "Same track twice"
FORMATS, BITRATES = "Different formats", "Different bitrates"
SINGLE, ALBUMS = "Album and single versions", "Same track on different albums"
REMASTER, LIVE, VERSION = "Remaster and original", "Live and studio versions", "Different versions"
LENGTH, SOUND = "Same title, different length", "Sounds the same"
KINDS = (EXACT, SAME_AUDIO, SOUND, TWICE, FORMATS, BITRATES, SINGLE, ALBUMS, REMASTER, LIVE, VERSION, LENGTH)
LOWEST = 55

_MARKS = {
    "live": r"\blive\b|\bunplugged\b|\bin concert\b", "remaster": r"\bremaster(ed)?\b", "remix": r"\b(re)?mix\b",
    "acoustic": r"\bacoustic\b", "instrumental": r"\binstrumental\b", "demo": r"\bdemo\b",
    "edit": r"\b(radio )?edit\b", "take": r"\b(alternate )?take\b|\bsession\b", "sped": r"\b(sped up|slowed|reverb)\b",
}


@dataclass
class Group:
    kind: str
    confidence: int
    tracks: list[dict]


def marks(track: dict) -> set[str]:
    """Version words in a title. Only the part after a dash or in brackets counts, so 'Live Forever' has none."""
    title = track["title"] or ""
    notes = " ".join(re.findall(r"[(\[]([^)\]]*)[)\]]", title) + re.split(r"\s+-\s+", title)[1:])
    album = " ".join(re.findall(r"[(\[]([^)\]]*)[)\]]", track["album"] or ""))
    found = {name for name, pattern in _MARKS.items() if re.search(pattern, notes, re.I)}
    if re.search(_MARKS["live"], album, re.I) or re.match(r"live (at|in|from)\b", track["album"] or "", re.I):
        found.add("live")
    return found


def compare(a: dict, b: dict) -> tuple[str, int] | None:
    """What two tracks by a shared artist have in common, or None when they are different songs."""
    first, second = normalize(base_title(a["title"])), normalize(base_title(b["title"]))
    title = fuzz.ratio(first, second)
    digits = re.findall(r"\d+", first) != re.findall(r"\d+", second)       # Part 1 is not Part 2
    if title < 88 or digits or (min(len(first), len(second)) < 5 and first != second):
        return None
    score = title
    if {normalize(n) for n in split_artists(a["artist"])} != {normalize(n) for n in split_artists(b["artist"])}:
        score -= 5
    gap = abs(a["duration"] - b["duration"]) if a["duration"] and b["duration"] else None
    if gap is None:
        score -= 10
    elif gap > 2:
        score -= 5
    difference = marks(a) ^ marks(b)
    far = gap is not None and gap > max(8, 0.04 * max(a["duration"], b["duration"]))
    if "live" in difference:
        kind, score = LIVE, score - 20
    elif difference == {"remaster"} and not far:
        kind, score = REMASTER, score - 10
    elif difference - {"remaster"}:
        kind, score = VERSION, score - 25
    elif far:
        kind, score = LENGTH, score - 30
    elif a["format"] != b["format"]:
        kind = FORMATS
    elif a["bitrate"] and b["bitrate"] and abs(a["bitrate"] - b["bitrate"]) > 0.15 * max(a["bitrate"], b["bitrate"]):
        kind = BITRATES
    elif normalize(a["album"]) == normalize(b["album"]):
        kind = TWICE
    elif any(normalize(base_title(t["album"])) == normalize(base_title(t["title"])) for t in (a, b)):
        kind, score = SINGLE, score - 5
    else:
        kind, score = ALBUMS, score - 5
    return (kind, max(0, round(score))) if score >= LOWEST else None


class _Hashes:
    """File hashes remembered until the file changes."""

    def __init__(self, db: Database):
        self.db = db
        self.known = {r["track_id"]: r for r in db.all("SELECT * FROM file_hashes")}

    def get(self, track: dict, name: str, calculate) -> object:
        row = self.known.get(track["id"])
        if not row or (row["size"], row["mtime_ns"]) != (track["size"], track["mtime_ns"]):
            row = {"track_id": track["id"], "size": track["size"], "mtime_ns": track["mtime_ns"],
                   "file_hash": None, "audio_hash": None, "fingerprint": None}
        if row[name] is None:
            try:
                row = {**row, name: calculate()}
            except (OSError, ValueError) as error:
                log.warning("Could not read %s: %s", track["path"], error)
                return None
            self.known[track["id"]] = row
            with self.db.write() as con:
                con.execute("INSERT OR REPLACE INTO file_hashes (track_id,size,mtime_ns,file_hash,audio_hash,fingerprint)"
                            " VALUES (:track_id,:size,:mtime_ns,:file_hash,:audio_hash,:fingerprint)", row)
        return row[name]


def _join(edges: list[tuple[int, int, int]]) -> list[tuple[set[int], int]]:
    """Connected groups of track ids, each with its weakest link's score."""
    groups: list[tuple[set[int], int]] = []
    for a, b, score in edges:
        members, lowest, rest = {a, b}, score, []
        for ids, value in groups:
            if ids & members:
                members, lowest = members | ids, min(lowest, value)
            else:
                rest.append((ids, value))
        groups = [*rest, (members, lowest)]
    return groups


def find(db: Database, cancel, progress=lambda *_: None) -> list[Group]:
    tracks = {t["id"]: t for t in albums.tracks(db)}
    ignored = {(r["first"], r["second"]) for r in db.all("SELECT * FROM not_duplicates")}
    hashes, edges = _Hashes(db), defaultdict(list)
    settled: set[tuple[int, int]] = set(ignored)

    by_size = defaultdict(list)
    for track in tracks.values():
        by_size[track["size"]].append(track)
    same_size = [group for group in by_size.values() if len(group) > 1]
    for done, group in enumerate(same_size, 1):
        if cancel.is_set():
            return []
        progress(done, len(same_size), "Comparing files of the same size")
        by_hash = defaultdict(list)
        for track in group:
            digest = hashes.get(track, "file_hash", lambda t=track: file_hash(t["path"]))
            if digest:
                by_hash[digest].append(track["id"])
        for ids in by_hash.values():
            for i, a in enumerate(sorted(ids)):
                for b in sorted(ids)[i + 1:]:
                    if (a, b) not in ignored:
                        edges[EXACT].append((a, b, 100))
                        settled.add((a, b))

    by_artist = defaultdict(list)
    for track in tracks.values():
        if track["title"]:
            for name in {normalize(n) for n in split_artists(track["artist"])}:
                by_artist[name].append(track)
    for done, group in enumerate(by_artist.values(), 1):
        if cancel.is_set():
            return []
        if done % 50 == 0:
            progress(done, len(by_artist), "Comparing titles, artists and lengths")
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                pair = (min(a["id"], b["id"]), max(a["id"], b["id"]))
                if pair in settled:
                    continue
                settled.add(pair)
                result = compare(a, b)
                if not result:
                    continue
                kind, score = result
                close = abs((a["duration"] or 0) - (b["duration"] or 0)) < 0.5
                if close and a["format"] == b["format"] and Path(a["path"]).suffix.lower() in SUPPORTED:
                    sounds = [hashes.get(t, "audio_hash", lambda t=t: audio_hash(Path(t["path"]))) for t in (a, b)]
                    if sounds[0] and sounds[0] == sounds[1]:
                        kind, score = SAME_AUDIO, 100
                edges[kind].append((*pair, score))

    tool = fingerprint.program()
    if tool:
        prints = {}
        for done, track in enumerate(tracks.values(), 1):
            if cancel.is_set():
                return []
            progress(done, len(tracks), "Listening to tracks")
            data = hashes.get(track, "fingerprint", lambda t=track: fingerprint.calculate(t["path"], tool))
            if data:
                prints[track["id"]] = data
        paired = {(a, b) for found in edges.values() for a, b, _ in found}
        for a, b in fingerprint.candidates(prints):
            if (a, b) not in ignored and (a, b) not in paired:
                score = fingerprint.similarity(prints[a], prints[b])
                if score >= 70:
                    edges[SOUND].append((a, b, score))

    result = [Group(kind, score, sorted((tracks[i] for i in ids), key=lambda t: (-(t["bitrate"] or 0), t["path"])))
              for kind in KINDS for ids, score in _join(edges[kind])]
    result.sort(key=lambda g: (KINDS.index(g.kind) > 2, -g.confidence, KINDS.index(g.kind), g.tracks[0]["title"] or ""))
    return result


def ignore(db: Database, group: Group) -> None:
    """Remember that these tracks are different recordings."""
    ids = sorted(t["id"] for t in group.tracks)
    with db.write() as con:
        con.executemany("INSERT OR IGNORE INTO not_duplicates VALUES (?,?)",
                        [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]])


def leave_out(db: Database, track_id: int, on: bool) -> None:
    """Keep a copy out of organized folders. The file itself is not touched."""
    with db.write() as con:
        con.execute("UPDATE tracks SET leave_out=? WHERE id=?", (int(on), track_id))
