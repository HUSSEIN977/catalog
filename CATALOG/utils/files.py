from __future__ import annotations

import os
import time
from pathlib import Path


def replace(source: Path, target: Path, patience: float = 3.0) -> None:
    """os.replace that waits out the short locks antivirus, indexing and players put on files."""
    deadline = time.monotonic() + patience
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)
