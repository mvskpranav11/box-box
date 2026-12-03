"""Chip panel shown next to the selection: [Copy text] [Translate] [Describe] [Ask].

`place_panel` is pure placement math (unit-tested). Ask opens the question box in the bubble.
"""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from capture import Rect

MARGIN = 8

PANEL_STYLE = """
QWidget#chips { background: rgba(30, 30, 30, 235); border-radius: 10px; }
QPushButton { color: white; background: rgba(255, 255, 255, 28); border: none;
              padding: 6px 12px; border-radius: 14px; font-size: 13px; }
QPushButton:hover { background: rgba(231, 76, 60, 200); }
QPushButton:disabled { color: rgba(255, 255, 255, 90); }
"""


class Chip(Enum):
    """Quick actions."""

    COPY = "copy"
    TRANSLATE = "translate"
    DESCRIBE = "describe"
    ASK = "ask"


LABELS = {Chip.COPY: "Copy text", Chip.TRANSLATE: "Translate", Chip.DESCRIBE: "Describe", Chip.ASK: "Ask"}


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


def place_panel(box: Rect | None, size: tuple[int, int], screen: tuple[int, int],
                margin: int = MARGIN) -> tuple[int, int]:
    """Top-left for the chip panel: below the box, else above, else inside its bottom edge.
    Full screen (box None): bottom centre (the bubble takes the bottom-right corner)."""
    w, h = size
    sw, sh = screen
    if box is None:
        return max(0, (sw - w) // 2), max(0, sh - h - margin)
    x = _clamp(box.x, margin, max(margin, sw - w - margin))
    if box.bottom + margin + h <= sh - margin:
        return x, box.bottom + margin
    if box.y - margin - h >= margin:
        return x, box.y - margin - h
    return x, _clamp(box.bottom - h - margin, margin, max(margin, sh - h - margin))


class ChipPanel(QWidget):
    """Row of chip buttons. Emits `chosen(Chip)`."""

    chosen = Signal(object)

    def __init__(self, parent: QWidget, ask_enabled: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("chips")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(PANEL_STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.buttons: dict[Chip, QPushButton] = {}
        for chip in Chip:
            button = QPushButton(LABELS[chip])
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _=False, c=chip: self.chosen.emit(c))
            layout.addWidget(button)
            self.buttons[chip] = button
        self._ask_enabled = ask_enabled
        self.buttons[Chip.ASK].setEnabled(ask_enabled)
        if not ask_enabled:
            self.buttons[Chip.ASK].setToolTip("Ask arrives in a later phase")
        self.adjustSize()

    def set_busy(self, busy: bool) -> None:
        """Disable chips while an action runs."""
        for chip, button in self.buttons.items():
            button.setEnabled(not busy and (chip is not Chip.ASK or self._ask_enabled))


# ---------- chip actions (run in a worker; no LLM) ----------

from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import tools  # noqa: E402
from tools.base import Session, run_tool  # noqa: E402
from tools.read_text import NO_TEXT  # noqa: E402

DESCRIBE_OFFER = ("describe", "Describe")


@dataclass(frozen=True)
class ChipOutcome:
    """What the bubble should show when a chip action finishes."""

    text: str  # answer area
    payload: str = ""  # what the Copy button copies
    step: str = ""  # final step line
    offer: tuple[str, str] | None = None  # (key, button label)
    streamed: bool = False  # text already streamed token by token
    data: dict[str, Any] = field(default_factory=dict)


def _read(session: Session, io: Any) -> tuple[str, ChipOutcome | None]:
    """Read text; on no text return the 'No text found' outcome with a Describe offer."""
    io.step("Reading text…")
    result = run_tool(tools.READ_TEXT, {}, session)
    if not result.ok:
        return "", ChipOutcome(result.text)
    if result.data.get("empty"):
        return "", ChipOutcome(NO_TEXT, offer=DESCRIBE_OFFER)
    return result.text, None


def copy_text_action(session: Session, io: Any) -> ChipOutcome:
    """Copy text: read_text -> copy_to_clipboard."""
    text, stop = _read(session, io)
    if stop:
        return stop
    io.step("Copying…")
    result = run_tool(tools.COPY_TO_CLIPBOARD, {"text": text}, session)
    return ChipOutcome(result.text, payload=text if result.ok else "", step="Copied" if result.ok else "")


def translate_action(session: Session, io: Any) -> ChipOutcome:
    """Translate: read_text -> translate (to the target language in settings)."""
    text, stop = _read(session, io)
    if stop:
        return stop
    io.step("Translating…")
    result = run_tool(tools.TRANSLATE, {"text": text}, session)
    if not result.ok:
        offer = ("download", "Download language pack") if result.data.get("missing") else None
        return ChipOutcome(result.text, offer=offer, data=result.data)
    if result.data.get("same_language"):
        return ChipOutcome(result.text, payload=result.text,
                           step=f"Already in {result.data['target_name']}", data=result.data)
    session.last_translation = result.text
    step = f"Translated from {result.data['source_name']}"
    return ChipOutcome(result.text, payload=result.text, step=step, data=result.data)


def describe_action(session: Session, io: Any) -> ChipOutcome:
    """Describe: describe_image (streams tokens)."""
    io.step("Looking at the image…")
    result = run_tool(tools.DESCRIBE_IMAGE, {}, session, io.token)
    if not result.ok:
        return ChipOutcome(result.text)
    return ChipOutcome(result.text, payload=result.text, streamed=True)


ACTIONS = {Chip.COPY: copy_text_action, Chip.TRANSLATE: translate_action, Chip.DESCRIBE: describe_action}
