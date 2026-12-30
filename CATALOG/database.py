"""SQLite storage. Each thread gets its own connection; WAL lets the UI read during a scan."""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE folders (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE COLLATE NOCASE, added_at REAL NOT NULL);
CREATE TABLE albums (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, artist TEXT NOT NULL,
    year INTEGER, compilation INTEGER NOT NULL DEFAULT 0, scanned_at REAL NOT NULL,
    selected_id INTEGER REFERENCES album_artwork(id) ON DELETE SET NULL);
CREATE TABLE tracks (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE COLLATE NOCASE,
    folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    album_id INTEGER REFERENCES albums(id) ON DELETE SET NULL,
    title TEXT, artist TEXT, album TEXT, album_artist TEXT,
    track_no INTEGER, track_total INTEGER, disc_no INTEGER, disc_total INTEGER,
    date TEXT, year INTEGER, genre TEXT, composer TEXT, comment TEXT,
    compilation INTEGER NOT NULL DEFAULT 0,
    duration REAL, bitrate INTEGER, sample_rate INTEGER, format TEXT,
    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    art_hash TEXT, art_width INTEGER, art_height INTEGER,
    has_lyrics INTEGER NOT NULL DEFAULT 0, lyrics_file TEXT,
    match_key TEXT, error TEXT, missing INTEGER NOT NULL DEFAULT 0, scanned_at REAL NOT NULL);
CREATE INDEX tracks_album ON tracks(album_id);
CREATE INDEX tracks_match ON tracks(match_key);
CREATE TABLE covers (hash TEXT PRIMARY KEY, color TEXT NOT NULL);
CREATE TABLE artwork (
    id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, path TEXT NOT NULL, format TEXT NOT NULL,
    width INTEGER NOT NULL, height INTEGER NOT NULL, bytes INTEGER NOT NULL, added_at REAL NOT NULL);
CREATE TABLE album_artwork (
    id INTEGER PRIMARY KEY,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    artwork_id INTEGER NOT NULL REFERENCES artwork(id),
    kind TEXT NOT NULL CHECK (kind IN ('original', 'online', 'custom')),
    source TEXT NOT NULL, source_url TEXT, release_id TEXT, release_info TEXT, cover_type TEXT,
    favorite INTEGER NOT NULL DEFAULT 0, added_at REAL NOT NULL,
    UNIQUE (album_id, artwork_id));
CREATE TABLE http_cache (
    url TEXT PRIMARY KEY, status INTEGER NOT NULL, body TEXT NOT NULL, fetched_at REAL NOT NULL);
CREATE TABLE history (
    id INTEGER PRIMARY KEY, batch TEXT NOT NULL, at REAL NOT NULL, action TEXT NOT NULL,
    track_id INTEGER, album_id INTEGER, path TEXT NOT NULL, backup TEXT NOT NULL,
    before_hash TEXT NOT NULL, after_hash TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX history_path ON history(path);
"""
V2 = """
ALTER TABLE history ADD COLUMN detail TEXT NOT NULL DEFAULT '';
ALTER TABLE tracks ADD COLUMN leave_out INTEGER NOT NULL DEFAULT 0;
CREATE TABLE proposals (
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE, field TEXT NOT NULL,
    value TEXT NOT NULL, source TEXT NOT NULL, confidence INTEGER NOT NULL, created_at REAL NOT NULL,
    PRIMARY KEY (track_id, field));
CREATE TABLE lookups (
    album_id INTEGER PRIMARY KEY REFERENCES albums(id) ON DELETE CASCADE,
    at REAL NOT NULL, found INTEGER NOT NULL, note TEXT NOT NULL);
CREATE TABLE file_hashes (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, file_hash TEXT, audio_hash TEXT, fingerprint BLOB);
CREATE TABLE not_duplicates (
    first INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    second INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE, PRIMARY KEY (first, second));
CREATE TABLE spotify (
    id INTEGER PRIMARY KEY, uri TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
    date TEXT NOT NULL, duration REAL, genre TEXT NOT NULL,
    duplicate_of INTEGER, track_id INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
    score INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'missing', decided INTEGER NOT NULL DEFAULT 0);
CREATE INDEX spotify_track ON spotify(track_id);
"""
V3 = """
CREATE TABLE copies (
    path TEXT PRIMARY KEY COLLATE NOCASE, source_key TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    copied_at REAL NOT NULL);
"""
V4 = """
CREATE TABLE lyrics_lookups (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE, at REAL NOT NULL, found INTEGER NOT NULL);
CREATE TABLE left_alone (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE, job TEXT NOT NULL, PRIMARY KEY (album_id, job));
"""
V5 = """
CREATE TABLE artist_language (artist TEXT PRIMARY KEY, language TEXT NOT NULL);
CREATE TABLE removed (
    id INTEGER PRIMARY KEY, batch TEXT NOT NULL, at REAL NOT NULL, path TEXT NOT NULL, bin_path TEXT NOT NULL,
    size INTEGER NOT NULL, name TEXT NOT NULL, restored INTEGER NOT NULL DEFAULT 0);
CREATE TABLE artist_pictures (artist TEXT PRIMARY KEY, file TEXT NOT NULL, source TEXT NOT NULL, at REAL NOT NULL);
ALTER TABLE spotify ADD COLUMN mood TEXT NOT NULL DEFAULT '';
"""
V6 = """
CREATE TABLE album_moods (album_id INTEGER PRIMARY KEY REFERENCES albums(id) ON DELETE CASCADE, mood TEXT NOT NULL);
ALTER TABLE history ADD COLUMN cleared INTEGER NOT NULL DEFAULT 0;
"""
V7 = """
CREATE TABLE lyrics_english (                 -- how much of a song's lyrics is English, 0 to 1; empty when too short to say
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE, mtime_ns INTEGER NOT NULL, share REAL);
"""
MIGRATIONS = (SCHEMA, V2, V3, V4, V5, V6, V7)          # entry n upgrades a database from version n to n+1
SCHEMA_VERSION = len(MIGRATIONS)


class Database:
    def __init__(self, path: Path | str = config.DB_PATH):
        self.path = str(path)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        con = self.connection
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError("This catalog.db was created by a newer version of CATALOG.")
        if 0 < version < SCHEMA_VERSION:
            self._keep_copy(version)
        for step in range(version, SCHEMA_VERSION):
            con.executescript(f"BEGIN;{MIGRATIONS[step]}PRAGMA user_version={step + 1};COMMIT;")

    def _keep_copy(self, version: int) -> None:
        """Save the catalog as it is before upgrading it."""
        target = sqlite3.connect(config.BACKUPS / f"catalog-v{version}-{time.strftime('%Y%m%d-%H%M%S')}.db")
        try:
            self.connection.backup(target)
        finally:
            target.close()

    @property
    def connection(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA synchronous=NORMAL")
            self._local.con = con
        return con

    @contextmanager
    def write(self):
        """One transaction: everything inside is saved, or none of it is."""
        with self._write_lock:
            con = self.connection
            if con.in_transaction:
                yield con
                return
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")

    def all(self, sql: str, args=()) -> list[dict]:
        return [dict(row) for row in self.connection.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        row = self.connection.execute(sql, args).fetchone()
        return dict(row) if row else None

    def value(self, sql: str, args=()):
        row = self.connection.execute(sql, args).fetchone()
        return row[0] if row else None

    # Settings -----------------------------------------------------------
    def setting(self, key: str) -> str:
        value = self.value("SELECT value FROM settings WHERE key=?", (key,))
        return config.DEFAULT_SETTINGS.get(key, "") if value is None else value

    def set_setting(self, key: str, value: str) -> None:
        with self.write() as con:
            con.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                        "SET value=excluded.value", (key, str(value)))

    # Folders ------------------------------------------------------------
    def folders(self) -> list[dict]:
        return self.all("SELECT * FROM folders ORDER BY path")

    def add_folder(self, path: Path | str) -> str:
        """Add a library folder. Returns a message when it overlaps one already listed."""
        new = Path(path).resolve()
        for row in self.folders():
            old = Path(row["path"])
            if new == old or old in new.parents:
                return f"{new} is already covered by {old}."
            if new in old.parents:
                return f"{new} contains {old}, which is already listed. Remove that one first."
        organized = self.setting("organize_folder")
        if organized:
            copies = Path(organized).resolve()
            if new == copies or new in copies.parents or copies in new.parents:
                return f"{copies} holds the organized copies, so a library folder cannot overlap it."
        with self.write() as con:
            con.execute("INSERT INTO folders (path, added_at) VALUES (?,?)", (str(new), time.time()))
        return ""

    def remove_folder(self, folder_id: int) -> None:
        """Forget a folder's catalog records. The music files are not touched."""
        with self.write() as con:
            con.execute("DELETE FROM folders WHERE id=?", (folder_id,))
