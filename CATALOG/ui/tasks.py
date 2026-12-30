"""Background work. Functions run on worker threads; callbacks always run on the GUI thread."""
from __future__ import annotations

import logging
import threading
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

from services.http_client import Cancelled

log = logging.getLogger(__name__)


class _Bridge(QObject):
    call = Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def _run(self, function):
        try:
            function()
        except Exception:
            log.exception("A callback failed")


class Task(QRunnable):
    def __init__(self, owner: "Tasks", work, done, failed, critical: bool, keep_result: bool):
        super().__init__()
        self.setAutoDelete(False)
        self.owner, self.work, self.done, self.failed = owner, work, done, failed
        self.cancelled, self.critical = threading.Event(), critical
        self.keep_result = keep_result or critical

    def cancel(self) -> None:
        self.cancelled.set()

    def post(self, function: Callable, *args) -> None:
        """Run something on the GUI thread, unless this task was cancelled meanwhile."""
        self.owner.bridge.call.emit(lambda: None if self.cancelled.is_set() else function(*args))

    def run(self) -> None:
        finish = None
        try:
            result = self.work(self)
            finish = lambda: self.done and self.done(result)
        except Cancelled:
            self.cancelled.set()
        except Exception as error:
            log.warning("Background task failed: %s", error, exc_info=True)
            caught = error
            finish = lambda: self.failed and self.failed(caught)
        self.owner.bridge.call.emit(lambda: self.owner._finished(self, finish))


class Tasks:
    def __init__(self):
        self.bridge = _Bridge()
        self.active: set[Task] = set()
        self.pools = {"work": QThreadPool(), "images": QThreadPool(), "local": QThreadPool()}
        self.pools["work"].setMaxThreadCount(4)
        self.pools["images"].setMaxThreadCount(6)
        self.closing = False

    def start(self, work, done=None, failed=None, pool: str = "work", critical: bool = False,
              keep_result: bool = False) -> Task:
        """critical: must finish its current file. keep_result: report even when it was stopped."""
        task = Task(self, work, done, failed, critical, keep_result)
        self.active.add(task)
        self.pools[pool].start(task)
        return task

    def _finished(self, task: Task, finish) -> None:
        self.active.discard(task)
        # Tasks that keep partial results report after a stop too: the user must learn what was done.
        if finish and not self.closing and (task.keep_result or not task.cancelled.is_set()):
            finish()

    def shutdown(self) -> bool:
        """Cancel everything and wait. File-changing tasks always finish their current file."""
        self.closing = True
        critical = any(t.critical for t in self.active)
        for task in self.active:
            task.cancel()
        for name in ("images", "local"):
            self.pools[name].clear()
        return all([pool.waitForDone(-1 if critical and name == "work" else 3000)
                    for name, pool in self.pools.items()])
