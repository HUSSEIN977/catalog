"""Move songs to the Windows Recycle Bin and bring them back. Nothing is ever deleted for good here."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QFile

from database import Database
from services import albums, file_writer
from services.file_writer import ApplyReport

log = logging.getLogger(__name__)


def _to_bin(path: Path) -> str:
    """Hand a file to the Recycle Bin and say where it is now. Fails rather than deleting it."""
    file = QFile(str(path))
    if not file.moveToTrash():
        if not os.access(path, os.W_OK):
            raise ValueError("The file is read-only or in use.")
        raise ValueError("Windows could not move it to the Recycle Bin, so it was left where it is.")
    return file.fileName()


def _record(db: Database, batch: str, path: Path, place: str, size: int, name: str) -> None:
    with db.write() as con:
        con.execute("INSERT INTO removed (batch,at,path,bin_path,size,name) VALUES (?,?,?,?,?,?)",
                    (batch, time.time(), str(path), place, size, name))


def remove(db: Database, tracks: list[dict], cancel: threading.Event, progress=lambda *_: None, batch: str = "") -> ApplyReport:
    """Move songs, and the lyrics files that belong only to them, to the Recycle Bin."""
    batch = batch or file_writer.new_batch()

    def work(track):
        path = Path(track["path"])
        if not path.is_file():
            raise ValueError("The file is no longer there. Scan again first.")
        name, size = track["title"] or path.stem, path.stat().st_size
        _record(db, batch, path, _to_bin(path), size, name)
        with db.write() as con:
            con.execute("UPDATE tracks SET missing=1 WHERE id=?", (track["id"],))
            con.execute("UPDATE spotify SET track_id=NULL, state='missing', score=0, decided=0 WHERE track_id=?", (track["id"],))
        words = Path(track["lyrics_file"]) if track["lyrics_file"] else None
        if words and words.is_file() and not db.value(
                "SELECT 1 FROM tracks WHERE lyrics_file=? AND missing=0 LIMIT 1", (str(words),)):
            size = words.stat().st_size
            _record(db, batch, words, _to_bin(words), size, name)

    report = file_writer.run_batch(tracks, work, cancel, progress)
    log.info("Moved %d songs to the Recycle Bin (%s)", report.changed, batch)
    return report


def batches(db: Database) -> list[dict]:
    """Groups of removed songs that have not all been put back, newest first."""
    return db.all("SELECT batch, MIN(at) at, COUNT(*) files, SUM(path NOT LIKE '%.lrc' AND path NOT LIKE '%.txt') songs, "
                  "MIN(name) name FROM removed WHERE restored=0 GROUP BY batch ORDER BY MIN(at) DESC LIMIT 200")


def put_back(db: Database, batch: str, cancel: threading.Event, progress=lambda *_: None) -> ApplyReport:
    """Return removed files to where they were."""
    def work(entry):
        path, place = Path(entry["path"]), Path(entry["bin_path"] or "?")
        if not place.is_file() or place.stat().st_size != entry["size"]:
            raise ValueError("It is no longer in the Recycle Bin. You may have put it back or emptied the bin.")
        if path.exists():
            raise ValueError("Another file with this name is there now, so it stays in the Recycle Bin.")
        path.parent.mkdir(parents=True, exist_ok=True)
        os.rename(place, path)                       # never overwrites on Windows
        if place.name.startswith("$R"):              # the bin's own note about this file
            place.with_name("$I" + place.name[2:]).unlink(missing_ok=True)
        with db.write() as con:
            con.execute("UPDATE removed SET restored=1 WHERE id=?", (entry["id"],))
            file_writer.refresh(con, path)

    steps = db.all("SELECT * FROM removed WHERE batch=? AND restored=0 ORDER BY id", (batch,))
    report = file_writer.run_batch(steps, work, cancel, progress)
    albums.regroup(db)
    return report
