"""BOX BOX entry point: `python main.py`."""

from __future__ import annotations

import logging
import os
import signal
import sys
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

import capture
from capture import Capture, Rect
from config import Settings, default_hotkey, load_settings, save_settings, settings_path
from controller import Controller, Services
from llm import OllamaProvider
from tools.base import Engines, Session
from tools.describe_image import OllamaVision
from tools.read_text import OcrEngine
from tools.translate import ArgosTranslator, resolve_language
from voice_input import Recorder, Transcriber, has_microphone, whisper_model_dir, whisper_model_present
from workers import TaskWorker
from hotkey import Hotkey, HotkeyError, HotkeyListener, parse_hotkey
from logging_setup import log_memory, setup_logging
from overlay import Mode, Overlay, Selection
from settings_window import SettingsWindow
from setup_check import (
    OLLAMA_TIMEOUT_S,
    gather_facts,
    installed_model_names,
    pull_model,
    setup_items,
    SetupCheckWorker,
    SetupReport,
    download_language_pack,
    download_ocr_script,
    download_speech_model,
    format_report,
    required_models,
)
from setup_window import SetupWindow
from tray import Tray
from tts import Speaker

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


SCREEN_RECORDING_HELP = (
    "BOX BOX needs Screen Recording permission. In System Settings > Privacy & Security > "
    "Screen & System Audio Recording, turn on the app you launched BOX BOX from "
    "(e.g. Terminal), then restart BOX BOX."
)


def capture_screen_under_cursor() -> Capture:
    """Screenshot the monitor the mouse is on."""
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    g = screen.geometry()
    return capture.capture_screen(Rect(g.x(), g.y(), g.width(), g.height()), screen.devicePixelRatio())


def debug_enabled() -> bool:
    """Save captures to ./debug only when BOX_BOX_DEBUG=1."""
    return os.environ.get("BOX_BOX_DEBUG", "") not in ("", "0")


class ClipboardBridge(QObject):
    """Workers call `copy(text)`; the signal delivers it to the main thread's clipboard."""

    requested = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.requested.connect(self._set)

    def copy(self, text: str) -> None:
        self.requested.emit(text)

    def _set(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        log.info("Clipboard set (%d chars)", len(text))


def make_overlay(cap: Capture, mode: Mode | None) -> Overlay:
    """Build the frozen-screen overlay with the last-used mode preselected."""
    return Overlay(cap, mode or Mode.BOX)


class BoxBoxApp(QObject):
    """Wires settings, tray, hotkey listener and controller together."""

    def __init__(self, app: QApplication, settings: Settings, first_run: bool = False) -> None:
        super().__init__()
        self._first_run = first_run
        self._setup_window: SetupWindow | None = None
        self._app = app
        self._settings = settings
        hotkey = resolve_hotkey(settings)
        self._clipboard = ClipboardBridge(self)
        self._transcriber = Transcriber()
        self._speaker = Speaker(parent=self)
        self._speaker.match_language = settings.voice_by_language
        self._translator = ArgosTranslator()
        self.engines = Engines(OcrEngine(settings.ocr_script), self._translator, OllamaVision(settings.vision_model),
                               OllamaProvider(settings.agent_model))
        services = Services(
            has_permission=capture.has_screen_capture_permission,
            take_capture=capture_screen_under_cursor,
            make_overlay=make_overlay,
            on_selection=self._on_selection,
            make_session=self._make_session,
            download_pack=lambda src, dst, io: download_language_pack(src, dst, io.progress, io.should_stop),
            after_download=self._translator.reload,
            recorder=Recorder(),
            transcriber=self._transcriber,
            mic_available=has_microphone,
            speech_model_present=whisper_model_present,
            download_speech_model=self._download_speech_model,
            speaker=self._speaker,
        )
        self.controller = Controller(hotkey.display(), self, services, Mode(settings.default_mode),
                                     voice_reply=settings.voice_reply)
        self.controller.voice_reply_changed.connect(self._save_voice_reply)
        self.controller.problem.connect(self._on_problem)
        self.controller.permission_missing.connect(self._on_permission_missing)
        self.tray = Tray(hotkey, self)
        self.tray.setup_check_requested.connect(self.open_setup_window)
        self.tray.settings_requested.connect(self.open_settings)
        self.tray.hotkey_changed.connect(self._apply_hotkey)
        self.tray.quit_requested.connect(self.quit)
        self.tray.set_voice_reply(settings.voice_reply)
        self.tray.voice_reply_toggled.connect(self._tray_voice_reply)
        self._listener: HotkeyListener | None = None
        self._checker: SetupCheckWorker | None = None
        self.tray.show()
        self._start_listener(hotkey)
        self._preload_ocr()
        self._preload_whisper()
        self.run_setup_check(manual=False)

    def _preload_ocr(self) -> None:
        """Load RapidOCR once at startup, off the UI thread."""
        self._ocr_loader = TaskWorker("ocr-load", lambda io: self.engines.ocr.load(), lambda: False, self)
        self._ocr_loader.succeeded.connect(lambda _r: log_memory(log, "after OCR load"))
        self._ocr_loader.failed.connect(
            lambda msg: self.tray.notify("BOX BOX: OCR unavailable", msg, error=True))
        self._ocr_loader.start()

    # ----- windows -----

    def _on_problem(self, title: str, message: str) -> None:
        self.tray.notify(title, message, error=True)
        if "setup needed" in title:
            self.open_setup_window()

    def open_setup_window(self) -> None:
        """The first-run / Setup… checklist (non-modal)."""
        if self._setup_window is None:
            import ollama

            self._setup_window = SetupWindow(
                gather=lambda: setup_items(gather_facts(self._settings)),
                actions={
                    "pull": lambda model, io: pull_model(ollama.Client(), model, io.progress, io.should_stop),
                    "speech": lambda _arg, io: self._download_speech_model(io),
                    "pack": self._setup_download_pack,
                    "ocrscript": self._setup_download_ocr_script,
                })
            self._setup_window.finished_downloads.connect(lambda: self.run_setup_check(manual=False))
        self._setup_window.show()
        self._setup_window.raise_()
        self._setup_window.activateWindow()
        self._setup_window.refresh()

    def _setup_download_ocr_script(self, script: str, io: Any) -> str:
        status = download_ocr_script(script, io.progress, io.should_stop)
        self.engines.ocr.set_script(self._settings.ocr_script)  # reload with the new model
        return status

    def _setup_download_pack(self, pair: str, io: Any) -> str:
        source, target = pair.split("-", 1)
        status = download_language_pack(source, target, io.progress, io.should_stop)
        self._translator.reload()
        return status

    def open_settings(self) -> None:
        """Settings… : edit and apply live."""
        import ollama

        def installed() -> list[str]:
            return installed_model_names(ollama.Client(timeout=2).list())

        window = SettingsWindow(self._settings, installed)
        if window.exec() and window.result_settings is not None:
            self.apply_settings(window.result_settings)

    def apply_settings(self, new: Settings) -> None:
        """Apply changed settings now (hotkey, models, voice) and save them."""
        old = Settings(**{f: getattr(self._settings, f) for f in self._settings.__dataclass_fields__})
        for name in self._settings.__dataclass_fields__:
            setattr(self._settings, name, getattr(new, name))  # sessions share this object
        if new.hotkey != old.hotkey:
            self._apply_hotkey(parse_hotkey(new.hotkey))
        self.engines.llm.model = new.agent_model
        self.engines.vision.model = new.vision_model
        self.engines.ocr.set_script(new.ocr_script)
        self._speaker.match_language = new.voice_by_language
        self.controller.set_voice_reply(new.voice_reply)
        self.tray.set_voice_reply(new.voice_reply)
        self.controller.mode = Mode(new.default_mode)
        save_settings(self._settings)
        log.info("Settings saved")
        if (new.agent_model, new.vision_model, new.target_language, new.ocr_script) != \
                (old.agent_model, old.vision_model, old.target_language, old.ocr_script):
            self.run_setup_check(manual=False)

    def _tray_voice_reply(self, on: bool) -> None:
        self.controller.set_voice_reply(on)
        self._save_voice_reply(on)

    def _save_voice_reply(self, on: bool) -> None:
        self.tray.set_voice_reply(on)
        if self._settings.voice_reply != on:
            self._settings.voice_reply = on
            save_settings(self._settings)

    def _preload_whisper(self) -> None:
        """Load the speech model once at startup (if downloaded), off the UI thread."""
        if not whisper_model_present():
            log.info("Speech model not downloaded yet; voice input will offer it")
            return
        self._whisper_loader = TaskWorker("whisper-load", lambda io: self._transcriber.load(), lambda: False, self)
        self._whisper_loader.succeeded.connect(lambda _r: log_memory(log, "after Whisper load"))
        self._whisper_loader.failed.connect(lambda msg: log.error("Whisper failed to load: %s", msg))
        self._whisper_loader.start()

    def _download_speech_model(self, io: Any) -> str:
        status = download_speech_model(whisper_model_dir(), io.progress, io.should_stop)
        self._transcriber.load()
        return status

    def _make_session(self, cap: Capture, rect: Rect | None) -> Session:
        return Session(cap, rect, self._settings, self.engines, self._clipboard.copy)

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

    def _on_selection(self, cap: Capture, selection: Selection) -> None:
        """Remember the mode; with BOX_BOX_DEBUG=1 also save the capture + crop to ./debug."""
        if debug_enabled():
            full, part = capture.save_debug(cap, selection.rect)
            log.info("Saved %s and %s", full.name, part.name)
        log_memory(log, "after capture")
        if self._settings.default_mode != selection.mode.value:
            self._settings.default_mode = selection.mode.value
            save_settings(self._settings)

    def _on_permission_missing(self) -> None:
        capture.request_screen_capture_permission()
        self.tray.notify("BOX BOX: Screen Recording needed", SCREEN_RECORDING_HELP, error=True)
        QDesktopServices.openUrl(QUrl(capture.SCREEN_RECORDING_SETTINGS_URL))

    def run_setup_check(self, manual: bool) -> None:
        """Check Ollama + models in a worker; report via the tray."""
        if self._checker is not None and self._checker.isRunning():
            return
        self.tray.set_setup_status("Ollama: checking…")
        self._checker = SetupCheckWorker(required_models(self._settings), parent=self,
                                         target_language=resolve_language(self._settings.target_language),
                                         speech_model_present=whisper_model_present,
                                         ocr_script=self._settings.ocr_script)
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
            if self._first_run:
                self._first_run = False
                self.open_setup_window()  # first launch: show the checklist (permissions etc.)
            return
        for problem in report.problems:
            log.warning("Setup problem: %s. Fix: %s", problem.title, problem.fix)
        self.tray.set_setup_status(f"Ollama: {report.problems[0].title.lower()}")
        self.tray.notify("BOX BOX: setup needed", message, error=True)
        self._first_run = False
        self.open_setup_window()

    def quit(self) -> None:
        """Stop the listener and workers, hide the tray and exit the event loop."""
        log.info("Quitting")
        if self._listener is not None:
            self._listener.stop()
        if self._checker is not None:
            self._checker.requestInterruption()
            self._checker.wait(int(OLLAMA_WAIT_MS))
        self.controller.cancel()
        self._speaker.stop()
        if self._setup_window is not None:
            self._setup_window.close()
        self.controller.wait_for_workers(2000)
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
    # Ctrl+C must work from the first second: a cold first start can take ~15-20 s, and a
    # handler installed only after startup lost an early Ctrl+C (found in the fresh-clone test).
    running: list[BoxBoxApp] = []
    early_quit: list[bool] = []
    sigint_timer = install_sigint_handler(  # noqa: F841 - keep alive
        lambda: running[0].quit() if running else early_quit.append(True))
    hide_dock_icon()
    if capture.enable_native_resolution():
        log.info("macOS: capturing at native Retina resolution")

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "BOX BOX", "No system tray / menu bar is available.")
        return 1

    settings = load_settings()
    first_run = not settings_path().exists()
    if first_run:
        save_settings(settings)

    box_box = BoxBoxApp(app, settings, first_run)
    running.append(box_box)
    if early_quit:  # Ctrl+C arrived while starting up
        box_box.quit()
        return 0
    log.info("Ready. Press %s.", parse_hotkey(settings.hotkey).display())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
