from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

import config


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handler = RotatingFileHandler(config.LOGS / "catalog.log", maxBytes=2_000_000,
                                  backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        root.addHandler(console)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    def hook(kind, value, trace):
        logging.getLogger("crash").error("Unhandled error", exc_info=(kind, value, trace))

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
