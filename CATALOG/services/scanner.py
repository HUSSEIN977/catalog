"""Incremental library scan. Music files are opened for reading only."""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass, field, fields
from pathlib import Path
from typing import Callable

import config
from database import Database
from services import albums
from services.covers import cover_path, store_cover
from services.metadata import TrackInfo, read_track
from utils.text import normalize

log = logging.getLogger(__name__)
READERS = 4
_TAG_FIELDS = [f.name for f in fields(TrackInfo) if f.name not in ("artwork", "lyrics")]


@dataclass
class ScanSummary:
    found: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    gone: int = 0
    cancelled: bool = False
    errors: list[tuple[str, str]] = field(default_factory=list)


def _walk(root: Path, cancel: threading.Event, on_error) -> tuple[list[tuple], bool]:
    """Collect audio files with any matching lyrics file. Also says if every folder was readable."""
    found, complete = [], True

    def failed(error: OSError):
        nonlocal complete
        complete = False
        on_error(str(error.filename), f"The folder could not be opened: {error.strerror}")

    for folder, _, names in os.walk(root, onerror=failed):
        if cancel.is_set():
            return found, False
        lyrics: dict[str, str] = {}
        for name in names:
            stem, ext = os.path.splitext(name)
            if ext.lower() == ".lrc" or (ext.lower() == ".txt" and stem.lower() not in lyrics):
                lyrics[stem.lower()] = os.path.join(folder, name)
        for name in names:
            stem, ext = os.path.splitext(name)
            if ext.lower() not in config.AUDIO_EXTENSIONS or name.startswith("._"):
                continue
            path = os.path.join(folder, name)
            try:
                stat = os.stat(path)
            except OSError as error:
                complete = False
                on_error(path, f"The file could not be opened: {error.strerror}")
                continue
            found.append((path, stat.st_size, stat.st_mtime_ns, lyrics.get(stem.lower())))
    return found, complete


def read_record(path: str, size: int, mtime_ns: int) -> tuple[dict, str | None]:
    """Read a file into database columns. Returns the record and a new cover's colour, if any."""
    record = dict.fromkeys(_TAG_FIELDS)
    record.update(path=path, size=size, mtime_ns=mtime_ns, error=None, art_hash=None, art_width=None,
                  art_height=None, match_key=None, compilation=0, has_lyrics=0,
                  format=Path(path).suffix.lstrip(".").upper(), missing=0, scanned_at=time.time())
    color = None
    try:
        info = read_track(path)
    except (ValueError, OSError) as error:
        record["error"] = str(error)
        return record, None
    record.update(zip(_TAG_FIELDS, astuple(info)))
    record["compilation"], record["has_lyrics"] = int(info.compilation), int(info.has_lyrics)
    if info.title and info.artist:
        record["match_key"] = f"{normalize(info.title)}|{normalize(info.artist)}"
    if info.artwork:
        try:
            record["art_hash"], record["art_width"], record["art_height"], color = store_cover(info.artwork)
        except Exception as error:  # damaged cover: the track itself is still usable
            log.warning("Embedded artwork unreadable in %s: %s", path, error)
    return record, color


def save_record(con, record: dict, color: str | None) -> None:
    columns = list(record)
    updates = ",".join(f"{c}=excluded.{c}" for c in columns if c != "path")
    con.execute(f"INSERT INTO tracks ({','.join(columns)}) VALUES ({','.join('?' * len(columns))}) "
                f"ON CONFLICT(path) DO UPDATE SET {updates}", list(record.values()))
    if color:
        con.execute("INSERT OR REPLACE INTO covers VALUES (?,?)", (record["art_hash"], color))


def scan(db: Database, cancel: threading.Event,
         progress: Callable[[int, int, str], None] = lambda *_: None, full: bool = False) -> ScanSummary:
    summary = ScanSummary()

    def on_error(path: str, reason: str):
        log.warning("Scan: %s: %s", path, reason)
        summary.errors.append((path, reason))

    progress(0, 0, "Looking for music files")
    known = {row["path"].casefold(): row for row in db.all(
        "SELECT id, path, folder_id, size, mtime_ns, error, missing, art_hash, lyrics_file FROM tracks")}
    work, seen, complete_folders = [], set(), set()
    for folder in db.folders():
        root = Path(folder["path"])
        if not root.is_dir():
            on_error(str(root), "The folder is not available. Its tracks were left as they are.")
            continue
        found, complete = _walk(root, cancel, on_error)
        if complete:
            complete_folders.add(folder["id"])
        work += [(folder["id"], *item) for item in found]
    summary.found = len(work)

    batch: list[tuple[dict, str | None]] = []

    def flush():
        with db.write() as con:
            for record, color in batch:
                save_record(con, record, color)
        batch.clear()

    done = 0
    jobs = []
    for folder_id, path, size, mtime_ns, lyrics in work:
        seen.add(path.casefold())
        old = known.get(path.casefold())
        cover_ok = not (old and old["art_hash"]) or cover_path(old["art_hash"]).exists()
        if (old and not full and not old["error"] and not old["missing"] and cover_ok
                and (old["size"], old["mtime_ns"]) == (size, mtime_ns)):
            summary.unchanged += 1
            done += 1
            if old["lyrics_file"] != lyrics:
                with db.write() as con:
                    con.execute("UPDATE tracks SET lyrics_file=? WHERE id=?", (lyrics, old["id"]))
        else:
            jobs.append((folder_id, path, size, mtime_ns, lyrics, old is None))

    # A few readers in parallel; this thread alone writes to the database.
    with ThreadPoolExecutor(READERS, thread_name_prefix="scan") as pool:
        for start in range(0, len(jobs), 40):
            if cancel.is_set():
                break
            part = jobs[start:start + 40]
            results = pool.map(lambda job: read_record(*job[1:4]), part)
            for (folder_id, path, _, _, lyrics, is_new), (record, color) in zip(part, results):
                record.update(folder_id=folder_id, lyrics_file=lyrics)
                if record["error"]:
                    on_error(path, record["error"])
                if is_new:
                    summary.added += 1
                else:
                    summary.updated += 1
                batch.append((record, color))
                done += 1
                if done % 10 == 0:
                    progress(done, len(work), os.path.basename(path))
            flush()
    summary.cancelled = summary.cancelled or cancel.is_set()

    if not summary.cancelled:
        # Only mark tracks as gone when their whole folder was readable; records are never deleted.
        gone = [row["id"] for key, row in known.items()
                if key not in seen and not row["missing"] and row["folder_id"] in complete_folders]
        with db.write() as con:
            con.executemany("UPDATE tracks SET missing=1 WHERE id=?", [(i,) for i in gone])
        summary.gone = len(gone)
    progress(len(work), len(work), "Grouping albums")
    albums.regroup(db)
    log.info("Scan finished: %s", {k: v for k, v in vars(summary).items() if k != "errors"})
    return summary
