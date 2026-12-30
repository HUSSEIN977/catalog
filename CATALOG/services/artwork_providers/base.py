"""The contract every online artwork source implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Release:
    id: str
    title: str
    artist: str
    group_id: str = ""
    date: str = ""
    country: str = ""
    edition: str = ""      # disambiguation, e.g. "deluxe edition"
    media: str = ""        # e.g. "2×12\" Vinyl"
    label: str = ""
    status: str = ""
    track_count: int = 0
    confidence: int = 0    # 0 to 100: how well it matches what was searched for

    @property
    def year(self) -> str:
        return self.date[:4]

    def summary(self) -> str:
        return ", ".join(p for p in (self.year, self.country, self.media, self.edition) if p)


@dataclass
class Candidate:
    source: str
    release: Release
    image_url: str
    thumb_url: str
    preview_url: str
    cover_type: str = "Front"
    page_url: str = ""
    comment: str = ""
    also_on: list[Release] = field(default_factory=list)   # other releases with the same picture


@dataclass
class ReleasePage:
    releases: list[Release]
    total: int
    next_offset: int
    exact: bool = True     # False when only a looser search found anything


class ArtworkProvider(ABC):
    name: str
    needs_key: bool = False

    @abstractmethod
    def find_releases(self, artist: str, album: str, keywords: str, offset: int, cancel) -> ReleasePage: ...

    @abstractmethod
    def candidates(self, release: Release, cancel) -> list[Candidate]: ...
