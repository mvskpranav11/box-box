"""API key setup dialog: paste, validate with a minimal call, save to keychain."""

from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from api_key import CONSOLE_URL, ValidationResult, save_key, validate_key

log = logging.getLogger(__name__)


class _ValidateThread(QThread):
    """Runs validate_key off the UI thread."""

    done = Signal(object)  # ValidationResult

    def __init__(self, key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._key = key

    def run(self) -> None:
        self.done.emit(validate_key(self._key))


class ApiKeyDialog(QDialog):
    """Modal dialog that only accepts once a key validates and is saved."""

    def __init__(self, reason: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("BOX BOX — Anthropic API key")
        self.setMinimumWidth(460)
        self._thread: _ValidateThread | None = None
        self._build_ui(reason)

    def _build_ui(self, reason: str) -> None:
        intro = QLabel(
            "BOX BOX uses your own Anthropic API key. "
            f'Create one at <a href="{CONSOLE_URL}">console.anthropic.com</a> and paste it below. '
            "It is stored in your system keychain, never in a file."
        )
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)

        self.reason_label = QLabel(reason)
        self.reason_label.setWordWrap(True)
        self.reason_label.setStyleSheet("color: #c0392b;")
        self.reason_label.setVisible(bool(reason))

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("sk-ant-...")
        self.key_edit.returnPressed.connect(self._on_validate)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)

        self.save_button = QPushButton("Validate && Save")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._on_validate)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_button)

        layout = QVBoxLayout(self)
        for w in (intro, self.reason_label, self.key_edit, self.status_label):
            layout.addWidget(w)
        layout.addLayout(buttons)

    def _set_busy(self, busy: bool) -> None:
        self.save_button.setEnabled(not busy)
        self.key_edit.setEnabled(not busy)

    def _on_validate(self) -> None:
        if self._thread is not None:
            return
        self._set_busy(True)
        self.status_label.setStyleSheet("")
        self.status_label.setText("Checking key…")
        self._thread = _ValidateThread(self.key_edit.text(), self)
        self._thread.done.connect(self._on_result)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _on_result(self, result: ValidationResult) -> None:
        self._thread = None
        self._set_busy(False)
        if not result.ok:
            log.info("API key validation failed: %s", result.status.value)
            self.status_label.setStyleSheet("color: #c0392b;")
            self.status_label.setText(result.message)
            return
        try:
            save_key(self.key_edit.text())
        except Exception as exc:  # noqa: BLE001
            log.error("Could not save key to keychain: %s", type(exc).__name__)
            self.status_label.setStyleSheet("color: #c0392b;")
            self.status_label.setText("Key is valid, but saving to the keychain failed.")
            return
        self.key_edit.clear()
        self.accept()

    def reject(self) -> None:
        if self._thread is not None:
            self._thread.wait(20_000)
        super().reject()
