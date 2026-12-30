"""Run an artwork search and report candidates as they arrive."""
from __future__ import annotations

import hashlib
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable

from PIL import ImageFile

import config
from services.artwork_providers import active_providers
from services.artwork_providers.base import Candidate
from services.http_client import Cancelled, HttpClient, NetworkError
from utils.files import replace

log = logging.getLogger(__name__)
THUMB_LIMIT = 8_000_000
CACHE_LIMIT = 500_000_000


@dataclass
class SearchResult:
    releases: int
    total: int
    images: int
    next_offset: int | None
    exact: bool
    failed: int     # releases whose images could not be checked


class ArtworkSearch:
    def __init__(self, http: HttpClient):
        self.http = http
        self.providers = active_providers(http)

    def search(self, artist: str, album: str, keywords: str = "", offset: int = 0,
               cancel: threading.Event | None = None,
               on_candidates: Callable[[list[Candidate]], None] = lambda _: None,
               on_progress: Callable[[int, int], None] = lambda *_: None) -> SearchResult:
        self.http.allow("online_covers")
        cancel = cancel or threading.Event()
        releases = total = images = failed = 0
        more, exact, last_error = None, True, None
        for provider in self.providers:
            page = provider.find_releases(artist, album, keywords, offset, cancel)
            releases, total, exact = releases + len(page.releases), total + page.total, page.exact
            if page.next_offset < page.total:
                more = page.next_offset
            on_progress(0, len(page.releases))
            with ThreadPoolExecutor(6, thread_name_prefix="artwork") as pool:
                jobs = [pool.submit(provider.candidates, release, cancel) for release in page.releases]
                for done, job in enumerate(as_completed(jobs), 1):
                    try:
                        found = job.result()
                    except Cancelled:
                        raise
                    except NetworkError as error:
                        failed, last_error = failed + 1, error
                        continue
                    images += len(found)
                    if found:
                        on_candidates(found)
                    on_progress(done, len(page.releases))
            if last_error is not None and failed == len(page.releases):
                raise last_error
        return SearchResult(releases, total, images, more, exact, failed)

    def thumbnail(self, url: str, cancel=None) -> tuple[bytes, str]:
        """Thumbnail bytes and their hash, from the disk cache when possible."""
        name = hashlib.sha256(url.encode()).hexdigest()
        path = config.THUMBS / name[:2] / name
        try:
            data = path.read_bytes()
        except OSError:
            self.http.allow("online_covers")
            data = self.http.get_bytes(url, THUMB_LIMIT, cancel)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(f".{threading.get_ident()}.tmp")
            temporary.write_bytes(data)
            replace(temporary, path)
        return data, hashlib.sha256(data).hexdigest()

    def details(self, candidate: Candidate, cancel=None) -> dict:
        """Dimensions, format and size of the full image without downloading all of it."""
        self.http.allow("online_covers")
        data, size = self.http.get_head_bytes(candidate.image_url, 131072, cancel)
        parser = ImageFile.Parser()
        parser.feed(data)
        image = parser.image
        return {"width": image.width if image else None, "height": image.height if image else None,
                "format": image.format if image else None, "bytes": size}


def trim_thumbnail_cache(limit: int = CACHE_LIMIT) -> None:
    """Drop the oldest search thumbnails once the cache passes its limit."""
    files = [(p.stat(), p) for p in config.THUMBS.rglob("*") if p.is_file()]
    size = sum(stat.st_size for stat, _ in files)
    for stat, path in sorted(files, key=lambda item: item[0].st_mtime):
        if size <= limit:
            break
        path.unlink(missing_ok=True)
        size -= stat.st_size
