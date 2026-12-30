"""Genre colors for the vinyl shelf and grid."""
import json
import re

DEFAULTS = {
    "Jazz": "#548cd4", "Pop": "#db5267", "Rock": "#d08045",
    "Metal": "#98a4ae", "Arabic Hip Hop": "#daab4a",
    "Hip Hop": "#ad74d2", "Soul": "#c89453", "Classical": "#779868",
    "Electronic": "#4eaaa8", "Other": "#88818e",
}


def palette(db):
    try:
        saved = json.loads(db.setting("vinyl_colors"))
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return DEFAULTS | {name: value for name, value in saved.items()
                       if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value)}


# Order matters for fusion tags. Jazz house and jazz rap remain Jazz.
FAMILIES = (
    ("Arabic Hip Hop", r"\b(?:arabic|arab|egyptian|levantine|maghrebi|khaleeji|عربي|العربي|عربية|العربية)\b.*\b(?:hip ?hop|rap|راب)\b|\b(?:hip ?hop|rap|راب)\b.*\b(?:arabic|arab|egyptian|levantine|maghrebi|khaleeji|عربي|العربي|عربية|العربية)\b"),
    ("Jazz", r"\bjazz\b"),
    ("Metal", r"\bmetal(?:core)?\b"),
    ("Rock", r"\b(?:rock|grunge|folk|punk|shoegaze|emo|post punk|postpunk|psychobilly)\b"),
    ("Hip Hop", r"\b(?:hip ?hop|rap|trap|boom bap|drill)\b"),
    ("Soul", r"\b(?:soul|funk|r b|rnb|rhythm and blues|motown|gospel)\b"),
    ("Classical", r"\b(?:classical|orchestral|baroque|opera|chamber music)\b"),
    ("Pop", r"\b(?:pop|kpop|jpop|citypop)\b"),
    ("Electronic", r"\b(?:electronic|electronica|house|techno|trance|disco|ambient|dubstep|edm|dnb|drum and bass|d b)\b"),
)
FAMILIES = tuple((name, re.compile(pattern)) for name, pattern in FAMILIES)


def _words(text):
    return re.sub(r"[^\w]+", " ", text.casefold()).strip()


def genre_for(genres, colors):
    """Use the first recognized tag and fold subgenres into their parent."""
    custom = {_words(name): name for name in colors if name not in DEFAULTS}
    for genre in genres:
        words = _words(genre)
        for name, pattern in FAMILIES:
            if pattern.search(words):
                return name
        if words in custom:
            return custom[words]
    return "Other"


def csv_genres(db):
    """Genres brought in through the Vinyl view, indexed by existing track ID."""
    try:
        values = json.loads(db.setting("vinyl_csv_genres"))
    except (TypeError, ValueError):
        return {}
    return values if isinstance(values, dict) else {}


def match_csv(db, path, cancel):
    from services import albums, spotify_import

    entries, _ = spotify_import.read_csv(path)
    finder = spotify_import.Finder(albums.tracks(db))
    matched = {}
    with_genres = 0
    for entry in entries:
        if cancel.is_set():
            return None
        if not entry["genre"]:
            continue
        with_genres += 1
        for score, track in finder.matches(entry):
            if score >= spotify_import.SURE:
                key = str(track["id"])
                if key not in matched or score > matched[key][0]:
                    matched[key] = score, entry["genre"]
    if not with_genres:
        raise ValueError("The CSV has no genres to import.")
    return {key: genre for key, (_, genre) in matched.items()}


def genre_order(db, names):
    try:
        saved = json.loads(db.setting("vinyl_genre_order"))
    except (TypeError, ValueError):
        saved = []
    ordered = [name for name in saved if isinstance(name, str) and name in names] if isinstance(saved, list) else []
    ordered.extend(sorted(set(names) - set(ordered), key=lambda name: (name == "Other", name.casefold())))
    return ordered
