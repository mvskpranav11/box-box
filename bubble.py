"""Answer bubble: a live step line ("Reading text…"), the streamed answer, a Copy button and
an optional offer button (e.g. "Describe" when no text was found, "Download" for a missing
language pack, with a progress bar). `place_bubble` is pure placement math (unit-tested).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from capture import Rect

BUBBLE_WIDTH = 380
MAX_ANSWER_HEIGHT = 320
MARGIN = 12

BUBBLE_STYLE = """
QFrame#bubble { background: rgba(28, 28, 30, 245); border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 30); }
QLabel#step { color: rgba(255, 255, 255, 150); font-style: italic; font-size: 12px; }
QTextEdit { color: white; background: transparent; border: none; font-size: 14px; }
QPushButton { color: white; background: rgba(255, 255, 255, 30); border: none;
              padding: 5px 12px; border-radius: 6px; font-size: 12px; }
QPushButton:hover { background: rgba(231, 76, 60, 200); }
QProgressBar { background: rgba(255, 255, 255, 30); border: none; border-radius: 4px;
               height: 8px; color: transparent; }
QProgressBar::chunk { background: rgb(231, 76, 60); border-radius: 4px; }
"""


def _overlaps(a: Rect, b: Rect) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


def place_bubble(box: Rect | None, size: tuple[int, int], screen: tuple[int, int],
                 avoid: Rect | None = None, margin: int = MARGIN) -> tuple[int, int]:
    """Top-left for the bubble.

    Box: to the right of the box, else to the left (flip), else below / above it (and below /
    above `avoid`, the chip panel), else the bottom-right corner. Full screen: bottom-right.
    The result never leaves the screen and moves above `avoid` if it would cover it.
    """
    w, h = size
    sw, sh = screen
    max_x, max_y = max(margin, sw - w - margin), max(margin, sh - h - margin)
    corner = (max_x, max_y)
    if box is None:
        x, y = corner
    else:
        y_side = _clamp(box.y, margin, max_y)
        below = max(box.bottom, avoid.bottom if avoid else 0) + margin
        above = min(box.y, avoid.y if avoid else box.y) - margin - h
        if box.right + margin + w <= sw - margin:
            x, y = box.right + margin, y_side
        elif box.x - margin - w >= margin:
            x, y = box.x - margin - w, y_side
        elif below + h <= sh - margin:
            x, y = _clamp(box.x, margin, max_x), below
        elif above >= margin:
            x, y = _clamp(box.x, margin, max_x), above
        else:
            x, y = corner
    if avoid is not None and _overlaps(Rect(x, y, w, h), avoid) and avoid.y - margin - h >= margin:
        y = avoid.y - margin - h
    return x, y


class Bubble(QFrame):
    """The answer bubble. The controller drives it; it reports user clicks via signals."""

    offer_clicked = Signal(str)  # offer key, e.g. "describe" or "download"
    copied = Signal(str)
    resized = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("bubble")
        self.setStyleSheet(BUBBLE_STYLE)
        self.setFixedWidth(BUBBLE_WIDTH)
        self._payload = ""
        self._offer_key = ""

        self.step = QLabel("")
        self.step.setObjectName("step")
        self.answer = QTextEdit()
        self.answer.setReadOnly(True)
        self.answer.setFrameShape(QFrame.Shape.NoFrame)
        self.answer.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.answer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.answer.hide()
        self.offer = QPushButton("")
        self.offer.hide()
        self.offer.clicked.connect(lambda: self.offer_clicked.emit(self._offer_key))
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        self.copy_button = QPushButton("Copy")
        self.copy_button.hide()
        self.copy_button.clicked.connect(self._copy)
        for button in (self.offer, self.copy_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.offer)
        row.addWidget(self.progress, 1)
        row.addStretch()
        row.addWidget(self.copy_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)
        layout.addWidget(self.step)
        layout.addWidget(self.answer)
        layout.addLayout(row)
        self._fit()

    # ----- content -----

    @property
    def text(self) -> str:
        return self.answer.toPlainText()

    @property
    def payload(self) -> str:
        return self._payload

    def set_step(self, text: str) -> None:
        self.step.setText(text)
        self.step.setVisible(bool(text))
        self._fit()

    def clear_answer(self) -> None:
        self.answer.clear()
        self.answer.hide()
        self._payload = ""
        self.copy_button.hide()
        self.hide_offer()
        self._fit()

    def append_text(self, token: str) -> None:
        """Stream a token into the answer."""
        self.answer.show()
        cursor = self.answer.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(token)
        self._fit()

    def set_text(self, text: str) -> None:
        self.answer.setPlainText(text)
        self.answer.setVisible(bool(text))
        self._fit()

    def set_payload(self, text: str) -> None:
        """What the Copy button copies (the clean text, never explanations)."""
        self._payload = text
        self.copy_button.setVisible(bool(text))
        self._fit()

    def show_offer(self, key: str, label: str) -> None:
        self._offer_key = key
        self.offer.setText(label)
        self.offer.show()
        self._fit()

    def hide_offer(self) -> None:
        self.offer.hide()
        self.progress.hide()
        self._fit()

    def set_progress(self, percent: int | None) -> None:
        """Show a progress bar (None hides it; -1 = indeterminate)."""
        if percent is None:
            self.progress.hide()
        else:
            self.offer.hide()
            self.progress.setRange(0, 0 if percent < 0 else 100)
            if percent >= 0:
                self.progress.setValue(percent)
            self.progress.show()
        self._fit()

    # ----- internals -----

    def _copy(self) -> None:
        if self._payload:
            QGuiApplication.clipboard().setText(self._payload)
            self.set_step("Copied")
            self.copied.emit(self._payload)

    def _fit(self) -> None:
        """Grow with the answer up to MAX_ANSWER_HEIGHT (then scroll)."""
        if self.answer.isVisible() or self.answer.toPlainText():
            self.answer.document().setTextWidth(self.answer.viewport().width() or BUBBLE_WIDTH - 28)
            doc_h = int(self.answer.document().size().height()) + 6
            self.answer.setFixedHeight(min(max(doc_h, 24), MAX_ANSWER_HEIGHT))
        self.adjustSize()
        self.resized.emit()
