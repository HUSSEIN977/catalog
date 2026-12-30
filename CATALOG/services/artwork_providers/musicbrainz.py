"""MusicBrainz release search with images from the Cover Art Archive.

https://musicbrainz.org/doc/MusicBrainz_API
https://musicbrainz.org/doc/Cover_Art_Archive/API
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlencode

from rapidfuzz import fuzz

from services.artwork_providers.base import ArtworkProvider, Candidate, Release, ReleasePage
from services.http_client import DAY, HttpClient
from utils.text import normalize, split_artists

PAGE = 25
_NOISE = (r"deluxe|expanded|remaster(?:ed)?|anniversary|edition|version|bonus|explicit|single|ep|"
          r"special|extended|collector'?s|super|original motion picture|soundtrack|reissue|mono|stereo")


def _https(url: str) -> str:
    return re.sub(r"^http://", "https://", url or "")


def _phrase(text: str) -> str:
    return '"' + re.sub(r'(["\\])', r"\\\1", text) + '"'


def _words(text: str) -> str:
    """Plain words for a loose query, with Lucene's special characters removed."""
    words = re.sub(r"[^\w\s]", " ", text).split()
    return " ".join(w.lower() for w in words)   # lower case so AND/OR/NOT are not operators


def clean_album(title: str) -> str:
    """'Surfer Rosa (2007 Remaster)' -> 'Surfer Rosa'. Only edition notes are dropped."""
    title = re.sub(rf"\s*[(\[][^)\]]*\b(?:{_NOISE})\b[^)\]]*[)\]]", "", title, flags=re.I)
    title = re.sub(rf"\s+-\s+[^-]*\b(?:{_NOISE})\b[^-]*$", "", title, flags=re.I)
    return title.strip()


def confidence(artist: str, album: str, release: Release) -> int:
    def ratio(a, b):
        return fuzz.ratio(normalize(a), normalize(b))

    title = max(ratio(album, release.title), ratio(clean_album(album), clean_album(release.title)) - 3)
    if not artist:
        return max(0, round(title))
    names = max([ratio(name, release.artist) for name in split_artists(artist)] or [0])
    names = max(names, fuzz.token_set_ratio(artist.casefold(), release.artist.casefold()) - 5)
    return max(0, min(100, round(title * 0.6 + names * 0.4)))


class MusicBrainzProvider(ArtworkProvider):
    name = "Cover Art Archive"
    api = "https://musicbrainz.org/ws/2/release/"
    archive = "https://coverartarchive.org/release/"

    def __init__(self, http: HttpClient):
        self.http = http

    def _search(self, query: str, offset: int, cancel) -> dict:
        url = self.api + "?" + urlencode({"query": query, "fmt": "json", "limit": PAGE, "offset": offset})
        return self.http.get_json(url, cancel, max_age=7 * DAY) or {}

    def _queries(self, artist: str, album: str, keywords: str) -> list[str]:
        if keywords.strip():
            words = _words(keywords)
            # Each word may match the title or the artist, so "sade diamond life" works as typed.
            return [" AND ".join(f"(release:{w} OR artist:{w})" for w in words.split())] if words else []
        lead = (split_artists(artist) or [""])[0]
        queries = []
        for title in dict.fromkeys((album.strip(), clean_album(album))):
            if title:
                queries.append(f"release:{_phrase(title)}" + (f" AND artist:{_phrase(lead)}" if lead else ""))
        title, name = _words(clean_album(album) or album), _words(lead)
        if title:
            queries.append(f"release:({title})" + (f" AND artist:({name})" if name else ""))
        return list(dict.fromkeys(queries))

    def find_releases(self, artist, album, keywords, offset, cancel) -> ReleasePage:
        queries = self._queries(artist, album, keywords)
        for query in queries:
            data = self._search(query, 0, cancel) if offset else None
            if data is not None and not data.get("releases"):
                continue            # the first page used a later query, so paging must too
            data = self._search(query, offset, cancel)
            if data.get("releases") or offset:
                releases = [self._release(item) for item in data.get("releases", [])]
                for release in releases:
                    release.confidence = (
                        round(fuzz.token_set_ratio(keywords.casefold(),
                                                   f"{release.artist} {release.title}".casefold()))
                        if keywords.strip() else confidence(artist, album, release))
                releases.sort(key=lambda r: (-r.confidence, r.status != "Official"))
                return ReleasePage(releases, int(data.get("count", 0)), offset + PAGE,
                                   not query.startswith("release:("))
        return ReleasePage([], 0, 0)

    @staticmethod
    def _release(item: dict) -> Release:
        credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in item.get("artist-credit", []))
        formats = Counter(m.get("format") or "" for m in item.get("media", []))
        media = " + ".join(f"{n}×{f}" if n > 1 else f for f, n in formats.items() if f)
        labels = [(x.get("label") or {}).get("name", "") for x in item.get("label-info", [])]
        return Release(
            id=item["id"], title=item.get("title", ""), artist=credit,
            group_id=item.get("release-group", {}).get("id", ""), date=item.get("date", ""),
            country=item.get("country", ""), edition=item.get("disambiguation", ""), media=media,
            label=next((x for x in labels if x), ""), status=item.get("status", ""),
            track_count=sum(m.get("track-count", 0) for m in item.get("media", [])))

    def candidates(self, release, cancel) -> list[Candidate]:
        data = self.http.get_json(self.archive + release.id, cancel)
        found = []
        for image in (data or {}).get("images", []):
            full = _https(image.get("image", ""))
            if not full or full.lower().endswith(".pdf"):
                continue
            thumbs = image.get("thumbnails", {})
            small = thumbs.get("250") or thumbs.get("small") or full
            large = thumbs.get("1200") or thumbs.get("500") or thumbs.get("large") or full
            kinds = image.get("types") or (["Front"] if image.get("front") else ["Unspecified"])
            found.append(Candidate(
                source=self.name, release=release, image_url=full, thumb_url=_https(small),
                preview_url=_https(large), cover_type=", ".join(kinds), comment=image.get("comment", ""),
                page_url=f"https://musicbrainz.org/release/{release.id}/cover-art"))
        return found
