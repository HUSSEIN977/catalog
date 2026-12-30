"""Plan, embed and restore covers in an album's files. file_writer does the actual changing."""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from database import Database
from services import albums, file_writer, tags
from services.file_writer import SUPPORTED, ApplyReport
from services.metadata import read_track

ACTION = "Embed artwork"


def plan(db: Database, album_id: int, picture: bytes) -> list[dict]:
    """Dry run: what would happen to each of the album's files. Changes nothing."""
    digest, result = hashlib.sha256(picture).hexdigest(), []
    for track in albums.album_tracks(db, album_id):
        path, skip = Path(track["path"]), ""
        if not path.exists():
            skip = "The file was not found"
        elif path.suffix.lower() not in SUPPORTED:
            skip = f"{track['format']} files are not supported yet"
        elif track["art_hash"] == digest:
            skip = "Already has this cover"
        result.append({**track, "skip": skip})
    return result


def _embed(db: Database, track: dict, picture: bytes | None, action: str, batch: str, compact: bool) -> None:
    change = {"artwork": picture}
    file_writer.change_file(db, track, lambda path: tags.write(path, change), change, action, batch, compact)


def apply(db: Database, album_id: int, picture: bytes, cancel: threading.Event, progress=lambda *_: None,
          compact: bool = False) -> ApplyReport:
    """Embed the picture in every supported file of the album. Call only after approval."""
    steps, batch = plan(db, album_id, picture), file_writer.new_batch()
    problem = file_writer.space_problem([s for s in steps if not s["skip"]], compact)
    if problem:
        return ApplyReport(failed=[("Backups", problem)])
    return file_writer.run_batch(steps, lambda t: _embed(db, t, picture, ACTION, batch, compact), cancel, progress)


def restorable(db: Database, album_id: int) -> list[dict]:
    return db.all("SELECT DISTINCT h.path FROM history h JOIN tracks t ON t.id=h.track_id "
                  "WHERE t.album_id=? AND h.undone=0 AND h.cleared=0 AND h.action=?", (album_id, ACTION))


def _restore(db: Database, path: str, batch: str) -> None:
    entries = file_writer.open_entries(db, path)
    if file_writer.file_hash(path) != entries[0]["after_hash"]:
        raise ValueError("The file was changed by something else since, so it was left alone.")
    oldest = max(i for i, e in enumerate(entries) if e["action"] == ACTION and not e["cleared"])
    chain = entries[:oldest + 1]
    linked = all(newer["before_hash"] == older["after_hash"] for newer, older in zip(chain, chain[1:]))
    if linked and all(e["action"] == ACTION for e in chain):
        file_writer.put_back(db, chain)
        return
    # Tags were edited in between. Bring back only the first cover, so those edits survive.
    temporary = Path(chain[-1]["backup"]).with_name(f"restore-{Path(path).name}")
    try:
        file_writer.rebuild(Path(chain[-1]["backup"]), Path(path), temporary)
        picture = read_track(temporary).artwork
    finally:
        temporary.unlink(missing_ok=True)
    track = db.one("SELECT * FROM tracks WHERE path=?", (path,))
    _embed(db, track, picture, "Restore artwork", batch, False)
    with db.write() as con:
        con.executemany("UPDATE history SET undone=1 WHERE id=?", [(e["id"],) for e in chain if e["action"] == ACTION])


def restore(db: Database, album_id: int, cancel: threading.Event, progress=lambda *_: None) -> ApplyReport:
    """Bring back the covers the files had before CATALOG embedded artwork in them."""
    batch = file_writer.new_batch()
    return file_writer.run_batch(restorable(db, album_id), lambda row: _restore(db, row["path"], batch), cancel, progress)
