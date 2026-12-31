"""What goes on the player's card: your library as CATALOG would send it, or a real folder."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
PROJECT = HERE.parent
DATA = Path(os.environ.get("Y1_DATA") or HERE / "data")
LIBRARY = Path(os.environ.get("Y1_LIBRARY") or PROJECT / "catalog.db")
os.environ["CATALOG_HOME"] = str(DATA)               # CATALOG's code then never touches CATALOG's own files
sys.path.append(str(PROJECT / "CATALOG"))

from services.metadata import read_track  # noqa: E402

from y1.rockbox import MUSIC, Card, suffix  # noqa: E402

FIELDS = ("title", "artist", "album", "album_artist", "track_no", "disc_no", "year", "genre", "composer", "duration", "bitrate", "size")
ORDERS = {
    "": "As set in CATALOG, Organize",
    "{album artist}/{album} ({year})/{track} - {title}": "Artist, album, song",
    "{artist} - {title}": "All songs in one folder",
    "{genre}/{album artist}/{album}/{track} - {title}": "Genre, artist, album, song",
    "{album artist}/{title}": "Artist, song",
}


class Stopped(Exception):
    pass


def snapshot(copy: Path) -> None:
    """A private copy of CATALOG's catalog. The original is opened read-only."""
    if not LIBRARY.is_file():
        raise ValueError("CATALOG has no songs yet. Scan your music in CATALOG first.")
    source, target = sqlite3.connect(f"{LIBRARY.as_uri()}?mode=ro", uri=True), sqlite3.connect(copy)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()


def from_catalog(order: str, cancel, progress) -> Card:
    """The card as CATALOG would fill it. Nothing is copied; every song points at your original."""
    from database import Database
    with tempfile.TemporaryDirectory(prefix="y1-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder, "library.db")
        snapshot(copy)
        db = Database(copy)
        try:
            return _planned(db, order, cancel, progress)
        finally:
            db.connection.close()


def _planned(db, order: str, cancel, progress) -> Card:
    from services import albums, organizer
    options = organizer.saved_options(db)
    if order:
        options["template"] = options["compilation"] = order
    root = (DATA / "card").resolve()                 # never made, only used to work out the names
    plan = organizer.plan(db, str(root), options, cancel, lambda done, total, _: progress(done, total))
    if cancel.is_set():
        raise Stopped
    if not plan.items:
        raise ValueError(plan.problem or "CATALOG has no songs yet. Scan your music in CATALOG first.")
    known, card = {t["path"]: t for t in albums.tracks(db)}, Card()
    for item in plan.items:
        if item.state != organizer.COPY:
            continue
        path = Path(item.target).relative_to(root).as_posix()
        track = known.get(item.source) if item.kind == "song" else None
        card.add(path, item.source, {f: track[f] for f in FIELDS} | {f: v for f, v in item.tags.items() if f in FIELDS} if track else None, item.embedded)
    return card


def from_folder(folder: str, cancel, progress) -> Card:
    """The card as it really is: a memory card, or the folder CATALOG copied to."""
    root, card = Path(folder), Card()
    if not root.is_dir():
        raise ValueError(f"{folder} is not there. Connect the card or choose another folder.")
    store = DATA / "tags.json"
    try:
        seen = json.loads(store.read_text("utf-8"))
    except (OSError, ValueError):
        seen = {}
    files = [Path(place) / name for place, _, names in os.walk(root) for name in names]
    total = sum(suffix(f.name) in MUSIC for f in files)
    done, fresh = 0, False
    for file in files:
        if cancel.is_set():
            raise Stopped
        tags = None
        if suffix(file.name) in MUSIC:
            try:
                info = file.stat()
            except OSError:
                continue
            key, stamp = str(file), [info.st_size, info.st_mtime_ns]
            if key not in seen or seen[key][0] != stamp:
                try:
                    found = read_track(file)
                    tags = {f: getattr(found, f, None) for f in FIELDS} | {"size": info.st_size}
                except Exception:                    # an unreadable song still shows under its file name
                    tags = {f: None for f in FIELDS} | {"size": info.st_size}
                seen[key], fresh = [stamp, tags], True
            tags = seen[key][1]
            done += 1
            if done % 20 == 0:
                progress(done, total)
        card.add(file.relative_to(root).as_posix(), str(file), tags)
    if fresh:
        DATA.mkdir(parents=True, exist_ok=True)
        new = store.with_suffix(".new")
        new.write_text(json.dumps(seen), "utf-8")
        shutil.move(new, store)
    return card


def cover_inside(source: str) -> bytes | None:
    try:
        return read_track(source).artwork
    except Exception:
        return None
