"""What the shelf can filter, sort and group by. Genres come from the files, or from your CSV list where a file has none."""
from __future__ import annotations

import colorsys
import re
from collections import Counter, defaultdict

import config
from database import Database
from services import albums, language, vinyl
from services.spotify_import import MOODS, genre_name
from utils.text import base_title, normalize, split_artists

ARABIC, ENGLISH, FOREIGN = "Arabic", "English", "Other languages"
LANGUAGES = {language.ARABIC: ARABIC, language.ENGLISH: ENGLISH, language.FOREIGN: FOREIGN}
SPOKEN = (("All", ()), (ENGLISH, (ENGLISH,)), ("Not English", (ARABIC, FOREIGN)), (ARABIC, (ARABIC,)))      # what can be shown
UNKNOWN = {"genres": "No genre", "moods": "No mood", "decade": "No date"}
NEEDS = {"lyrics": "Missing lyrics", "genre": "Missing genre", "artwork": "Missing cover", "small": "Small cover",
         "numbers": "Missing track numbers", "twice": "More than one version", "has_lyrics": "Has all lyrics"}
SIZES = ("One song", "2 to 6 songs", "7 songs or more")


def facts(db: Database) -> list[dict]:
    """Every album, with its language, genres, moods, decade, size and what it still needs."""
    spoken, listed = language.languages(db), {}
    colors = vinyl.palette(db)
    numbers = db.setting("track_numbers") == "1"
    csv_genres = vinyl.csv_genres(db)
    for row in db.all("SELECT track_id, genre, mood FROM spotify WHERE track_id IS NOT NULL AND state='owned' "
                      "ORDER BY decided DESC, score DESC, id DESC"):
        extra = listed.setdefault(row["track_id"], {"genre": "", "mood": ""})
        for field in ("genre", "mood"):
            if not extra[field]:
                extra[field] = row[field]
    songs = defaultdict(list)
    for song in db.all(f"SELECT t.* FROM tracks t WHERE {albums.LIVE} AND t.album_id IS NOT NULL"):
        songs[song["album_id"]].append(song)
    found, versions = albums.albums(db), Counter()
    yours = {r["album_id"]: r["mood"] for r in db.all("SELECT * FROM album_moods")}
    for album in found:
        own = songs[album["id"]]
        genres, moods = Counter(), Counter()
        for song in own:
            extra = listed.get(song["id"]) or {"genre": "", "mood": ""}
            text = csv_genres.get(str(song["id"])) or extra["genre"] or song["genre"]
            genres.update(dict.fromkeys(genre_name(g) for g in re.split(r"[,;|]", text or "") if g.strip()).keys())
            if extra["mood"]:
                moods[extra["mood"]] += 1
        said = Counter(spoken.get(s["id"], language.ENGLISH) for s in own)
        album["language"] = LANGUAGES[max((language.ARABIC, language.ENGLISH, language.FOREIGN), key=lambda k: said[k])]
        album["genres"] = [g for g, _ in genres.most_common()] or [UNKNOWN["genres"]]
        album["vinyl_genre"] = vinyl.genre_for(album["genres"], colors)
        album["vinyl_color"] = colors[album["vinyl_genre"]]
        # One happy song does not make a happy album: a mood counts when a third of the songs share it.
        album["moods"] = [m for m, n in moods.most_common() if n * 3 >= sum(moods.values())] or [UNKNOWN["moods"]]
        if album["id"] in yours:                       # your word wins over the list
            album["moods"] = [yours[album["id"]] or UNKNOWN["moods"]]
        album["decade"] = f"{album['year'] // 10 * 10}s" if album["year"] else UNKNOWN["decade"]
        album["songs"] = SIZES[0] if len(own) == 1 else SIZES[1] if len(own) < 7 else SIZES[2]
        album["added"] = max((s["id"] for s in own), default=0)
        bare = [s for s in own if not s["has_lyrics"] and not s["lyrics_file"]]
        needs = {"lyrics" if bare else "has_lyrics"}
        if any(not s["genre"] for s in own):
            needs.add("genre")
        if numbers and any(not s["track_no"] for s in own):
            needs.add("numbers")
        if not album["cover"]:
            needs.add("artwork")
        elif all(s["art_hash"] and min(s["art_width"], s["art_height"]) < config.LOW_RES_ARTWORK for s in own):
            needs.add("small")
        album["needs"], album["version_key"] = needs, version_key(album)
        versions[album["version_key"]] += 1
    for album in found:
        if versions[album["version_key"]] > 1:
            album["needs"].add("twice")
    return found


def set_mood(db: Database, album_id: int, mood: str | None) -> None:
    """Your own mood for an album. Empty means it has none; None goes back to the moods in your list."""
    with db.write() as con:
        if mood is None:
            con.execute("DELETE FROM album_moods WHERE album_id=?", (album_id,))
        else:
            con.execute("INSERT OR REPLACE INTO album_moods VALUES (?,?)", (album_id, mood))


def own_moods(db: Database) -> list[dict]:
    return db.all("SELECT m.album_id, m.mood, a.title, a.artist FROM album_moods m JOIN albums a ON a.id=m.album_id "
                  "WHERE EXISTS (SELECT 1 FROM tracks t WHERE t.album_id=a.id AND t.missing=0) ORDER BY a.title COLLATE NOCASE")


def version_key(album: dict) -> str:
    """The same for an album and its remastered, deluxe or anniversary edition."""
    lead = next(iter(split_artists(album["artist"])), "")
    return f"{normalize(lead)}|{normalize(base_title(album['title']))}"


def _color(album: dict) -> tuple:
    try:
        red, green, blue = (int(album["color"][i:i + 2], 16) / 255 for i in (1, 3, 5))
    except (TypeError, ValueError):
        return 2, 0, 0
    hue, light, strength = colorsys.rgb_to_hls(red, green, blue)
    grey = strength < .14 or not .06 < light < .94
    return (1, light, 0) if grey else (0, round(hue * 24), light)


_name = lambda a: (normalize(a["artist"]), a["year"] or 0, normalize(a["title"]))
SORTS = {
    "artist": ("Artist", _name), "title": ("Album name", lambda a: normalize(a["title"])),
    "newest": ("Newest first", lambda a: -(a["year"] or 0)), "oldest": ("Oldest first", lambda a: a["year"] or 9999),
    "added": ("Recently added", lambda a: -a["added"]), "most": ("Most songs", lambda a: -a["track_count"]),
    "color": ("Colour of the cover", _color),
}
GROUPS = {"none": "One long shelf", "language": "Language", "vinyl_genre": "Genre", "moods": "Mood", "decade": "Decade"}
MOST_GENRES = 24                     # shelves of their own; rarer genres share one


def matches(album: dict, chosen: dict[str, set[str]]) -> bool:
    """Within one filter any choice will do; every filter that is used has to fit."""
    for name, wanted in chosen.items():
        if wanted:
            value = album[name]
            if not wanted & ({value} if isinstance(value, str) else set(value)):
                return False
    return True


def options(found: list[dict], name: str) -> list[tuple[str, int]]:
    """The choices one filter offers, with how many albums each has."""
    count = Counter()
    for album in found:
        value = album[name]
        count.update({value} if isinstance(value, str) else set(value))
    order = {"moods": lambda k: (MOODS.index(k) if k in MOODS else 50, k), "decade": lambda k: (k[0] == "N", k),
             "language": lambda k: k, "songs": SIZES.index, "needs": list(NEEDS).index}
    key = order.get(name) or (lambda k: (k == UNKNOWN["genres"], -count[k], k))
    return [(k, count[k]) for k in sorted(count, key=key)]


def arrange(found: list[dict], sort: str, group: str) -> tuple[list[dict], list[tuple[int, str]]]:
    """The albums in order, and where each labelled part of the bookcase starts."""
    ordered = sorted(sorted(found, key=_name), key=SORTS[sort][1])
    if group == "none":
        return ordered, []
    first = lambda a: a[group] if isinstance(a[group], str) else a[group][0]
    names = Counter(first(a) for a in ordered)
    if group == "genres":
        common = {g for g, _ in names.most_common(MOST_GENRES)}
        label = lambda a: first(a) if first(a) in common else "Other genres"
        order = {g: i for i, (g, _) in enumerate(names.most_common())} | {"Other genres": 9998, UNKNOWN["genres"]: 9999}
    else:
        label = first
        order = {g: i for i, (g, _) in enumerate(options(ordered, group))}
    parts = defaultdict(list)
    for album in ordered:
        parts[label(album)].append(album)
    result, starts = [], []
    for name in sorted(parts, key=lambda n: order.get(n, 0)):
        starts.append((len(result), name))
        result += parts[name]
    return result, starts
