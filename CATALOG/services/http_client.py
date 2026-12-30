"""HTTP with an honest User-Agent, per-host rate limits, retries, size limits and a cache."""
from __future__ import annotations

import json
import logging
import threading
import time
from urllib.parse import urlsplit

import requests

import config
from database import Database

log = logging.getLogger(__name__)
TIMEOUT = (10, 30)
DAY = 86400
ATTEMPTS = 7          # about 45 seconds of patience with a busy server


class NetworkError(Exception):
    """A failure whose text can be shown to the user."""


class Cancelled(Exception):
    pass


class _RateLimiter:
    def __init__(self, interval: float):
        self.interval, self.next_slot, self.lock = interval, 0.0, threading.Lock()

    def wait(self, cancel: threading.Event | None) -> None:
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + self.interval
        delay = slot - now
        if delay > 0:
            if cancel is not None:
                if cancel.wait(delay):
                    raise Cancelled
            else:
                time.sleep(delay)


SWITCHES = {"online_lyrics": "Online lyrics are", "online_covers": "Online covers are",
            "online_artists": "Online artist pictures are", "online_tags": "Online tags are"}


class HttpClient:
    # MusicBrainz allows one request per second for each client.
    limits = {"musicbrainz.org": _RateLimiter(1.1), "lrclib.net": _RateLimiter(0.25),
              "api.deezer.com": _RateLimiter(0.13)}

    def __init__(self, db: Database):
        self.db = db
        self._local = threading.local()
        self.fresh_since = 0.0                      # "Search again" ignores answers older than this
        self.on_wait = lambda message: None         # told when a busy server makes us wait

    def allow(self, switch: str) -> None:
        """Stop here when this kind of lookup is switched off in Settings."""
        if self.db.setting(switch) == "0":
            raise NetworkError(f"{SWITCHES[switch]} switched off. You can turn them on in Settings, under Online.")

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = requests.Session()
        contact = self.db.setting("contact").strip() or "personal desktop music library manager"
        contact = contact.encode("ascii", "ignore").decode().replace("\r", " ").replace("\n", " ")
        session.headers["User-Agent"] = f"{config.APP_NAME}/{config.VERSION} ( {contact} )"
        return session

    def _request(self, url: str, cancel=None, headers=None) -> requests.Response:
        host = urlsplit(url).hostname or ""
        for attempt in range(ATTEMPTS):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            if host in self.limits:
                self.limits[host].wait(cancel)
            try:
                response = self._session().get(url, timeout=TIMEOUT, stream=True, headers=headers)
            except requests.exceptions.ConnectionError as error:
                log.warning("Connection to %s failed: %s", host, error)
                raise NetworkError(f"Could not connect to {host}. Check your internet connection, "
                                   "then try again.") from error
            except requests.exceptions.Timeout as error:
                raise NetworkError(f"{host} took too long to answer. Try again in a moment.") from error
            except requests.exceptions.RequestException as error:
                raise NetworkError(f"The address could not be opened: {error}") from error
            if response.status_code in (429, 500, 502, 503, 504) and attempt < ATTEMPTS - 1:
                # MusicBrainz says "Retry-After: 1" even when overloaded, so keep backing off as well.
                asked = response.headers.get("Retry-After", "")
                delay = max(float(asked) if asked.isdigit() else 0, 1.5 * 1.7 ** attempt)
                response.close()
                log.info("%s answered %s, retrying", host, response.status_code)
                self.on_wait(f"{host} is busy. Trying again ({attempt + 1} of {ATTEMPTS - 1})")
                if (cancel or threading.Event()).wait(min(delay, 20)):
                    raise Cancelled
                continue
            return response
        raise AssertionError("unreachable")

    def get_json(self, url: str, cancel=None, max_age: float = 30 * DAY, trim=None):
        """Fetch JSON, from the cache when fresh. Returns None for 404 ('nothing catalogued').

        `trim` cuts an answer down to what is worth caching.
        """
        cached = self.db.one("SELECT status, body, fetched_at FROM http_cache WHERE url=?", (url,))
        if cached:
            allowed = max_age if cached["status"] == 200 else min(max_age, 7 * DAY)
            if time.time() - cached["fetched_at"] < allowed and cached["fetched_at"] >= self.fresh_since:
                return json.loads(cached["body"]) if cached["status"] == 200 else None
        with self._request(url, cancel, {"Accept": "application/json"}) as response:
            host = urlsplit(url).hostname
            if response.status_code in (429, 503):
                raise NetworkError(f"{host} is overloaded right now. Try again in a minute.")
            if response.status_code not in (200, 404):
                raise NetworkError(f"{host} answered with error {response.status_code}. Try again later.")
            try:
                body = response.text if response.status_code == 200 else ""
                data = json.loads(body) if body else None
                if trim and data is not None:
                    data = trim(data)
                    body = json.dumps(data, ensure_ascii=False)
            except (ValueError, requests.exceptions.RequestException) as error:
                raise NetworkError(f"{host} sent an answer that could not be read. Try again.") from error
            with self.db.write() as con:
                con.execute("INSERT OR REPLACE INTO http_cache VALUES (?,?,?,?)",
                            (url, response.status_code, body, time.time()))
            return data

    def get_bytes(self, url: str, limit: int, cancel=None, progress=None) -> bytes:
        if urlsplit(url).scheme not in ("http", "https"):
            raise NetworkError("Enter an address that starts with http:// or https://.")
        with self._request(url, cancel) as response:
            if response.status_code != 200:
                raise NetworkError(f"The image could not be downloaded (error {response.status_code}).")
            total = int(response.headers.get("Content-Length") or 0)
            if total > limit:
                raise NetworkError(f"The file is larger than the {limit // 1_000_000} MB limit.")
            data = bytearray()
            try:
                for chunk in response.iter_content(65536):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled
                    data += chunk
                    if len(data) > limit:
                        raise NetworkError(f"The file is larger than the {limit // 1_000_000} MB limit.")
                    if progress:
                        progress(len(data), total)
            except requests.exceptions.RequestException as error:
                raise NetworkError("The download was interrupted. Try again.") from error
            return bytes(data)

    def get_head_bytes(self, url: str, count: int, cancel=None) -> tuple[bytes, int | None]:
        """The first bytes of a file and its total size: enough to learn an image's dimensions."""
        with self._request(url, cancel, {"Range": f"bytes=0-{count - 1}"}) as response:
            if response.status_code not in (200, 206):
                raise NetworkError(f"The image details could not be read (error {response.status_code}).")
            ranged = response.headers.get("Content-Range", "").rpartition("/")[2]
            size = ranged if response.status_code == 206 else response.headers.get("Content-Length", "")
            data = b""
            try:
                for chunk in response.iter_content(16384):
                    data += chunk
                    if len(data) >= count:
                        break
            except requests.exceptions.RequestException as error:
                raise NetworkError("The image details could not be read.") from error
            return data, int(size) if str(size).isdigit() else None
