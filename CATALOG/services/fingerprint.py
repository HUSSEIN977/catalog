"""Optional audio fingerprints from Chromaprint's fpcalc program. Works without it, minus this check."""
from __future__ import annotations

import json
import shutil
import subprocess
from array import array
from collections import Counter, defaultdict
from pathlib import Path

import config

DOWNLOAD_PAGE = "https://acoustid.org/chromaprint"


def program() -> str | None:
    local = config.HOME / "tools" / "fpcalc.exe"
    return str(local) if local.is_file() else shutil.which("fpcalc")


def calculate(path: str, tool: str) -> bytes:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run([tool, "-raw", "-json", "-length", "120", path], capture_output=True, timeout=120,
                            creationflags=flags)
    try:
        return array("I", json.loads(result.stdout)["fingerprint"]).tobytes()
    except (ValueError, KeyError, TypeError, OverflowError) as error:
        raise ValueError(f"No fingerprint for {Path(path).name}") from error


def similarity(first: bytes, second: bytes) -> int:
    """0 to 100. Lines the two up first, so a different lead-in does not matter."""
    a, b = array("I", first), array("I", second)
    where = defaultdict(list)
    for index, value in enumerate(a):
        where[value].append(index)
    offsets = Counter(i - j for j, value in enumerate(b) for i in where.get(value, ())[:20])
    best = 0.0
    for offset, _ in [*offsets.most_common(2), (0, 0)]:
        start, stop = max(0, offset), min(len(a), len(b) + offset)
        if stop - start < min(len(a), len(b), 80) * 0.6:
            continue
        wrong = sum((a[i] ^ b[i - offset]).bit_count() for i in range(start, stop))
        best = max(best, 1 - 2 * wrong / (32 * (stop - start)))      # unrelated audio differs in half its bits
    return round(max(0.0, best) * 100)


def candidates(prints: dict[int, bytes], shared: int = 12) -> set[tuple[int, int]]:
    """Track pairs with several identical fingerprint values: the only ones worth comparing fully."""
    index = defaultdict(set)
    for track, data in prints.items():
        for value in set(array("I", data)):
            index[value].add(track)
    counts = Counter()
    for tracks in index.values():
        if 2 <= len(tracks) <= 12:                   # values found everywhere are silence, not music
            ordered = sorted(tracks)
            counts.update((x, y) for i, x in enumerate(ordered) for y in ordered[i + 1:])
    return {pair for pair, count in counts.items() if count >= shared}
