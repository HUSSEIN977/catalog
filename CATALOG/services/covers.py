"""Small cached covers for the album grid, and the spine colour taken from each cover."""
from __future__ import annotations

import colorsys
import hashlib
import io
import os
import threading
from pathlib import Path

from PIL import Image

import config
from utils.files import replace

SIZE = 320


def cover_path(digest: str) -> Path:
    return config.COVERS / digest[:2] / f"{digest}.jpg"


def spine_color(image: Image.Image) -> str:
    """The most common reasonably vivid colour, falling back to the plain average."""
    small = image.convert("RGB").resize((24, 24))
    buckets: dict[tuple, list] = {}
    for r, g, b in small.get_flattened_data():
        buckets.setdefault((r >> 5, g >> 5, b >> 5), []).append((r, g, b))

    def score(pixels):
        r, g, b = pixels[0]
        _, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        return len(pixels) * (0.25 + saturation) * (0.2 + value)

    best = max(buckets.values(), key=score)
    return "#%02x%02x%02x" % tuple(sum(c) // len(best) for c in zip(*best))


def accent(image: Image.Image) -> str | None:
    """The strongest real colour in a mostly white, grey or black cover, or None when there is none."""
    small, hues = image.convert("RGB").resize((32, 32)), {}
    for pixel in small.get_flattened_data():
        hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in pixel))
        if saturation > .3 and value > .22:
            hues.setdefault(int(hue * 12), []).append(pixel)
    best = max(hues.values(), key=len, default=[])
    if len(best) < 1024 * .04:
        return None
    return "#%02x%02x%02x" % tuple(sum(c) // len(best) for c in zip(*best))


def store_cover(data: bytes) -> tuple[str, int, int, str | None]:
    """Cache a small copy. Returns hash, width, height, and a colour when the cover is new."""
    digest = hashlib.sha256(data).hexdigest()
    target = cover_path(digest)
    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
        if target.exists():
            return digest, width, height, None
        image.draft("RGB", (SIZE * 2, SIZE * 2))
        small = image.convert("RGB")
        small.thumbnail((SIZE, SIZE))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    small.save(temporary, "JPEG", quality=88)
    try:
        replace(temporary, target)
    except PermissionError:
        temporary.unlink(missing_ok=True)
        if not target.exists():            # otherwise another thread stored the same cover first
            raise
    return digest, width, height, spine_color(small)
