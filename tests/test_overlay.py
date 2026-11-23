from datetime import datetime

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from capture import Capture, Rect
from overlay import Mode, Overlay, Selection, capture_to_pixmap


def _capture(scale=2.0):
    img = Image.new("RGB", (round(400 * scale), round(300 * scale)), "white")
    return Capture(img, Rect(0, 0, 400, 300), scale, datetime(2026, 1, 1))


@pytest.fixture
def overlay(qtbot):
    o = Overlay(_capture(), Mode.BOX)
    qtbot.addWidget(o)
    o.show()
    return o


def test_pixmap_paints_at_logical_size(qtbot):
    pm = capture_to_pixmap(_capture(2.0))
    assert pm.deviceIndependentSize().toSize().width() == 400


def test_geometry_matches_screen(overlay):
    assert (overlay.width(), overlay.height()) == (400, 300)


@pytest.mark.parametrize("mode", list(Mode))
def test_preselects_mode(qtbot, mode):
    o = Overlay(_capture(), mode)
    qtbot.addWidget(o)
    assert o.mode is mode
    assert o.box_button.isChecked() is (mode is Mode.BOX)


def test_escape_cancels_once(qtbot, overlay):
    with qtbot.waitSignal(overlay.cancelled):
        QTest.keyClick(overlay, Qt.Key.Key_Escape)
    with qtbot.assertNotEmitted(overlay.cancelled):
        QTest.keyClick(overlay, Qt.Key.Key_Escape)


def test_f_selects_full_screen(qtbot, overlay):
    with qtbot.waitSignal(overlay.selected) as blocker:
        QTest.keyClick(overlay, Qt.Key.Key_F)
    assert blocker.args[0] == Selection(Mode.FULL, None)


def test_b_switches_to_box(qtbot):
    o = Overlay(_capture(), Mode.FULL)
    qtbot.addWidget(o)
    QTest.keyClick(o, Qt.Key.Key_B)
    assert o.mode is Mode.BOX


def _drag(widget, start, end):
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(*start))
    QTest.mouseMove(widget, QPoint(*end))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(*end))


def test_drag_selects_box(qtbot, overlay):
    with qtbot.waitSignal(overlay.selected) as blocker:
        _drag(overlay, (150, 200), (50, 100))  # dragged up-left
    assert blocker.args[0] == Selection(Mode.BOX, Rect(50, 100, 100, 100))


def test_tiny_box_ignored_then_real_box(qtbot, overlay):
    with qtbot.assertNotEmitted(overlay.selected):
        _drag(overlay, (50, 100), (60, 200))  # 10 px wide
    with qtbot.waitSignal(overlay.selected):
        _drag(overlay, (50, 100), (80, 130))  # 30x30


def test_toolbar_buttons(qtbot, overlay):
    with qtbot.waitSignal(overlay.selected) as blocker:
        overlay.full_button.click()
    assert blocker.args[0].mode is Mode.FULL
    o2 = Overlay(_capture(), Mode.BOX)
    qtbot.addWidget(o2)
    with qtbot.waitSignal(o2.cancelled):
        o2.cancel_button.click()


def test_paint_does_not_crash_while_dragging(qtbot, overlay):
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    QTest.mouseMove(overlay, QPoint(100, 100))
    overlay.repaint()
    assert overlay.current_box() == Rect(10, 10, 90, 90)
