"""Answer bubble: a live step line ("Reading text…"), the streamed answer, a Copy button, an
optional offer button (e.g. "Describe" when no text was found, "Download" for a missing language
pack, with a progress bar), a question box (Ask / follow-ups; Enter sends), a push-to-talk mic
button and the spoken-reply toggle. `place_bubble` is pure placement math (unit-tested).
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
LIVE_AFTER_S = 2  # step lines ending in "…" show elapsed seconds after this long

BUBBLE_STYLE = """
QFrame#bubble { background: rgba(28, 28, 30, 245); border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 30); }
QLabel#step { color: rgba(255, 255, 255, 150); font-style: italic; font-size: 12px; }
QTextEdit { color: white; background: transparent; border: none; font-size: 14px; }
QPushButton { color: white; background: rgba(255, 255, 255, 30); border: none;
              padding: 5px 12px; border-radius: 6px; font-size: 12px; }
QPushButton:hover { background: rgba(231, 76, 60, 200); }
QLineEdit { color: white; background: rgba(255, 255, 255, 22); border: 1px solid rgba(255, 255, 255, 40);
            border-radius: 6px; padding: 5px 8px; font-size: 13px; }
QLineEdit:disabled { color: rgba(255, 255, 255, 90); }
QPushButton#mic:disabled { color: rgba(255, 255, 255, 70); }
QPushButton#mic[recording="true"] { background: rgb(231, 76, 60); }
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
    question_submitted = Signal(str)
    talk_pressed = Signal()  # hold Space in an empty question box, or press the mic button
    talk_released = Signal()
    voice_toggled = Signal(bool)  # spoken reply on/off
    resized = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("bubble")
        self.setStyleSheet(BUBBLE_STYLE)
        self.setFixedWidth(BUBBLE_WIDTH)
        self._payload = ""
        self._offer_key = ""
        self._step_text = ""
        self._step_started = 0.0
        self._ticker = QTimer(self)
        self._ticker.setInterval(1000)
        self._ticker.timeout.connect(self._tick)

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
        self.voice = QPushButton("🔇")
        self.voice.setCheckable(True)
        self.voice.setToolTip("Spoken reply: off")
        self.voice.toggled.connect(self._on_voice_toggled)
        self.copy_button = QPushButton("Copy")
        self.copy_button.hide()
        self.copy_button.clicked.connect(self._copy)
        for button in (self.offer, self.copy_button, self.voice):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask about this area…")
        self.input.returnPressed.connect(self._submit)
        self.input.installEventFilter(self)
        self.mic = QPushButton("🎤")
        self.mic.setObjectName("mic")
        self.mic.setToolTip("Hold to talk (or hold Space in the empty box)")
        self.mic.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mic.pressed.connect(self.talk_pressed.emit)
        self.mic.released.connect(self.talk_released.emit)
        self._space_talking = False
        self._ask_row = QWidget()
        ask = QHBoxLayout(self._ask_row)
        ask.setContentsMargins(0, 2, 0, 0)
        ask.setSpacing(6)
        ask.addWidget(self.input, 1)
        ask.addWidget(self.mic)
        self._ask_row.hide()

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.offer)
        row.addWidget(self.progress, 1)
        row.addStretch()
        row.addWidget(self.voice)
        row.addWidget(self.copy_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)
        layout.addWidget(self.step)
        layout.addWidget(self.answer)
        layout.addLayout(row)
        layout.addWidget(self._ask_row)
        self._fit()

    # ----- content -----

    @property
    def text(self) -> str:
        return self.answer.toPlainText()

    @property
    def payload(self) -> str:
        return self._payload

    def set_step(self, text: str) -> None:
        """Show a step line. Ongoing steps ("Thinking…") count seconds so they never look stuck."""
        self._step_text = text
        self._step_started = time.monotonic()
        self.step.setText(text)
        self.step.setVisible(bool(text))
        if text.endswith("…"):
            self._ticker.start()
        else:
            self._ticker.stop()
        self._fit()

    @property
    def step_is_ongoing(self) -> bool:
        return self._step_text.endswith("…")

    def _tick(self) -> None:
        elapsed = int(time.monotonic() - self._step_started)
        if elapsed >= LIVE_AFTER_S:
            self.step.setText(f"{self._step_text} {elapsed} s")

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

    def show_input(self, placeholder: str = "Ask about this area…", focus: bool = True) -> None:
        """Show the question box (Ask chip / follow-ups)."""
        self.input.setPlaceholderText(placeholder)
        self._ask_row.show()
        self._fit()
        if focus:
            self.input.setFocus()

    def set_voice_reply(self, on: bool, available: bool = True) -> None:
        """Show the spoken-reply state without emitting voice_toggled."""
        self.voice.blockSignals(True)
        self.voice.setChecked(on)
        self.voice.blockSignals(False)
        self._show_voice_state(on)
        self.voice.setVisible(available)

    def _on_voice_toggled(self, on: bool) -> None:
        self._show_voice_state(on)
        self.voice_toggled.emit(on)

    def _show_voice_state(self, on: bool) -> None:
        self.voice.setText("🔈" if on else "🔇")
        self.voice.setToolTip(f"Spoken reply: {'on' if on else 'off'}")

    def set_mic_available(self, available: bool, reason: str = "") -> None:
        """Grey out the mic (e.g. no microphone) with a tooltip explaining why."""
        self.mic.setEnabled(available)
        self.mic.setToolTip("Hold to talk (or hold Space in the empty box)" if available else reason)

    def set_recording(self, recording: bool) -> None:
        """Highlight the mic while recording."""
        self.mic.setProperty("recording", "true" if recording else "false")
        self.mic.style().unpolish(self.mic)
        self.mic.style().polish(self.mic)

    def set_question(self, text: str) -> None:
        """Put a transcript in the question box for editing (Enter sends)."""
        self._ask_row.show()
        self.input.setText(text)
        self.input.setFocus()
        self.input.end(False)
        self._fit()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        """Space held in an EMPTY question box = push-to-talk; otherwise Space types a space."""
        if obj is self.input and event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if event.key() == Qt.Key.Key_Space and self.mic.isEnabled():
                if event.type() == QEvent.Type.KeyPress:
                    if event.isAutoRepeat():
                        return self._space_talking  # swallow repeats while talking
                    if not self.input.text():
                        self._space_talking = True
                        self.talk_pressed.emit()
                        return True
                elif not event.isAutoRepeat() and self._space_talking:
                    self._space_talking = False
                    self.talk_released.emit()
                    return True
        return super().eventFilter(obj, event)

    def set_input_enabled(self, enabled: bool) -> None:
        self.input.setEnabled(enabled)
        if enabled and self._ask_row.isVisible():
            self.input.setFocus()

    # ----- internals -----

    def _submit(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.question_submitted.emit(text)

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
