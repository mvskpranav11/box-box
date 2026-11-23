"""System tray / menu bar icon and menu."""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QInputDialog, QLineEdit, QMenu, QSystemTrayIcon, QWidget

from config import default_hotkey
from hotkey import Hotkey, HotkeyError, parse_hotkey


def make_tray_icon() -> QIcon:
    """Draw the icon in code: a bracketed 'B'. Template (mask) image on macOS."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor("black") if sys.platform == "darwin" else QColor("#e74c3c")
    p.setPen(QPen(color, 5))
    p.drawRoundedRect(QRectF(5, 5, 54, 54), 10, 10)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(38)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "B")
    p.end()
    icon = QIcon(pix)
    icon.setIsMask(sys.platform == "darwin")
    return icon


class Tray(QObject):
    """Tray icon with: hotkey line, setup line, Voice reply, Settings…, Setup…, Quit."""

    setup_check_requested = Signal()  # "Setup…" (checklist window)
    settings_requested = Signal()
    voice_reply_toggled = Signal(bool)
    hotkey_changed = Signal(object)  # Hotkey
    quit_requested = Signal()

    def __init__(self, hotkey: Hotkey, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hotkey = hotkey
        self.icon = QSystemTrayIcon(make_tray_icon())
        self.icon.setToolTip("BOX BOX")
        self._menu = QMenu()
        self._status = QAction("", self._menu)
        self._status.setEnabled(False)
        self._menu.addAction(self._status)
        self._setup_status = QAction("Ollama: checking…", self._menu)
        self._setup_status.setEnabled(False)
        self._menu.addAction(self._setup_status)
        self._menu.addSeparator()
        self._voice = QAction("Voice reply", self._menu)
        self._voice.setCheckable(True)
        self._voice.toggled.connect(self.voice_reply_toggled.emit)
        self._menu.addAction(self._voice)
        self._menu.addAction("Settings…", self.settings_requested.emit)
        self._menu.addAction("Setup…", self.setup_check_requested.emit)
        self._menu.addSeparator()
        self._menu.addAction("Quit BOX BOX", self.quit_requested.emit)
        self.icon.setContextMenu(self._menu)
        self._refresh_status()

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def notify(self, title: str, message: str, error: bool = False) -> None:
        """Show a tray balloon / notification."""
        kind = QSystemTrayIcon.MessageIcon.Warning if error else QSystemTrayIcon.MessageIcon.Information
        self.icon.showMessage(title, message, kind, 10_000)

    def set_hotkey(self, hotkey: Hotkey) -> None:
        self._hotkey = hotkey
        self._refresh_status()

    def set_voice_reply(self, on: bool) -> None:
        """Reflect the setting without emitting voice_reply_toggled."""
        self._voice.blockSignals(True)
        self._voice.setChecked(on)
        self._voice.blockSignals(False)

    def set_setup_status(self, text: str) -> None:
        """Update the disabled 'Ollama: …' line in the menu."""
        self._setup_status.setText(text)

    def _refresh_status(self) -> None:
        self._status.setText(f"BOX BOX — hotkey {self._hotkey.display()}")

    def open_hotkey_setting(self, problem: str = "") -> None:
        """Prompt for a new hotkey; emit hotkey_changed if valid and different."""
        example = "Modifiers + one letter/digit, e.g. " + default_hotkey()
        prompt = f"{problem}\n\n{example}" if problem else example
        current = self._hotkey.to_setting()
        while True:
            text, ok = QInputDialog.getText(
                QWidget(), "BOX BOX — Hotkey", prompt, QLineEdit.EchoMode.Normal, current
            )
            if not ok:
                return
            try:
                new = parse_hotkey(text)
            except HotkeyError as exc:
                prompt = f"{exc}\n\n{example}"
                current = text
                continue
            if new != self._hotkey:
                self.hotkey_changed.emit(new)
            return
