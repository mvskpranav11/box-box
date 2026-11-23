"""BOX BOX entry point: `python main.py`."""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QSystemTrayIcon

from api_key import KeySource, KeyStatus, get_api_key, validate_key
from config import Settings, default_hotkey, load_settings, save_settings, settings_path
from controller import Controller
from hotkey import Hotkey, HotkeyError, HotkeyListener, parse_hotkey
from key_dialog import ApiKeyDialog
from logging_setup import setup_logging
from tray import Tray

log = logging.getLogger("box_box")


def hide_dock_icon() -> None:
    """macOS: run as a menu-bar-only app (no Dock icon). No-op elsewhere."""
    if sys.platform != "darwin":
        return
    try:
        import objc  # pyobjc-core, installed with pynput on macOS

        ns_app = objc.lookUpClass("NSApplication").sharedApplication()
        ns_app.setActivationPolicy_(1)  # NSApplicationActivationPolicyAccessory
    except Exception:  # noqa: BLE001
        log.warning("Could not hide Dock icon")


def resolve_hotkey(settings: Settings) -> Hotkey:
    """Parse the configured hotkey, falling back to (and saving) the OS default."""
    try:
        return parse_hotkey(settings.hotkey)
    except HotkeyError as exc:
        log.warning("Invalid hotkey %r in settings (%s); using default", settings.hotkey, exc)
        settings.hotkey = default_hotkey()
        save_settings(settings)
        return parse_hotkey(settings.hotkey)


def ensure_api_key() -> bool:
    """Make sure a valid key is available; show the setup dialog if not.

    Returns False if the user cancelled without providing a key.
    """
    found = get_api_key()
    reason = ""
    if found:
        key, source = found
        result = validate_key(key)
        if result.ok:
            log.info("API key OK (source: %s)", source.value)
            return True
        if result.status is KeyStatus.NETWORK_ERROR:
            log.warning("Could not validate API key (offline?); continuing with saved key")
            return True
        log.warning("Saved API key rejected (%s, source: %s)", result.status.value, source.value)
        reason = "Your saved API key no longer works." if source is KeySource.KEYCHAIN else \
            "The ANTHROPIC_API_KEY environment key was rejected."
    else:
        log.info("No API key found; showing setup dialog")
    return ApiKeyDialog(reason).exec() == QDialog.DialogCode.Accepted


class BoxBoxApp(QObject):
    """Wires settings, tray, hotkey listener and controller together."""

    def __init__(self, app: QApplication, settings: Settings) -> None:
        super().__init__()
        self._app = app
        self._settings = settings
        hotkey = resolve_hotkey(settings)
        self.controller = Controller(hotkey.display(), self)
        self.tray = Tray(hotkey, self)
        self.tray.change_key_requested.connect(self._change_key)
        self.tray.hotkey_changed.connect(self._apply_hotkey)
        self.tray.quit_requested.connect(self._quit)
        self._listener: HotkeyListener | None = None
        self.tray.show()
        self._start_listener(hotkey)

    def _start_listener(self, hotkey: Hotkey) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener.deleteLater()
        self._listener = HotkeyListener(hotkey, self)
        self._listener.triggered.connect(self.controller.on_hotkey)
        self._listener.failed.connect(self._on_hotkey_failed)
        self._listener.start()

    def _on_hotkey_failed(self, message: str) -> None:
        log.error("Hotkey unavailable: %s", message)
        self.tray.notify("BOX BOX: hotkey not active", message, error=True)
        QTimer.singleShot(0, lambda: self.tray.open_hotkey_setting(message))

    def _apply_hotkey(self, hotkey: Hotkey) -> None:
        self._settings.hotkey = hotkey.to_setting()
        save_settings(self._settings)
        log.info("Hotkey changed to %s", hotkey.display())
        self.tray.set_hotkey(hotkey)
        self.controller.set_hotkey_label(hotkey.display())
        self._start_listener(hotkey)

    def _change_key(self) -> None:
        if ApiKeyDialog().exec() == QDialog.DialogCode.Accepted:
            self.tray.notify("BOX BOX", "API key updated.")

    def _quit(self) -> None:
        log.info("Quitting")
        if self._listener is not None:
            self._listener.stop()
        self.tray.hide()
        self._app.quit()


def main() -> int:
    """Start the app; returns the process exit code."""
    log_path = setup_logging()
    log.info("BOX BOX starting (log: %s)", log_path)
    app = QApplication(sys.argv)
    app.setApplicationName("BOX BOX")
    app.setQuitOnLastWindowClosed(False)
    hide_dock_icon()

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "BOX BOX", "No system tray / menu bar is available.")
        return 1

    settings = load_settings()
    if not settings_path().exists():
        save_settings(settings)

    if not ensure_api_key():
        log.info("No API key provided; exiting")
        return 1

    box_box = BoxBoxApp(app, settings)  # noqa: F841 - keep a reference alive
    log.info("Ready. Press %s.", parse_hotkey(settings.hotkey).display())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
