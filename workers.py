"""Generic cancellable background task on a QThread.

The task function gets a `TaskIO` to report step lines, stream tokens and check for
cancellation. Results/errors come back to the main thread through Qt signals.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from tools.base import Cancelled

log = logging.getLogger(__name__)


class TaskIO:
    """Handed to the task function: report progress, check cancellation."""

    def __init__(self, worker: TaskWorker, should_stop: Callable[[], bool]) -> None:
        self._worker = worker
        self.should_stop = should_stop

    def step(self, text: str) -> None:
        self._worker.step.emit(text)

    def token(self, text: str) -> None:
        self._worker.token.emit(text)

    def progress(self, percent: int) -> None:
        self._worker.progress.emit(percent)

    def phase(self, name: str) -> None:
        """Agent phase for the state machine: THINKING / ACTING / ANSWERING."""
        self._worker.phase.emit(name)

    def clear(self) -> None:
        """Drop text streamed so far (the model switched to a tool call)."""
        self._worker.cleared.emit()


class TaskWorker(QThread):
    """Runs `fn(io)` off the UI thread. Emits succeeded(result) or failed(message);
    nothing if the task was cancelled."""

    step = Signal(str)
    token = Signal(str)
    progress = Signal(int)
    phase = Signal(str)
    cleared = Signal()
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, name: str, fn: Callable[[TaskIO], Any],
                 should_stop: Callable[[], bool], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self._fn = fn
        self._should_stop = should_stop

    def run(self) -> None:
        try:
            result = self._fn(TaskIO(self, self._should_stop))
        except Cancelled:
            log.info("Task %s cancelled", self.objectName())
            return
        except Exception as exc:  # noqa: BLE001 - report, never crash
            log.exception("Task %s failed", self.objectName())
            self.failed.emit(str(exc))
            return
        if not self._should_stop():
            self.succeeded.emit(result)
