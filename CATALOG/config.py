"""Paths and constants. Nothing here touches the music collection."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "CATALOG"
VERSION = "0.13.0"


def _default_home() -> Path:
    override = os.environ.get("CATALOG_HOME")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


HOME = _default_home()
DB_PATH = HOME / "catalog.db"
ARTWORK = HOME / "artwork"
CACHE = ARTWORK / "cache"
COVERS = CACHE / "covers"        # small covers for the album grid
THUMBS = CACHE / "thumbs"        # online search thumbnails
ORIGINALS = ARTWORK / "originals"
ALTERNATIVES = ARTWORK / "alternatives"
CUSTOM = ARTWORK / "custom"
SELECTED = ARTWORK / "selected"
ARTWORK_EXPORTS = ARTWORK / "exports"
BACKUPS = HOME / "backups"
EXPORTS = HOME / "exports"
LOGS = HOME / "logs"

AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".wav", ".m4a", ".m4b", ".aac", ".ogg", ".oga",
    ".opus", ".wma", ".aif", ".aiff",
}
LOW_RES_ARTWORK = 500            # pixels on the shorter side

DEFAULT_SETTINGS = {
    "embed_size": "600",
    "embed_format": "JPEG",
    "embed_quality": "90",
    "contact": "",
    "album_view": "grid",
    "backup_mode": "full",
    "organize_folder": "",
    "organize_template": "{album artist}/{album} ({year})/{track} - {title}",
    "organize_compilation": "{album artist}/{album} ({year})/{track} - {artist} - {title}",
    "organize_discs": "folder",
    "organize_numbers": "fit",
    "organize_covers": "1",
    "organize_lyrics": "1",
    "organize_tags": "1",            # correct artist, album artist and track number in the copies
    "lyrics_bom": "1",
    "spotify_file": "",
    # Settings page
    "glow_strength": "normal",       # soft, normal, strong
    "look_color": "",                # empty: follow the album covers
    "text_size": "normal",           # small, normal, large
    "shelf_size": "normal",
    "fade": "1",
    "first_page": "shelf",
    "open_last": "0", "last_album": "",
    "scan_at_start": "0",
    "glow_music": "0",
    "remember_song": "0", "last_songs": "",
    "double_click": "list",          # or song
    "track_numbers": "0",            # leave track and disc numbers out of the screens
    "delete_key": "now",             # or ask
    "ask_delete": "always",          # or albums, never
    "online_lyrics": "1", "online_covers": "1", "online_artists": "1", "online_tags": "1",
}


def ensure_directories() -> None:
    for folder in (COVERS, THUMBS, ORIGINALS, ALTERNATIVES, CUSTOM, SELECTED,
                   ARTWORK_EXPORTS, BACKUPS, EXPORTS, LOGS):
        folder.mkdir(parents=True, exist_ok=True)
