"""Stored artwork: imports, downloads, each album's alternatives, and the selected cover."""
from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

import config
from database import Database
from services import albums
from services.artwork_providers.base import Candidate
from services.covers import store_cover
from services.http_client import HttpClient
from services.metadata import read_track
from utils.files import replace
from utils.text import safe_filename

IMAGE_LIMIT = 80_000_000
PIXEL_LIMIT = 120_000_000
EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp", "TIFF": ".tif"}
IMAGE_FILTER = "Images (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"
FOLDERS = {"original": "ORIGINALS", "online": "ALTERNATIVES", "custom": "CUSTOM"}


class ArtworkError(Exception):
    """A failure whose text can be shown to the user."""


@dataclass
class Adjustment:
    """Crop box in source pixels, then an optional longest side."""
    box: tuple[int, int, int, int] | None = None
    size: int | None = None


def open_image(data: bytes) -> Image.Image:
    """Decode and check image bytes. The contents decide the type, never the file name."""
    try:
        image = Image.open(io.BytesIO(data), formats=list(EXTENSIONS))
        if image.width * image.height > PIXEL_LIMIT:
            raise ArtworkError("The image has too many pixels to open safely.")
        image.load()
    except (UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ArtworkError("This is not a JPG, PNG, WebP, BMP or TIFF image.") from error
    except (OSError, SyntaxError, ValueError) as error:
        raise ArtworkError("The image is damaged and could not be opened.") from error
    return image


def _flatten(image: Image.Image) -> Image.Image:
    """RGB for JPEG. Transparent areas become black rather than an arbitrary colour."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        base = Image.new("RGB", image.size)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return image.convert("RGB")


def encode(image: Image.Image, format_name: str, quality: int = 92) -> bytes:
    out = io.BytesIO()
    if format_name == "PNG":
        image = image if image.mode in ("RGB", "RGBA", "L") else image.convert("RGBA")
        image.save(out, "PNG", optimize=True)
    else:
        # Baseline rather than progressive: small players often decode only baseline JPEG.
        _flatten(image).save(out, "JPEG", quality=quality, progressive=False, optimize=True,
                             subsampling=0 if quality >= 90 else 2)
    return out.getvalue()


def adjust(data: bytes, change: Adjustment) -> bytes:
    """A new, separately stored version. The source bytes are never altered."""
    image = ImageOps.exif_transpose(open_image(data))
    if change.box:
        image = image.crop(change.box)
    if change.size and max(image.size) > change.size:
        image.thumbnail((change.size, change.size), Image.Resampling.LANCZOS)
    return encode(image, "PNG" if image.mode in ("RGBA", "LA", "P") else "JPEG", 95)


def render_for_files(data: bytes, size: int | None, format_name: str, quality: int) -> bytes:
    """The picture to embed: fits inside size x size, keeps its proportions, never enlarged."""
    image = ImageOps.exif_transpose(open_image(data))
    if size is None and image.format == format_name and not image.info.get("progressive"):
        return data
    if size and max(image.size) > size:
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
    return encode(image, format_name, quality)


class ArtworkManager:
    def __init__(self, db: Database, http: HttpClient):
        self.db, self.http = db, http

    def _store(self, data: bytes, album: dict, kind: str) -> int:
        digest = hashlib.sha256(data).hexdigest()
        existing = self.db.one("SELECT id, path FROM artwork WHERE sha256=?", (digest,))
        if existing and Path(existing["path"]).exists():
            return existing["id"]
        image = open_image(data)
        name = f"{safe_filename(album['artist'], limit=50)} - {safe_filename(album['title'], limit=60)}"
        folder = getattr(config, FOLDERS[kind]) / safe_filename(name, limit=115)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{image.width}x{image.height}-{digest[:12]}{EXTENSIONS[image.format]}"
        temporary = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
        temporary.write_bytes(data)
        replace(temporary, path)
        color = store_cover(data)[3]
        with self.db.write() as con:
            con.execute("INSERT INTO artwork (sha256,path,format,width,height,bytes,added_at) "
                        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET path=excluded.path",
                        (digest, str(path), image.format, image.width, image.height, len(data), time.time()))
            if color:
                con.execute("INSERT OR REPLACE INTO covers VALUES (?,?)", (digest, color))
            return con.execute("SELECT id FROM artwork WHERE sha256=?", (digest,)).fetchone()[0]

    def _attach(self, album_id: int, artwork_id: int, kind: str, source: str, url: str = "",
                release_id: str = "", info: str = "", cover_type: str = "Front") -> dict:
        with self.db.write() as con:
            con.execute("INSERT OR IGNORE INTO album_artwork (album_id,artwork_id,kind,source,source_url,"
                        "release_id,release_info,cover_type,added_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (album_id, artwork_id, kind, source, url, release_id, info, cover_type, time.time()))
        return self.db.one(self._SELECT + " WHERE aw.album_id=? AND aw.artwork_id=?", (album_id, artwork_id))

    _SELECT = ("SELECT aw.*, w.sha256, w.path, w.format, w.width, w.height, w.bytes "
               "FROM album_artwork aw JOIN artwork w ON w.id=aw.artwork_id")

    def _album(self, album_id: int) -> dict:
        found = albums.album(self.db, album_id)
        if not found:
            raise ArtworkError("This album is no longer in the library.")
        return found

    def items(self, album_id: int) -> list[dict]:
        return self.db.all(self._SELECT + " WHERE aw.album_id=? ORDER BY aw.kind='original' DESC, "
                           "aw.favorite DESC, aw.added_at DESC", (album_id,))

    def capture_original(self, album_id: int) -> None:
        """Copy the covers embedded in the album's files into the originals folder, once."""
        if self.db.value("SELECT 1 FROM album_artwork WHERE album_id=? AND kind='original'", (album_id,)):
            return
        album, seen = self._album(album_id), set()
        for track in albums.album_tracks(self.db, album_id):
            if not track["art_hash"] or track["art_hash"] in seen:
                continue
            seen.add(track["art_hash"])
            try:
                data = read_track(track["path"]).artwork
                if data:
                    self._attach(album_id, self._store(data, album, "original"), "original",
                                 "Embedded in your files", info=Path(track["path"]).name)
            except (ValueError, OSError, ArtworkError):
                continue

    def import_bytes(self, album_id: int, data: bytes, source: str, url: str = "") -> dict:
        if len(data) > IMAGE_LIMIT:
            raise ArtworkError(f"The image is larger than the {IMAGE_LIMIT // 1_000_000} MB limit.")
        return self._attach(album_id, self._store(data, self._album(album_id), "custom"), "custom", source, url)

    def import_file(self, album_id: int, path: Path | str) -> dict:
        path = Path(path)
        try:
            if path.stat().st_size > IMAGE_LIMIT:
                raise ArtworkError(f"The image is larger than the {IMAGE_LIMIT // 1_000_000} MB limit.")
            data = path.read_bytes()
        except OSError as error:
            raise ArtworkError(f"The file could not be opened: {error.strerror}") from error
        return self.import_bytes(album_id, data, f"Imported file {path.name}")

    def import_url(self, album_id: int, url: str, cancel=None, progress=None) -> dict:
        data = self.http.get_bytes(url.strip(), IMAGE_LIMIT, cancel, progress)
        return self.import_bytes(album_id, data, "Imported from the web", url.strip())

    def download(self, album_id: int, candidate: Candidate, cancel=None, progress=None) -> dict:
        existing = self.db.one(self._SELECT + " WHERE aw.album_id=? AND aw.source_url=?",
                               (album_id, candidate.image_url))
        if existing and Path(existing["path"]).exists():
            return existing
        self.http.allow("online_covers")
        data = self.http.get_bytes(candidate.image_url, IMAGE_LIMIT, cancel, progress)
        artwork_id = self._store(data, self._album(album_id), "online")
        return self._attach(album_id, artwork_id, "online", candidate.source, candidate.image_url,
                            candidate.release.id, candidate.release.summary(), candidate.cover_type)

    def data(self, item: dict) -> bytes:
        try:
            return Path(item["path"]).read_bytes()
        except OSError as error:
            raise ArtworkError("The saved image is missing from the artwork folder.") from error

    def save_adjusted(self, item: dict, change: Adjustment) -> dict:
        data = adjust(self.data(item), change)
        return self.import_bytes(item["album_id"], data, f"Adjusted from {item['source']}")

    def set_favorite(self, item_id: int, favorite: bool) -> None:
        with self.db.write() as con:
            con.execute("UPDATE album_artwork SET favorite=? WHERE id=?", (int(favorite), item_id))

    def select(self, album_id: int, item_id: int | None) -> None:
        """Choose the cover CATALOG shows and exports. Music files are not involved."""
        with self.db.write() as con:
            con.execute("UPDATE albums SET selected_id=? WHERE id=?", (item_id, album_id))
