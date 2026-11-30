"""First-run / "Setup…" window: a checklist (Ollama, models, language pack, speech model, macOS
permissions) with a status and a Fix button per row. Checks run in a worker; downloads show
progress in their row. Nothing downloads until the user presses a button.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from setup_check import MAC_PANES, SetupItem, setup_complete
from tools.translate import LANGUAGES, language_name
from workers import TaskIO, TaskWorker

log = logging.getLogger(__name__)

STATUS = {True: "✅", False: "❌", None: "•"}


def source_language_choices(target: str) -> list[tuple[str, str]]:
    """(name, code) pairs a user can download a pack *from* into `target` (sorted by name)."""
    return sorted(((name, code) for code, name in LANGUAGES.items() if code != target and "(" not in name),
                  key=lambda pair: pair[0])


class SetupWindow(QDialog):
    """Checklist window. The app supplies the work functions; this only shows and dispatches."""

    finished_downloads = Signal()  # a fix completed: the app re-checks setup

    def __init__(self, gather: Callable[[], list[SetupItem]],
                 actions: dict[str, Callable[[str, TaskIO], str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("BOX BOX — Setup")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(620)
        self._gather = gather
        self._actions = actions  # "pull" / "speech" / "pack" -> fn(argument, io) -> status
        self._workers: set[TaskWorker] = set()
        self.rows: dict[str, dict[str, Any]] = {}

        self._summary = QLabel("Checking…")
        self._summary.setWordWrap(True)
        self._grid = QGridLayout()
        self._grid.setColumnStretch(2, 1)
        self.recheck_button = QPushButton("Check again")
        self.recheck_button.clicked.connect(self.refresh)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.recheck_button)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self._summary)
        layout.addLayout(self._grid)
        layout.addLayout(buttons)

    # ----- checking -----

    def refresh(self) -> None:
        """Re-run all checks off the UI thread."""
        self.recheck_button.setEnabled(False)
        self._summary.setText("Checking…")
        worker = TaskWorker("setup-check", lambda io: self._gather(), lambda: False, self)
        self._keep(worker)
        worker.succeeded.connect(self.show_items)
        worker.failed.connect(lambda msg: self._summary.setText(f"Check failed: {msg}"))
        worker.start()

    def show_items(self, items: list[SetupItem]) -> None:
        self.recheck_button.setEnabled(True)
        for row in self.rows.values():
            for widget in row["widgets"]:
                self._grid.removeWidget(widget)
                widget.deleteLater()
        self.rows.clear()
        for r, item in enumerate(items):
            self._add_row(r, item)
        self._summary.setText(
            "Everything is ready. Press the hotkey to start." if setup_complete(items) else
            "Fix the ❌ items below (each button says what it does; nothing downloads by itself).")
        self.adjustSize()

    def _add_row(self, r: int, item: SetupItem) -> None:
        status, label, detail = QLabel(STATUS[item.ok]), QLabel(f"<b>{item.label}</b>"), QLabel(item.detail)
        detail.setWordWrap(True)
        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.hide()
        widgets: list[QWidget] = [status, label, detail, progress]
        button = None
        if item.action:
            button = QPushButton(item.action_label or "Fix")
            button.clicked.connect(lambda _=False, it=item: self.run_action(it))
            widgets.append(button)
        for col, widget in enumerate((status, label, detail)):
            self._grid.addWidget(widget, r * 2, col)
        if button is not None:
            self._grid.addWidget(button, r * 2, 3)
        self._grid.addWidget(progress, r * 2 + 1, 2, 1, 2)
        self.rows[item.key] = {"item": item, "widgets": widgets, "detail": detail,
                               "progress": progress, "button": button}

    # ----- fixing -----

    def run_action(self, item: SetupItem) -> None:
        kind, _, arg = item.action.partition(":")
        if kind == "url":
            QDesktopServices.openUrl(QUrl(arg))
        elif kind == "panes":
            for pane in arg.split(","):
                QDesktopServices.openUrl(QUrl(MAC_PANES[pane]))
        elif kind == "pack":
            choices = source_language_choices(arg)
            name, ok = QInputDialog.getItem(self, "Language pack", f"Translate from which language "
                                            f"into {language_name(arg)}?", [n for n, _ in choices], 0, False)
            if ok:
                source = dict(choices)[name]
                self._download(item, "pack", f"{source}-{arg}")
        elif kind in ("pull", "speech", "ocrscript"):
            self._download(item, kind, arg)

    def _download(self, item: SetupItem, kind: str, arg: str) -> None:
        row = self.rows[item.key]
        if row["button"] is not None:
            row["button"].setEnabled(False)
        row["progress"].setValue(0)
        row["progress"].show()
        row["detail"].setText("Downloading…")
        work = self._actions[kind]
        worker = TaskWorker(f"setup-{kind}", lambda io: work(arg, io), lambda: False, self)
        self._keep(worker)
        worker.progress.connect(lambda pct, bar=row["progress"]: self._set_progress(bar, pct))
        worker.succeeded.connect(lambda msg: self._download_done(item.key, msg))
        worker.failed.connect(lambda msg: self._download_failed(item.key, msg))
        worker.start()

    @staticmethod
    def _set_progress(bar: QProgressBar, pct: int) -> None:
        bar.setRange(0, 0 if pct < 0 else 100)
        if pct >= 0:
            bar.setValue(pct)

    def _download_done(self, key: str, msg: str) -> None:
        if key in self.rows:
            self.rows[key]["detail"].setText(msg)
            self.rows[key]["progress"].hide()
        self.finished_downloads.emit()
        self.refresh()

    def _download_failed(self, key: str, msg: str) -> None:
        if key in self.rows:
            row = self.rows[key]
            row["detail"].setText(f"Download failed: {msg}")
            row["progress"].hide()
            if row["button"] is not None:
                row["button"].setEnabled(True)
                row["button"].setText("Retry")

    def _keep(self, worker: TaskWorker) -> None:
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))

    def wait_for_workers(self, timeout_ms: int = 3000) -> None:
        for worker in list(self._workers):
            worker.wait(timeout_ms)
