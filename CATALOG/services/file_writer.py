"""The only code that changes music files. Every edit is backed up, verified and can be undone.

For each file: copy it beside the original, edit the copy, prove that the audio and every tag that was
not meant to change are identical, store and verify a backup, then swap the copy in with one rename.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Callable

from mutagen.id3 import ID3

import config
from database import Database
from services.metadata import TrackInfo, read_track
from services.scanner import read_record, save_record
from utils.files import replace

log = logging.getLogger(__name__)
SUPPORTED = {".m4a", ".m4b", ".mp3", ".flac"}
_MAGIC = b"CATUNDO1"
_CHECKED = [f.name for f in fields(TrackInfo) if f.name not in ("bitrate", "year", "has_lyrics", "format")]


@dataclass
class ApplyReport:
    changed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


def new_batch() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def reason(error: Exception) -> str:
    if isinstance(error, PermissionError):
        return "The file is in use or read-only."
    return getattr(error, "strerror", None) or str(error)


def file_hash(path: Path | str) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# Audio data ---------------------------------------------------------------
def audio_ranges(path: Path) -> list[tuple[int, int]]:
    """Where the audio data sits in the file. Everything else is tags and structure."""
    suffix, ranges = path.suffix.lower(), []
    with open(path, "rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        if suffix in (".m4a", ".m4b"):
            position = 0
            while position + 8 <= end:
                handle.seek(position)
                header = handle.read(16)
                size, kind, skip = int.from_bytes(header[:4], "big"), header[4:8], 8
                if size == 1:
                    size, skip = int.from_bytes(header[8:16], "big"), 16
                elif size == 0:
                    size = end - position
                if size < skip or position + size > end:
                    raise ValueError("The MP4 structure is damaged.")
                if kind == b"mdat":
                    ranges.append((position + skip, position + size))
                position += size
        elif suffix == ".flac":
            handle.seek(0)
            handle.seek(ID3(path).size if handle.read(3) == b"ID3" else 0)
            if handle.read(4) != b"fLaC":
                raise ValueError("The FLAC structure is damaged.")
            last = False
            while not last:
                header = handle.read(4)
                if len(header) < 4:
                    raise ValueError("The FLAC structure is damaged.")
                last = bool(header[0] & 0x80)
                handle.seek(int.from_bytes(header[1:], "big"), os.SEEK_CUR)
            ranges.append((handle.tell(), end))
        elif suffix == ".mp3":
            handle.seek(0)
            head, start = handle.read(10), 0
            if head[:3] == b"ID3":
                size = 0
                for byte in head[6:10]:
                    size = size << 7 | byte & 0x7F
                start = 10 + size + (10 if head[5] & 0x10 else 0)
            handle.seek(max(0, end - 128))
            stop = end - 128 if end >= 128 and handle.read(3) == b"TAG" else end
            # ID3 padding is zeros and may change; the audio starts at the first other byte.
            handle.seek(start)
            while start < stop:
                block = handle.read(65536)
                stripped = block.lstrip(b"\0")
                start += len(block) - len(stripped)
                if stripped or not block:
                    break
            ranges.append((start, stop))
        else:
            raise ValueError("This format cannot be verified yet.")
    if not any(stop > start for start, stop in ranges):
        raise ValueError("No audio data was found.")
    return ranges


def _pieces(handle, start: int, stop: int):
    handle.seek(start)
    while start < stop:
        chunk = handle.read(min(1 << 20, stop - start))
        if not chunk:
            raise ValueError("The audio data is cut short.")
        yield chunk
        start += len(chunk)


def audio_hash(path: Path) -> str:
    digest = hashlib.sha256()
    ranges = audio_ranges(path)
    with open(path, "rb") as handle:
        for start, stop in ranges:
            for chunk in _pieces(handle, start, stop):
                digest.update(chunk)
    return digest.hexdigest()


# Backups ------------------------------------------------------------------
def _write_compact(source: Path, backup: Path) -> None:
    """Keep every byte except the audio, which the edited file still contains unchanged."""
    layout, position, literals = [], 0, []
    end = source.stat().st_size
    for start, stop in [*audio_ranges(source), (end, end)]:
        if start > position:
            layout.append(["bytes", start - position])
            literals.append((position, start))
        if stop > start:
            layout.append(["audio", stop - start])
        position = stop
    header = json.dumps(layout).encode()
    with open(source, "rb") as read, open(backup, "wb") as write:
        write.write(_MAGIC + len(header).to_bytes(4, "big") + header)
        for start, stop in literals:
            for chunk in _pieces(read, start, stop):
                write.write(chunk)


def rebuild(backup: Path, current: Path, target: Path) -> None:
    """Recreate the backed-up file. A compact backup takes the audio from the current file."""
    with open(backup, "rb") as saved:
        if saved.read(8) != _MAGIC:
            saved.close()
            shutil.copy2(backup, target)
            return
        layout = json.loads(saved.read(int.from_bytes(saved.read(4), "big")))
        ranges = audio_ranges(current)
        with open(current, "rb") as read, open(target, "wb") as write:
            audio = (chunk for start, stop in ranges for chunk in _pieces(read, start, stop))
            waiting = b""
            for kind, size in layout:
                while size:
                    if kind == "bytes":
                        chunk = saved.read(min(size, 1 << 20))
                    else:
                        waiting = waiting or next(audio, b"")
                        chunk, waiting = waiting[:size], waiting[size:]
                    if not chunk:
                        raise ValueError("The backup does not fit this file.")
                    write.write(chunk)
                    size -= len(chunk)
    shutil.copystat(backup, target)


def _beside(path: Path) -> Path:
    return path.with_name(f".catalog-{uuid.uuid4().hex}{path.suffix}")


def make_backup(source: Path, edited: Path, backup: Path, expected: str, compact: bool) -> None:
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not compact:
        shutil.copy2(source, backup)
        if file_hash(backup) != expected:
            raise ValueError("The backup could not be verified, so the file was left alone.")
        return
    backup_time = source.stat()
    _write_compact(source, backup)
    os.utime(backup, ns=(backup_time.st_atime_ns, backup_time.st_mtime_ns))
    trial = backup.with_name(f"trial-{uuid.uuid4().hex}{source.suffix}")
    try:                                  # rebuild the original from the edited copy to prove it works
        rebuild(backup, edited, trial)
        if file_hash(trial) != expected:
            raise ValueError("The backup could not be verified, so the file was left alone.")
    finally:
        trial.unlink(missing_ok=True)


def space_problem(steps: list[dict], compact: bool) -> str:
    """Why the backups would not fit, or an empty string."""
    biggest = max((s["size"] for s in steps), default=0)
    needed = len(steps) * 400_000 if compact else sum(s["size"] for s in steps)
    if shutil.disk_usage(config.BACKUPS).free < needed + biggest + 500_000_000:
        return "There is not enough free space for the backups."
    return ""


# Changing files -------------------------------------------------------------
def refresh(con, path: Path) -> None:
    """Read a changed file back into the catalog."""
    stat = path.stat()
    row = con.execute("SELECT path, folder_id FROM tracks WHERE path=?", (str(path),)).fetchone()
    if row:
        record, color = read_record(str(path), stat.st_size, stat.st_mtime_ns)
        record.update(path=row["path"], folder_id=row["folder_id"])
        save_record(con, record, color)


def change_file(db: Database, track: dict, edit: Callable[[Path], None], expected: dict, action: str,
                batch: str, compact: bool = False, detail: str = "") -> None:
    """Apply `edit` to a copy, verify it, back up the original, and swap the copy in.

    `expected` holds the tag values that should differ afterwards; anything else changing is an error.
    """
    path = Path(track["path"])
    if path.suffix.lower() not in SUPPORTED:
        raise ValueError(f"{track['format']} files cannot be changed yet.")
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (track["size"], track["mtime_ns"]):
        raise ValueError("The file changed since the last scan. Scan again first.")
    before, sound, old = file_hash(path), audio_hash(path), read_track(path)
    temporary = _beside(path)
    backup = config.BACKUPS / batch / f"{track['id']}-{path.name}"
    try:
        shutil.copy2(path, temporary)
        edit(temporary)
        os.utime(temporary)                # the edited file must look changed to other programs
        new = read_track(temporary)
        if audio_hash(temporary) != sound:
            raise ValueError("The audio check failed, so the file was left alone.")
        for name in _CHECKED:
            wanted = expected[name] if name in expected else getattr(old, name)
            if getattr(new, name) != wanted:
                raise ValueError(f"The {name.replace('_', ' ')} check failed, so the file was left alone.")
        after = file_hash(temporary)
        make_backup(path, temporary, backup, before, compact)
        # Record the change before making it, so a crash can never leave an unrecorded edit.
        with db.write() as con:
            entry = con.execute(
                "INSERT INTO history (batch,at,action,track_id,album_id,path,backup,before_hash,after_hash,detail) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)", (batch, time.time(), action, track["id"], track["album_id"],
                                                 str(path), str(backup), before, after, detail)).lastrowid
        try:
            now = path.stat()
            if (now.st_size, now.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                raise ValueError("Another program changed the file, so it was left alone.")
            replace(temporary, path)
        except BaseException:
            with db.write() as con:
                con.execute("DELETE FROM history WHERE id=?", (entry,))
            raise
    finally:
        temporary.unlink(missing_ok=True)
    with db.write() as con:
        refresh(con, path)


def run_batch(steps: list[dict], work: Callable[[dict], None], cancel: threading.Event,
              progress=lambda *_: None) -> ApplyReport:
    """Run `work` for each step, collecting a report. One failure never stops the others."""
    report = ApplyReport()
    for index, step in enumerate(steps, 1):
        if cancel.is_set():
            report.cancelled = True
            break
        progress(index, len(steps), Path(step["path"]).name)
        if step.get("skip"):
            report.skipped.append((step["path"], step["skip"]))
            continue
        try:
            work(step)
            report.changed += 1
        except Exception as error:
            log.exception("Change failed for %s", step["path"])
            report.failed.append((step["path"], reason(error)))
    return report


# Undo -----------------------------------------------------------------------
def write_text_file(db: Database, track: dict, path: Path, data: bytes, action: str, batch: str) -> None:
    """Create or replace a small companion file such as an .lrc, with the same backup and history."""
    before = file_hash(path) if path.exists() else ""
    after = hashlib.sha256(data).hexdigest()
    if before == after:
        return
    backup = config.BACKUPS / batch / f"{track['id']}-{path.name}" if before else None
    temporary = _beside(path)
    try:
        temporary.write_bytes(data)
        if backup:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            if file_hash(backup) != before:
                raise ValueError("The backup could not be verified, so the file was left alone.")
        with db.write() as con:
            con.execute("INSERT INTO history (batch,at,action,track_id,album_id,path,backup,before_hash,after_hash)"
                        " VALUES (?,?,?,?,?,?,?,?,?)", (batch, time.time(), action, track["id"], track["album_id"],
                                                        str(path), str(backup or ""), before, after))
            replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def put_back(db: Database, entries: list[dict]) -> None:
    """Return one file to how it was before the last of `entries`, which run from newest to oldest."""
    path, oldest = Path(entries[0]["path"]), entries[-1]
    if not path.exists():
        raise ValueError("The file is no longer there.")
    if file_hash(path) != entries[0]["after_hash"]:
        raise ValueError("The file was changed again since, so it was left alone.")
    if not oldest["before_hash"]:
        path.unlink()                      # CATALOG created this file and nobody has touched it
    else:
        temporary, previous = _beside(path), path
        try:
            rebuild(Path(oldest["backup"]), previous, temporary)
            if file_hash(temporary) != oldest["before_hash"]:
                raise ValueError("The backup could not be verified, so the file was left alone.")
            replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    with db.write() as con:
        con.executemany("UPDATE history SET undone=1 WHERE id=?", [(e["id"],) for e in entries])
        if path.exists():
            refresh(con, path)
        track = con.execute("SELECT id, lyrics_file FROM tracks WHERE id=?", (oldest["track_id"],)).fetchone()
        if track and track["lyrics_file"] == str(path) and not path.exists():
            con.execute("UPDATE tracks SET lyrics_file=NULL WHERE id=?", (track["id"],))


def open_entries(db: Database, path: Path | str) -> list[dict]:
    return db.all("SELECT * FROM history WHERE path=? AND undone=0 ORDER BY id DESC", (str(path),))


def batches(db: Database, limit: int = 200) -> list[dict]:
    return db.all("SELECT batch, action, MIN(at) at, COUNT(*) files, SUM(undone) undone, SUM(cleared AND NOT undone) cleared, MAX(detail) detail, "
                  "MIN(path) path FROM history GROUP BY batch, action ORDER BY MAX(id) DESC LIMIT ?", (limit,))


def old_backups(db: Database, before: float) -> list[dict]:
    """Backups of changes made before a moment, with their sizes. Only files CATALOG itself put in its backup folder."""
    home, found = config.BACKUPS.resolve(), []
    for entry in db.all("SELECT id, backup, undone FROM history WHERE cleared=0 AND backup<>'' AND at<? ORDER BY id", (before,)):
        path = Path(entry["backup"]).resolve()
        if home in path.parents:
            found.append({**entry, "path": str(path), "size": path.stat().st_size if path.is_file() else 0})
    return found


def clear_backups(db: Database, found: list[dict], cancel: threading.Event, progress=lambda *_: None) -> ApplyReport:
    """Delete these backups for good. Their changes can no longer be undone. Call only after approval."""
    def work(entry):
        path = Path(entry["path"])
        path.unlink(missing_ok=True)
        with db.write() as con:
            con.execute("UPDATE history SET cleared=1 WHERE id=?", (entry["id"],))
        if path.parent != config.BACKUPS.resolve() and not any(path.parent.iterdir()):
            path.parent.rmdir()
    return run_batch(found, work, cancel, progress)


def undo_batch(db: Database, batch: str, cancel: threading.Event, progress=lambda *_: None) -> ApplyReport:
    """Undo one group of changes. Files changed again later are left alone and reported."""
    steps = db.all("SELECT * FROM history WHERE batch=? AND undone=0 AND cleared=0 ORDER BY id DESC", (batch,))
    return run_batch(steps, lambda entry: put_back(db, [entry]), cancel, progress)
