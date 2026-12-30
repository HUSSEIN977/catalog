"""Text helpers shared by the scanner, search and UI."""
from __future__ import annotations

import re
import unicodedata

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def normalize(text: str | None) -> str:
    """Comparison key. Keeps letters of every script, so Arabic titles stay distinct."""
    raw = str(text or "").strip().casefold()
    decomposed = unicodedata.normalize("NFKD", raw)
    key = "".join(c for c in decomposed if c.isalnum())
    return key or re.sub(r"\s+", "", raw)


def split_artists(text: str | None) -> list[str]:
    """Split credits on ';' only: 'Tyler, The Creator' and 'Earth, Wind & Fire' are one name."""
    return [part.strip() for part in str(text or "").split(";") if part.strip()]


def display_artist(text: str | None) -> str:
    """The main artist. Whoever is named after the first is a guest, not another artist."""
    return next(iter(split_artists(text)), "")


def display_list(text: str | None) -> str:
    return ", ".join(split_artists(text))


_SMALL = {"a", "an", "and", "as", "at", "but", "by", "de", "for", "from", "in", "la", "of", "on", "or", "the", "to",
          "vs", "with", "n"}
_ALWAYS_SMALL = {"feat", "ft", "featuring"}


def title_case(text: str) -> str:
    """'blue in GREEN' -> 'Blue in GREEN'. Mixed-case words and short all-capital names are kept."""
    shouting = text.isupper() and len(text) > 5
    words = text.split(" ")
    result = []
    for index, word in enumerate(words):
        core = word.strip("()[]{}\"'.,!?:;-")
        if core.lower() in _ALWAYS_SMALL:
            result.append(word.lower())
        elif not core or any(c.isdigit() for c in core) or not core[0].isascii() or not any(c.isalpha() for c in core):
            result.append(word)
        elif core != core.lower() and core != core.upper() and core != core.capitalize():
            result.append(word)                                    # McCartney, iPhone
        elif core.isupper() and len(core) > 1 and not shouting:
            result.append(word)                                    # DNA, HELICOPTER
        else:
            lower = word.lower()
            first = index == 0 or index == len(words) - 1 or word[0] in "([" or words[index - 1][-1:] in ":-/"
            if core.lower() in _SMALL and not first:
                result.append(lower)
            else:
                at = next(i for i, c in enumerate(lower) if c.isalnum())
                result.append(lower[:at] + lower[at].upper() + lower[at + 1:])
    return " ".join(result)


_VERSION = (r"remaster(?:ed)?|live|acoustic|instrumental|demo|remix|mix|radio edit|edit|single|album version|version|"
            r"mono|stereo|deluxe|expanded|anniversary|edition|bonus|extended|unplugged|session|take|feat\.?|ft\.?|"
            r"featuring|with")


def base_title(text: str | None) -> str:
    """A title without its version or guest notes: 'Song - 2007 Remaster' -> 'Song'."""
    title = str(text or "")
    title = re.sub(rf"\s*[(\[][^)\]]*\b(?:{_VERSION})(?!\w)[^)\]]*[)\]]", "", title, flags=re.I)
    title = re.sub(rf"\s+-\s+[^-]*\b(?:{_VERSION})(?!\w).*$", "", title, flags=re.I)
    return title.strip() or str(text or "").strip()


def parse_year(text: str | None) -> int | None:
    match = re.search(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)", str(text or ""))
    return int(match.group(1)) if match else None


def safe_filename(text: str | None, fallback: str = "Unknown", limit: int = 80) -> str:
    """A name Windows accepts as a single path component."""
    name = unicodedata.normalize("NFC", str(text or ""))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip()[:limit].strip(" .")
    if not name:
        return fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name


def format_size(size: int | None) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def format_duration(seconds: float | None) -> str:
    total = int(round(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")
