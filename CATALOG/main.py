"""Start CATALOG."""
from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

import config


def main() -> int:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Catalog.MusicLibrary")
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    try:
        config.ensure_directories()
    except OSError as error:
        QMessageBox.critical(None, config.APP_NAME, f"CATALOG cannot write to {config.HOME}.\n\n{error}")
        return 1
    lock = QLockFile(str(config.HOME / "catalog.lock"))
    if not lock.tryLock(200):
        QMessageBox.information(None, config.APP_NAME, "CATALOG is already open.")
        return 0

    from database import Database
    from ui import theme
    from ui.context import Context
    from ui.main_window import MainWindow
    from utils.log import setup_logging

    setup_logging()
    log = logging.getLogger("main")
    log.info("%s %s started", config.APP_NAME, config.VERSION)
    try:
        db = Database()
    except Exception as error:
        log.exception("The database could not be opened")
        QMessageBox.critical(None, config.APP_NAME, f"{config.DB_PATH} could not be opened.\n\n{error}")
        return 1
    theme.set_text_size(db.setting("text_size"))
    theme.apply(app)
    context = Context(db)
    window = MainWindow(context)
    window.show()
    window.start()
    code = app.exec()
    finished = context.tasks.shutdown()
    log.info("Closed")
    lock.unlock()
    if not finished:
        # Only an unanswered network request can still be running here; do not keep the user waiting.
        logging.shutdown()
        os._exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
