"""The light behind the window: a cover blurred until only its colours are left, dark enough for white text on top."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter

from database import Database
from services import albums
from services.covers import cover_path
from services.metadata import read_track

SIZE = (480, 300)
# How strong the light is: the brightest it may get (relative luminance; white text keeps a contrast above 7 on all three),
# how much darker parts are held back, and how full the colours are.
STRENGTHS = {"soft": (.03, .1, 1.25), "normal": (.07, .1, 1.5), "strong": (.09, .035, 1.85)}
PINK = (255, 104, 150)


def _light(pixel) -> float:
    r, g, b = ((c / 255) ** 2.2 for c in pixel)
    return .2126 * r + .7152 * g + .0722 * b


def _dim(pixel, lightest: float = .07, knee: float = .1) -> tuple[int, int, int]:
    """Bright parts come down a lot and dark parts a little, so every cover ends up as a soft dark glow."""
    light = _light(pixel)
    if light <= 0:
        return 0, 0, 0
    factor = (lightest / (light + knee)) ** (1 / 2.2)
    return tuple(int(c * min(1.0, factor)) for c in pixel)


def _finish(small: Image.Image, strength: str = "normal") -> Image.Image:
    small.putdata([_dim(p, *STRENGTHS[strength][:2]) for p in small.get_flattened_data()])
    return small.resize(SIZE, Image.Resampling.BICUBIC)


def rest(color: tuple[int, int, int] = PINK, strength: str = "normal") -> Image.Image:
    """No cover to follow: black, with light of one colour from two corners."""
    small, (width, height) = Image.new("RGB", (64, 40)), (64, 40)
    for x in range(width):
        for y in range(height):
            near = lambda cx, cy, reach: max(0.0, 1 - (((x - cx) / width) ** 2 + ((y - cy) / height) ** 2) ** .5 / reach) ** 2
            part = min(1.0, near(4, 0, .85) * .55 + near(62, 40, .8) * .8)
            small.putpixel((x, y), tuple(int(c * part) for c in color))
    return _finish(small.filter(ImageFilter.GaussianBlur(2)), strength)


def make(digest: str | None, tone: tuple[int, int, int] | None = None, strength: str = "normal") -> Image.Image:
    """The glow of one cover. A mostly grey cover is tinted with its strongest colour, or with pink."""
    try:
        with Image.open(cover_path(digest)) as image:
            small = image.convert("RGB").resize((64, 64), Image.Resampling.BOX)
    except (OSError, TypeError):
        return rest(strength=strength)
    small = small.filter(ImageFilter.GaussianBlur(7))
    pixels = list(small.get_flattened_data())
    light = sum(map(_light, pixels)) / len(pixels)
    if light < .05:                                            # a nearly black cover still has to glow
        small = ImageEnhance.Brightness(small).enhance(min(2.6, (.05 / max(light, .001)) ** (1 / 2.2)))
    colourful = sum((max(p) - min(p)) / max(1, max(p)) for p in pixels) / len(pixels)
    if colourful < .22:
        small = Image.blend(small, Image.new("RGB", small.size, tone or PINK), .5)
    return _finish(ImageEnhance.Color(small).enhance(STRENGTHS[strength][2]), strength)


def full_cover(db: Database, album: dict) -> Image.Image | None:
    """The album's cover at its real size: the picture chosen in CATALOG, or the one inside the songs."""
    path = db.value("SELECT path FROM artwork WHERE sha256=?", (album["cover"],))
    if path and Path(path).is_file():
        sources = [lambda: Path(path).read_bytes()]
    else:
        sources = [lambda t=t: read_track(t["path"]).artwork for t in albums.album_tracks(db, album["id"])
                   if t["art_hash"] == album["cover"]][:2]
    for source in sources:
        try:
            data = source()
            if data:
                with Image.open(io.BytesIO(data)) as image:
                    image.draft("RGB", (1200, 1200))
                    image = image.convert("RGB")
                    image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
                    return image
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return None
