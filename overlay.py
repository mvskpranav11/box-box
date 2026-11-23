"""Frozen-screen overlay: dimmed screenshot, toolbar [Box (B)] [Full screen (F)] [Cancel (Esc)],
and click-drag box selection (undimmed, red border). Emits `selected` or `cancelled` once.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from capture import Capture, Rect, is_big_enough, normalize_rect, pil_to_bytes_rgb

log = logging.getLogger(__name__)

DIM_ALPHA = round(255 * 0.30)
BORDER_COLOR = QColor(231, 76, 60)
BORDER_WIDTH = 2

TOOLBAR_STYLE = """
QWidget#toolbar { background: rgba(30, 30, 30, 230); border-radius: 10px; }
QPushButton { color: white; background: transparent; border: none; padding: 6px 14px;
              border-radius: 6px; font-size: 13px; }
QPushButton:hover { background: rgba(255, 255, 255, 40); }
QPushButton:checked { background: rgba(231, 76, 60, 220); }
"""


class Mode(Enum):
    """Selection mode."""

    BOX = "box"
    FULL = "full"


@dataclass(frozen=True)
class Selection:
    """What the user picked. `rect` is logical and relative to the screen; None = full screen."""

    mode: Mode
    rect: Rect | None


def capture_to_pixmap(capture: Capture) -> QPixmap:
    """Convert the capture to a QPixmap that paints at logical size (crisp on high-DPI)."""
    data, w, h = pil_to_bytes_rgb(capture.image)
    image = QImage(data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(capture.scale)
    return pixmap


def raise_above_everything(widget: QWidget) -> None:
    """macOS: put the window above the menu bar and over full-screen apps, and take focus."""
    if sys.platform != "darwin":
        return
    try:
        import objc

        view = objc.objc_object(c_void_p=int(widget.winId()))
        window = view.window()
        window.setLevel_(1000)  # NSScreenSaverWindowLevel
        # canJoinAllSpaces | fullScreenAuxiliary
        window.setCollectionBehavior_((1 << 0) | (1 << 8))
        objc.lookUpClass("NSApplication").sharedApplication().activateIgnoringOtherApps_(True)
    except Exception:  # noqa: BLE001
        log.warning("Could not raise overlay window level", exc_info=True)


class Overlay(QWidget):
    """Full-screen frozen screenshot with mode toolbar and box selection."""

    selected = Signal(object)  # Selection
    cancelled = Signal()

    def __init__(self, capture: Capture, mode: Mode = Mode.BOX) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if sys.platform != "darwin":
            flags |= Qt.WindowType.Tool  # no taskbar button on Windows
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._capture = capture
        self._pixmap = capture_to_pixmap(capture)
        self._mode = mode
        self._drag_start: QPoint | None = None
        self._drag_end: QPoint | None = None
        self._done = False
        s = capture.screen
        self.setGeometry(QRect(s.x, s.y, s.w, s.h))
        self._toolbar = self._build_toolbar()
        self._set_mode(mode)

    # ----- public -----

    @property
    def mode(self) -> Mode:
        return self._mode

    def present(self) -> None:
        """Show, raise above other windows and take keyboard focus."""
        self.show()
        raise_above_everything(self)
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def current_box(self) -> Rect | None:
        """The rectangle being dragged (logical), or None."""
        if self._drag_start is None or self._drag_end is None:
            return None
        a, b = self._drag_start, self._drag_end
        return normalize_rect(a.x(), a.y(), b.x(), b.y())

    # ----- toolbar -----

    def _build_toolbar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("toolbar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar.setStyleSheet(TOOLBAR_STYLE)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        self.box_button = QPushButton("Box (B)")
        self.full_button = QPushButton("Full screen (F)")
        self.cancel_button = QPushButton("Cancel (Esc)")
        group = QButtonGroup(bar)
        for button in (self.box_button, self.full_button):
            button.setCheckable(True)
            group.addButton(button)
        for button in (self.box_button, self.full_button, self.cancel_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        self.box_button.clicked.connect(lambda: self._set_mode(Mode.BOX))
        self.full_button.clicked.connect(self._choose_full)
        self.cancel_button.clicked.connect(self._cancel)
        bar.adjustSize()
        bar.move((self.width() - bar.width()) // 2, 16)
        return bar

    def _set_mode(self, mode: Mode) -> None:
        self._mode = mode
        self.box_button.setChecked(mode is Mode.BOX)
        self.full_button.setChecked(mode is Mode.FULL)
        cursor = Qt.CursorShape.CrossCursor if mode is Mode.BOX else Qt.CursorShape.ArrowCursor
        self.setCursor(QCursor(cursor))

    # ----- outcomes -----

    def _finish(self, selection: Selection) -> None:
        if self._done:
            return
        self._done = True
        log.info("Selection: %s %s", selection.mode.value, selection.rect)
        self.selected.emit(selection)

    def _choose_full(self) -> None:
        self._set_mode(Mode.FULL)
        self._finish(Selection(Mode.FULL, None))

    def _cancel(self) -> None:
        if self._done:
            return
        self._done = True
        log.info("Selection cancelled")
        self.cancelled.emit()

    # ----- events -----

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._cancel()
        elif key == Qt.Key.Key_F:
            self._choose_full()
        elif key == Qt.Key.Key_B:
            self._set_mode(Mode.BOX)
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._mode is Mode.BOX and event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = self._drag_end = event.position().toPoint()
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_start is not None:
            self._drag_end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._drag_end = event.position().toPoint()
        box = self.current_box()
        self._drag_start = self._drag_end = None
        self.update()
        if box is not None and is_big_enough(box):
            self._finish(Selection(Mode.BOX, box))
        else:
            log.info("Box too small (%s); ignored", box)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.fillRect(self.rect(), QColor(0, 0, 0, DIM_ALPHA))
        box = self.current_box()
        if box is not None and box.w > 0 and box.h > 0:
            target = QRect(box.x, box.y, box.w, box.h)
            s = self._capture.scale
            source = QRect(round(box.x * s), round(box.y * s), round(box.w * s), round(box.h * s))
            painter.drawPixmap(target, self._pixmap, source)
            painter.setPen(QPen(BORDER_COLOR, BORDER_WIDTH))
            painter.drawRect(target.adjusted(0, 0, -1, -1))
        painter.end()
