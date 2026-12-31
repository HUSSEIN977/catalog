"""Rockbox's own rules, taken from its source code: file order, database menus, covers and lyrics."""
from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field

MUSIC = {".mp3", ".m4a", ".m4b", ".mp4", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav", ".wma", ".aif", ".aiff", ".ape", ".wv", ".mpc"}
LYRICS = (".lrc", ".lrc8", ".snc", ".txt")
PICTURES = (".jpeg", ".jpg", ".bmp")
OTHER = {".png", ".m3u", ".m3u8"}                    # files Rockbox knows, apart from music, lyrics and pictures
MOST_FILES = 5000                                    # "max files in dir", as it comes
UNTAGGED = "<Untagged>"


# Order (firmware/common/strnatcmp.c) ----------------------------------------------
def _digit(value: int) -> bool:
    return 48 <= value <= 57


def natural(a: str, b: str) -> int:
    """strnatcasecmp: numbers by their value, everything else byte by byte without regard to A-Z case."""
    x, y = a.encode("utf-8", "surrogatepass") + b"\0", b.encode("utf-8", "surrogatepass") + b"\0"
    i = 0
    while True:
        p, q = x[i], y[i]
        if _digit(p) and _digit(q):
            j, bias = i, 0
            left = p == 48 or q == 48                # a leading zero: compared digit by digit
            while True:
                c, d = x[j], y[j]
                if not _digit(c) and not _digit(d):
                    break
                if not _digit(c):
                    return -1
                if not _digit(d):
                    return 1
                if c != d:
                    if left:
                        return -1 if c < d else 1
                    bias = bias or (-1 if c < d else 1)
                j += 1
            if bias:
                return bias
        if not p and not q:
            low, high = x.lower(), y.lower()
            return (low > high) - (low < high)
        p, q = 1 if p == 46 else p, 1 if q == 46 else q
        p, q = p + 32 if 65 <= p <= 90 else p, q + 32 if 65 <= q <= 90 else q
        if p != q:
            return -1 if p < q else 1
        i += 1


in_order = functools.cmp_to_key(natural)


# The card ---------------------------------------------------------------------------
def suffix(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


@dataclass
class File:
    path: str                                        # on the player, with a leading slash
    source: str                                      # the real file on this computer
    tags: dict | None = None                         # songs only
    inside: bool = False                             # a cover that CATALOG would take out of the source song

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[1]


@dataclass
class Folder:
    path: str
    folders: dict[str, "Folder"] = field(default_factory=dict)
    files: dict[str, File] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.path.rpartition("/")[2]


class Card:
    """Everything on the player's memory card."""

    def __init__(self) -> None:
        self.root = Folder("")
        self.by_path: dict[str, File] = {}
        self.songs: list[File] = []

    def add(self, path: str, source: str, tags: dict | None = None, inside: bool = False) -> File:
        folder = self.root
        *parts, name = path.strip("/").split("/")
        for part in parts:
            folder = folder.folders.setdefault(part, Folder(f"{folder.path}/{part}"))
        item = folder.files[name] = File(f"{folder.path}/{name}", source, tags, inside)
        self.by_path[item.path.casefold()] = item
        if suffix(name) in MUSIC:
            self.songs.append(item)
        return item

    def file(self, path: str) -> File | None:
        return self.by_path.get(path.casefold())     # the card does not tell capitals apart

    def folder(self, path: str) -> Folder | None:
        folder = self.root
        for part in filter(None, path.split("/")):
            folder = folder.folders.get(part)
            if folder is None:
                return None
        return folder

    def listing(self, folder: Folder, music_only: bool = False) -> list[Folder | File]:
        """What the Files screen shows: folders first, then files. Hidden files are left out."""
        known = MUSIC | {".m3u", ".m3u8"} if music_only else MUSIC | OTHER | set(LYRICS) | set(PICTURES)
        folders = [f for f in folder.folders.values() if not f.name.startswith(".")]
        files = [f for f in folder.files.values() if not f.name.startswith(".") and suffix(f.name) in known]
        shown = (folders + files)[:MOST_FILES]
        return sorted(shown, key=lambda e: (isinstance(e, File), in_order(e.name)))

    def in_folder(self, folder: Folder) -> list[File]:
        """The songs that play when you start one of them from Files."""
        return [e for e in self.listing(folder, True) if isinstance(e, File) and suffix(e.name) in MUSIC]


# Covers and lyrics --------------------------------------------------------------------
def clean(name: str) -> str:
    """fix_path_part: characters a file name cannot hold become an underscore."""
    return re.sub(r'[/<>:"\\|?*]', "_", name)


def _parents(path: str) -> list[str]:
    folder, found = path.rsplit("/", 1)[0], []
    while True:
        found.append(folder)
        if not folder:
            return found
        folder = folder.rsplit("/", 1)[0]


def cover_file(card: Card, song: File) -> File | None:
    """search_albumart_files: which picture file belongs to a song without a usable cover inside."""
    tags, folders = song.tags or {}, _parents(song.path)
    album, artist = clean(tags.get("album") or ""), tags.get("album_artist") or tags.get("artist")
    here = folders[0]
    names = [song.path.rsplit(".", 1)[0]] + ([f"{here}/{album}"] if album else []) + [f"{here}/cover"]
    looks = [n + e for n in names for e in PICTURES] + [f"{here}/folder.jpg"]
    if artist and album:
        looks += [f"/.rockbox/albumart/{clean(f'{artist}-')}{album}{e}" for e in PICTURES]
    if len(folders) > 1:
        looks += [n + e for n in ([f"{folders[1]}/{album}"] if album else []) + [f"{folders[1]}/cover"] for e in PICTURES]
    return next((found for look in looks if (found := card.file(look))), None)


def lyrics_file(card: Card, song: File) -> File | None:
    """find_lrc_file: same name as the song or its title, beside it or in a folder above."""
    stem, title = song.name.rsplit(".", 1)[0], (song.tags or {}).get("title")
    names = [stem] + ([clean(title)] if title and title != stem else [])
    return next((found for folder in _parents(song.path) for e in LYRICS for name in names
                 if (found := card.file(f"{folder}/{name}{e}"))), None)


_TIME = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")


def read_lyrics(text: str) -> list[tuple[float | None, str]]:
    """Lines with their time in seconds, or with None when the words have no times."""
    timed, plain = [], []
    for line in text.lstrip("\ufeff").splitlines():
        times, words = _TIME.findall(line), _TIME.sub("", line).strip()
        if times:
            timed += [(int(m) * 60 + float(s.replace(":", ".")), words) for m, s in times]
        elif not re.match(r"\[[a-z#]+:.*\]$", words, re.I):
            plain.append((None, words))
    return sorted(timed, key=lambda t: t[0]) if timed else plain


# Database (apps/tagnavi.config) ------------------------------------------------------------
def clock(seconds: float | None) -> str:
    whole = int(seconds or 0)
    return f"{whole // 60:02}:{whole % 60:02}"


def song_label(song: File) -> str:
    """fmt_title: how the database writes a song."""
    tags = song.tags or {}
    title, length = tags.get("title"), clock(tags.get("duration"))
    if not title:
        return f"{UNTAGGED} - {length}"
    if (tags.get("disc_no") or 0) > 0:
        return f"{tags['disc_no']}.{tags.get('track_no') or 0:02}. {title} - {length}"
    if (tags.get("track_no") or 0) > 0:
        return f"{tags['track_no']:02}. {title} - {length}"
    return f"{title} - {length}"


def _tag(name: str) -> Callable[[File], str]:
    return lambda song: str((song.tags or {}).get(name) or UNTAGGED)


def _letter(name: str) -> Callable[[File], str]:
    return lambda song: (str((song.tags or {}).get(name) or "").strip()[:1].upper() or UNTAGGED)


ARTIST, ALBUM, ALBUM_ARTIST = (lambda s: str((s.tags or {}).get("artist") or (s.tags or {}).get("album_artist") or UNTAGGED),
                               _tag("album"), _tag("album_artist"))
# A menu is a list of (name, what comes next): either another menu or the levels to walk through.
LETTERS = [("Album Artists", [_letter("album_artist"), ALBUM_ARTIST, ALBUM]), ("Artists", [_letter("artist"), ARTIST, ALBUM]),
           ("Albums", [_letter("album"), ALBUM]), ("Tracks", [_letter("title")])]
TRACKS = [("Filename", "names"), ("Title", "titles"), ("Title (with track duration)", "lengths")]
DATABASE = [("Album Artist", [ALBUM_ARTIST, ALBUM]), ("Artist", [ARTIST, ALBUM]), ("Album", [ALBUM]),
            ("Genre", [_tag("genre"), ARTIST, ALBUM]), ("Year", [_tag("year"), ARTIST, ALBUM]),
            ("Composer", [_tag("composer"), ALBUM]), ("First Letter", LETTERS), ("Tracks by", TRACKS),
            ("Shuffle Songs", "shuffle"), ("Search", None), ("User Rating", None), ("Recently Added", None),
            ("Playback History", None), ("Same as currently played track", None), ("Custom menu", None)]


def groups(songs: list[File], level: Callable[[File], str]) -> dict[str, list[File]]:
    found: dict[str, list[File]] = {}
    for song in songs:
        found.setdefault(level(song), []).append(song)
    return {name: found[name] for name in sorted(found, key=in_order)}


def by_label(songs: list[File], label: Callable[[File], str] = song_label) -> list[File]:
    return sorted(songs, key=lambda s: in_order(label(s)))
