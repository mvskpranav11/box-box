"""Application state machine. Every transition is logged.

IDLE -> SELECTING -> CHOOSING -> THINKING <-> ACTING -> ANSWERING -> IDLE
Chip actions (no LLM): CHOOSING -> ACTING -> ANSWERING.
Follow-ups: ANSWERING -> CHOOSING. Any state -> IDLE (Esc / finish).
Phase 1 only reacts to the hotkey by logging; later phases drive the full flow.
"""

from __future__ import annotations

import logging
from enum import Enum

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


class Controller(QObject):
    """Owns the current state and reacts to app events."""

    state_changed = Signal(object, object)  # (old State, new State)

    def __init__(self, hotkey_label: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = State.IDLE
        self._hotkey_label = hotkey_label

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

    def on_hotkey(self) -> None:
        """Hotkey handler (main thread). Phase 1: log only."""
        log.info("Hotkey pressed (%s) in state %s", self._hotkey_label, self._state.value)
