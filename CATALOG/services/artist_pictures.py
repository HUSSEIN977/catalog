"""Pictures of artists, looked up by name in Deezer's public catalogue, or chosen by you."""
from __future__ import annotations

import hashlib
import io
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageOps, ImageStat
from rapidfuzz import fuzz

import config
from database import Database
from services import albums, language
from services.http_client import Cancelled, HttpClient, NetworkError
from utils.text import normalize, split_artists

SIZE = 420
_NOBODY = {"", *albums.VARIOUS, normalize("Unknown artist")}


def picture_path(file: str) -> Path:
    return config.ARTWORK / "artists" / file


def _store(data: bytes) -> str:
    """Check that this really is a picture and keep a square, small copy of it."""
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 60_000_000:
            raise ValueError("This picture is too large.")
        small = ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (SIZE, SIZE), centering=(.5, .35))
    if max(ImageStat.Stat(small.convert("L")).stddev) < 3:
        raise ValueError("This picture is empty.")            # some artists have a plain black one
    out = io.BytesIO()
    small.save(out, "JPEG", quality=88)
    name = hashlib.sha256(out.getvalue()).hexdigest()[:32] + ".jpg"
    path = picture_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(out.getvalue())
    return name


def save(db: Database, artist: str, file: str, source: str) -> None:
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO artist_pictures VALUES (?,?,?,?)", (normalize(artist), file, source, time.time()))


def choose(db: Database, artist: str, path: Path | str | None) -> None:
    """Use your own picture, or None for the album covers."""
    if path is None:
        save(db, artist, "", "covers")
        return
    if Path(path).stat().st_size > 40_000_000:
        raise ValueError("This picture is too large.")
    try:
        file = _store(Path(path).read_bytes())
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("This file is not a picture that can be opened.") from error
    save(db, artist, file, "yours")


def best(name: str, found: list[dict]) -> dict | None:
    """The best known artist with this name. Arabic names may be spelled differently in English letters."""
    wanted = normalize(name)
    def fits(other: str) -> bool:
        key = normalize(other)
        return key == wanted or len(wanted) > 6 and fuzz.ratio(key, wanted) >= 92 or \
            language.known_artist(name) and language.same_name(name, other)
    fitting = [a for a in found if fits(a["name"]) and a["picture"]]
    exact = [a for a in fitting if normalize(a["name"]) == wanted]
    return max(exact or fitting, key=lambda a: a["fans"], default=None)


def _trim(answer: dict) -> list[dict]:
    if "error" in answer:
        raise NetworkError("The picture service is busy. Try again in a minute.")
    return [{"name": a.get("name") or "", "fans": a.get("nb_fan") or 0,
             "picture": "" if "/artist//" in (a.get("picture_big") or "/artist//") else a["picture_big"]}
            for a in answer.get("data", [])]


def look_up(db: Database, http: HttpClient, artist: str, cancel=None) -> bool:
    lead = next(iter(split_artists(artist)), artist)
    http.allow("online_artists")
    found = http.get_json(f"https://api.deezer.com/search/artist?q={quote(lead)}&limit=12", cancel, trim=_trim)
    match = best(lead, found or [])
    file = ""
    if match:
        try:
            file = _store(http.get_bytes(match["picture"], 6_000_000, cancel))
        except (ValueError, OSError):
            file = ""                         # not a usable picture: the covers stay
    save(db, artist, file, "deezer")
    return bool(file)


def waiting(db: Database) -> list[str]:
    """Artists nobody has looked for yet, those with the most songs first."""
    known = {r["artist"] for r in db.all("SELECT artist FROM artist_pictures")}
    songs: dict[str, list] = {}
    for album in albums.albums(db):
        key = normalize(album["artist"])
        if key not in known and key not in _NOBODY:
            songs.setdefault(key, [album["artist"], 0])[1] += album["track_count"]
    return [name for name, _ in sorted(songs.values(), key=lambda s: -s[1])]


def find_all(db: Database, http: HttpClient, names: list[str], cancel, progress=lambda *_: None) -> tuple[int, int, str]:
    """Look several artists up at once. Returns how many pictures were found, how many were checked, and any problem."""
    found = checked = failures = 0
    problem = ""
    def one(name):
        try:
            return look_up(db, http, name, cancel), ""
        except Cancelled:
            return None, ""
        except NetworkError as error:
            return None, str(error)
    with ThreadPoolExecutor(4, thread_name_prefix="artists") as pool:
        for start in range(0, len(names), 12):
            if cancel.is_set() or failures >= 3:
                break
            for good, text in pool.map(one, names[start:start + 12]):
                failures = failures + 1 if text else 0
                problem = text or problem
                checked += good is not None
                found += bool(good)
            progress(min(start + 12, len(names)), len(names), "Looking for artist pictures")
    return found, checked, problem if failures >= 3 else ""


def artists(db: Database, found: list[dict]) -> list[dict]:
    """One entry for each artist, from the albums the shelf already knows."""
    pictures = {r["artist"]: r["file"] for r in db.all("SELECT artist, file FROM artist_pictures WHERE file<>''")}
    result: dict[str, dict] = {}
    for album in found:
        key = normalize(album["artist"])
        entry = result.setdefault(key, {"name": album["artist"], "key": key, "albums": [], "songs": 0, "also": []})
        entry["albums"].append(album)
        entry["songs"] += album["track_count"]
    # Oum Kalsoum, Umm Kulthum and Om Kolthoum are one singer: the spelling with the most songs gives the name.
    arabic: list[dict] = []
    for entry in sorted(result.values(), key=lambda e: -e["songs"]):
        if not language.known_artist(entry["name"]):
            continue
        same = next((e for e in arabic if language.same_name(e["name"], entry["name"])), None)
        if same:
            same["albums"] += entry["albums"]
            same["songs"] += entry["songs"]
            same["also"].append(entry["name"])
            pictures.setdefault(same["key"], pictures.get(entry["key"], ""))
            del result[entry["key"]]
        else:
            arabic.append(entry)
    for key, entry in result.items():
        entry["albums"].sort(key=lambda a: -a["track_count"])
        entry["picture"] = f"artist:{pictures[key]}" if pictures.get(key) else ""
        entry["covers"] = list(dict.fromkeys(a["cover"] for a in entry["albums"] if a["cover"]))[:4]
        entry["color"] = next((a["color"] for a in entry["albums"] if a["color"]), None)
        languages = [a["language"] for a in entry["albums"]]
        entry["language"] = max(set(languages), key=languages.count)
    return list(result.values())
