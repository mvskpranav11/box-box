"""Application state machine. Every transition is logged.

IDLE -> SELECTING -> CHOOSING -> THINKING <-> ACTING -> ANSWERING -> IDLE
Chip actions (no LLM): CHOOSING -> ACTING -> ANSWERING.
Follow-ups: ANSWERING -> CHOOSING. Any state -> IDLE (Esc / finish).
Phase 2: hotkey -> capture -> overlay (SELECTING) -> selection saved to ./debug (CHOOSING)
-> back to IDLE. The chip panel (Phase 3) will keep the session in CHOOSING instead.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class State(Enum):
    """Controller states."""

    IDLE = "IDLE"
    SELECTING = "SELECTING"
    CHOOSING = "CHOOSING"
    THINKING = "THINKING"
    ACTING = "ACTING"
    ANSWERING = "ANSWERING"


ALLOWED: dict[State, frozenset[State]] = {
    State.IDLE: frozenset({State.SELECTING}),
    State.SELECTING: frozenset({State.CHOOSING}),
    State.CHOOSING: frozenset({State.THINKING, State.ACTING}),
    State.THINKING: frozenset({State.ACTING, State.ANSWERING}),
    State.ACTING: frozenset({State.THINKING, State.ANSWERING}),
    State.ANSWERING: frozenset({State.CHOOSING}),
}


def can_transition(src: State, dst: State) -> bool:
    """True if src -> dst is allowed. Any state may go to IDLE (cancel/finish)."""
    return dst is State.IDLE or dst in ALLOWED[src]


class InvalidTransition(RuntimeError):
    """Raised when a disallowed transition is requested."""


class OverlayLike(Protocol):
    """What the controller needs from the overlay (real: overlay.Overlay)."""

    selected: Any  # Signal(Selection)
    cancelled: Any  # Signal()

    def present(self) -> None: ...
    def close(self) -> bool: ...


@dataclass
class Services:
    """Side effects the controller drives; injected so the flow is unit-testable."""

    has_permission: Callable[[], bool]
    take_capture: Callable[[], Any]  # -> capture.Capture
    make_overlay: Callable[[Any, Any], OverlayLike]  # (Capture, Mode) -> overlay
    on_selection: Callable[[Any, Any], None]  # (Capture, Selection) -> None


class Controller(QObject):
    """Owns the current state and reacts to app events."""

    state_changed = Signal(object, object)  # (old State, new State)
    problem = Signal(str, str)  # (title, message) for a tray notification
    permission_missing = Signal()

    def __init__(
        self,
        hotkey_label: str,
        parent: QObject | None = None,
        services: Services | None = None,
        mode: Any = None,
    ) -> None:
        super().__init__(parent)
        self._state = State.IDLE
        self._hotkey_label = hotkey_label
        self._services = services
        self._mode = mode  # last-used overlay.Mode
        self._overlay: OverlayLike | None = None
        self._capture: Any = None

    @property
    def state(self) -> State:
        return self._state

    def transition(self, dst: State) -> None:
        """Move to `dst`, logging it; raise InvalidTransition if not allowed."""
        src = self._state
        if not can_transition(src, dst):
            raise InvalidTransition(f"{src.value} -> {dst.value}")
        self._state = dst
        log.info("State %s -> %s", src.value, dst.value)
        self.state_changed.emit(src, dst)

    def set_hotkey_label(self, label: str) -> None:
        self._hotkey_label = label

    @property
    def mode(self) -> Any:
        """Last-used selection mode (preselected next time)."""
        return self._mode

    def on_hotkey(self) -> None:
        """Hotkey handler (main thread): capture and show the overlay when idle."""
        log.info("Hotkey pressed (%s) in state %s", self._hotkey_label, self._state.value)
        if self._state is not State.IDLE:
            log.info("Busy; hotkey ignored")
            return
        if self._services is None:
            return
        self._start_selection(self._services)

    def _start_selection(self, services: Services) -> None:
        if not services.has_permission():
            log.warning("Screen Recording permission missing")
            self.permission_missing.emit()
            return
        try:
            self._capture = services.take_capture()
        except Exception as exc:  # noqa: BLE001 - report, stay idle
            log.exception("Screen capture failed")
            self.problem.emit("BOX BOX: screenshot failed", str(exc))
            return
        self.transition(State.SELECTING)
        overlay = services.make_overlay(self._capture, self._mode)
        overlay.selected.connect(self._on_selected)
        overlay.cancelled.connect(self.cancel)
        self._overlay = overlay
        overlay.present()

    def _on_selected(self, selection: Any) -> None:
        if self._state is not State.SELECTING or self._services is None:
            return
        self._mode = selection.mode
        self._close_overlay()
        self.transition(State.CHOOSING)
        try:
            self._services.on_selection(self._capture, selection)
        except Exception as exc:  # noqa: BLE001
            log.exception("Handling the selection failed")
            self.problem.emit("BOX BOX: could not save capture", str(exc))
        # Phase 2: no chip panel yet, so the session ends here.
        self.cancel()

    def cancel(self) -> None:
        """Esc / finish: close the overlay, drop the session, go back to IDLE."""
        self._close_overlay()
        self._capture = None
        if self._state is not State.IDLE:
            self.transition(State.IDLE)

    def _close_overlay(self) -> None:
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.close()
