import pytest

from bubble import BUBBLE_WIDTH, Bubble, place_bubble
from capture import Rect
from chips import Chip, ChipPanel, place_panel

SCREEN = (1470, 956)


# ---------- chips ----------

def test_panel_below_box():
    assert place_panel(Rect(100, 100, 300, 200), (300, 40), SCREEN) == (100, 308)


def test_panel_flips_above_near_bottom():
    assert place_panel(Rect(100, 850, 300, 80), (300, 40), SCREEN) == (100, 802)


def test_panel_inside_when_box_fills_height():
    x, y = place_panel(Rect(100, 0, 300, 956), (300, 40), SCREEN)
    assert y == 956 - 40 - 8


def test_panel_clamped_horizontally():
    assert place_panel(Rect(1400, 100, 60, 60), (300, 40), SCREEN)[0] == 1470 - 300 - 8


def test_panel_full_screen_bottom_centre():
    assert place_panel(None, (300, 40), SCREEN) == (585, 908)


# ---------- bubble ----------

def test_bubble_right_of_box():
    assert place_bubble(Rect(100, 100, 300, 200), (380, 150), SCREEN) == (412, 100)


def test_bubble_flips_left_near_right_edge():
    assert place_bubble(Rect(1000, 100, 300, 200), (380, 150), SCREEN) == (608, 100)


def test_bubble_below_when_box_is_wide():
    box = Rect(50, 100, 1370, 200)
    avoid = Rect(50, 308, 300, 40)  # chips below the box
    assert place_bubble(box, (380, 150), SCREEN, avoid) == (50, 360)


def test_bubble_above_when_no_room_below():
    box = Rect(50, 500, 1370, 400)
    assert place_bubble(box, (380, 150), SCREEN) == (50, 338)


def test_bubble_vertical_clamp():
    assert place_bubble(Rect(100, 900, 300, 40), (380, 150), SCREEN) == (412, 956 - 150 - 12)


def test_bubble_full_screen_bottom_right_above_chips_if_overlapping():
    assert place_bubble(None, (380, 150), SCREEN) == (1078, 794)
    avoid = Rect(1000, 900, 400, 40)
    assert place_bubble(None, (380, 150), SCREEN, avoid) == (1078, 738)


@pytest.mark.parametrize("box", [Rect(0, 0, 1470, 956), Rect(700, 400, 50, 50), Rect(1440, 930, 25, 25)])
def test_bubble_always_on_screen(box):
    x, y = place_bubble(box, (380, 300), SCREEN)
    assert 0 <= x and x + 380 <= 1470 and 0 <= y and y + 300 <= 956


# ---------- widgets ----------

def test_chip_panel_emits_and_ask_disabled(qtbot):
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    panel = ChipPanel(host)
    assert not panel.buttons[Chip.ASK].isEnabled()
    with qtbot.waitSignal(panel.chosen) as blocker:
        panel.buttons[Chip.TRANSLATE].click()
    assert blocker.args[0] is Chip.TRANSLATE
    panel.set_busy(True)
    assert not panel.buttons[Chip.COPY].isEnabled()
    panel.set_busy(False)
    assert panel.buttons[Chip.COPY].isEnabled() and not panel.buttons[Chip.ASK].isEnabled()


def test_bubble_streams_and_copies_payload(qtbot):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    b = Bubble(host)
    b.set_step("Looking at the image…")
    b.append_text("A red ")
    b.append_text("circle.")
    assert b.text == "A red circle." and b.width() == BUBBLE_WIDTH
    b.set_payload("A red circle.")
    with qtbot.waitSignal(b.copied):
        b.copy_button.click()
    assert QGuiApplication.clipboard().text() == "A red circle."
    assert b.step.text() == "Copied"


def test_bubble_offer(qtbot):
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    b = Bubble(host)
    b.show_offer("describe", "Describe")
    with qtbot.waitSignal(b.offer_clicked) as blocker:
        b.offer.click()
    assert blocker.args[0] == "describe"


def test_ongoing_step_counts_seconds(qtbot, monkeypatch):
    import bubble as bubble_mod
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    b = Bubble(host)
    now = [100.0]
    monkeypatch.setattr(bubble_mod.time, "monotonic", lambda: now[0])
    b.set_step("Thinking…")
    assert b.step_is_ongoing
    now[0] = 112.4
    b._tick()
    assert b.step.text() == "Thinking… 12 s"
    b.set_step("Copied")
    assert not b.step_is_ongoing and not b._ticker.isActive() and b.step.text() == "Copied"
