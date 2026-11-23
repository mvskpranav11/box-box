"""BOX BOX entry point: `python main.py`."""

from __future__ import annotations

import logging
import signal
import sys
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from config import Settings, default_hotkey, load_settings, save_settings, settings_path
from controller import Controller
from hotkey import Hotkey, HotkeyError, HotkeyListener, parse_hotkey
from logging_setup import log_memory, setup_logging
from setup_check import OLLAMA_TIMEOUT_S, SetupCheckWorker, SetupReport, format_report, required_models
from tray import Tray

log = logging.getLogger("box_box")
OLLAMA_WAIT_MS = (OLLAMA_TIMEOUT_S + 1) * 1000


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


def install_sigint_handler(on_interrupt: Callable[[], None]) -> QTimer:
    """Make Ctrl+C in the terminal quit cleanly.

    Python only runs signal handlers while it executes Python code, and Qt's event loop
    is C++, so a short no-op timer hands control back to Python regularly.
    Keep a reference to the returned timer.
    """
    signal.signal(signal.SIGINT, lambda *_: on_interrupt())
    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(200)
    return timer


class BoxBoxApp(QObject):
    """Wires settings, tray, hotkey listener and controller together."""

    def __init__(self, app: QApplication, settings: Settings) -> None:
        super().__init__()
        self._app = app
        self._settings = settings
        hotkey = resolve_hotkey(settings)
        self.controller = Controller(hotkey.display(), self)
        self.tray = Tray(hotkey, self)
        self.tray.setup_check_requested.connect(lambda: self.run_setup_check(manual=True))
        self.tray.hotkey_changed.connect(self._apply_hotkey)
        self.tray.quit_requested.connect(self.quit)
        self._listener: HotkeyListener | None = None
        self._checker: SetupCheckWorker | None = None
        self.tray.show()
        self._start_listener(hotkey)
        self.run_setup_check(manual=False)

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

    def run_setup_check(self, manual: bool) -> None:
        """Check Ollama + models in a worker; report via the tray."""
        if self._checker is not None and self._checker.isRunning():
            return
        self.tray.set_setup_status("Ollama: checking…")
        self._checker = SetupCheckWorker(required_models(self._settings), parent=self)
        self._checker.finished_check.connect(lambda r: self._on_setup_checked(r, manual))
        self._checker.start()

    def _on_setup_checked(self, report: SetupReport, manual: bool) -> None:
        message = format_report(report)
        log_memory(log, "after setup check")
        if report.ok:
            log.info("Setup check OK: %s", message)
            self.tray.set_setup_status("Ollama: ready")
            if manual:
                self.tray.notify("BOX BOX: setup OK", message)
            return
        for problem in report.problems:
            log.warning("Setup problem: %s. Fix: %s", problem.title, problem.fix)
        self.tray.set_setup_status(f"Ollama: {report.problems[0].title.lower()}")
        self.tray.notify("BOX BOX: setup needed", message, error=True)

    def quit(self) -> None:
        """Stop the listener and workers, hide the tray and exit the event loop."""
        log.info("Quitting")
        if self._listener is not None:
            self._listener.stop()
        if self._checker is not None:
            self._checker.requestInterruption()
            self._checker.wait(int(OLLAMA_WAIT_MS))
        self.tray.hide()
        self._app.quit()


def main() -> int:
    """Start the app; returns the process exit code."""
    log_path = setup_logging()
    log.info("BOX BOX starting (log: %s)", log_path)
    log_memory(log, "startup")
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

    box_box = BoxBoxApp(app, settings)
    sigint_timer = install_sigint_handler(box_box.quit)  # noqa: F841 - keep alive
    log.info("Ready. Press %s.", parse_hotkey(settings.hotkey).display())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
