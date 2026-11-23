import logging

import pytest

from controller import Controller, InvalidTransition, State, can_transition


def _walk(path):
    c = Controller("X")
    for s in path:
        c.transition(s)
    return c


def test_agent_path_with_tool_loop_and_follow_up():
    c = _walk([State.SELECTING, State.CHOOSING, State.THINKING, State.ACTING, State.THINKING,
               State.ANSWERING, State.CHOOSING, State.THINKING, State.ANSWERING, State.IDLE])
    assert c.state is State.IDLE


def test_chip_path_skips_llm():
    c = _walk([State.SELECTING, State.CHOOSING, State.ACTING, State.ANSWERING])
    assert c.state is State.ANSWERING


@pytest.mark.parametrize("src", list(State))
def test_esc_to_idle_from_anywhere(src):
    assert can_transition(src, State.IDLE)


@pytest.mark.parametrize("src,dst", [
    (State.IDLE, State.CHOOSING), (State.IDLE, State.THINKING),
    (State.SELECTING, State.THINKING), (State.SELECTING, State.ACTING),
    (State.CHOOSING, State.ANSWERING), (State.ANSWERING, State.THINKING),
    (State.THINKING, State.CHOOSING),
])
def test_invalid_transitions(src, dst):
    assert not can_transition(src, dst)


def test_invalid_transition_raises_and_keeps_state():
    c = Controller("X")
    with pytest.raises(InvalidTransition):
        c.transition(State.ANSWERING)
    assert c.state is State.IDLE


def test_transitions_and_hotkey_logged(caplog):
    caplog.set_level(logging.INFO)
    c = Controller("Control+Option+B")
    c.transition(State.SELECTING)
    c.on_hotkey()
    assert "State IDLE -> SELECTING" in caplog.text
    assert "Hotkey pressed (Control+Option+B)" in caplog.text


# ---------- Phase 2 flow (fake overlay, no real screen) ----------

from PySide6.QtCore import QObject, Signal  # noqa: E402

from controller import Services  # noqa: E402


class FakeOverlay(QObject):
    selected = Signal(object)
    cancelled = Signal()

    def __init__(self, capture, mode):
        super().__init__()
        self.capture, self.mode = capture, mode
        self.presented = self.closed = False

    def present(self):
        self.presented = True

    def close(self):
        self.closed = True
        return True


class Sel:
    def __init__(self, mode, rect):
        self.mode, self.rect = mode, rect


def _flow(permission=True, capture_error=None):
    made, saved = [], []

    def take():
        if capture_error:
            raise capture_error
        return "CAPTURE"

    def make(cap, mode):
        made.append(FakeOverlay(cap, mode))
        return made[-1]

    services = Services(lambda: permission, take, make, lambda c, s: saved.append((c, s)))
    return Controller("X", services=services, mode="box"), made, saved


def test_hotkey_opens_overlay_with_last_mode():
    c, made, _ = _flow()
    c.on_hotkey()
    assert c.state is State.SELECTING
    assert made[0].presented and made[0].mode == "box" and made[0].capture == "CAPTURE"


def test_selection_saved_mode_remembered_back_to_idle(caplog):
    caplog.set_level(logging.INFO)
    c, made, saved = _flow()
    c.on_hotkey()
    sel = Sel("full", None)
    made[0].selected.emit(sel)
    assert saved == [("CAPTURE", sel)]
    assert made[0].closed and c.state is State.IDLE and c.mode == "full"
    assert "SELECTING -> CHOOSING" in caplog.text and "CHOOSING -> IDLE" in caplog.text


def test_cancel_closes_overlay():
    c, made, saved = _flow()
    c.on_hotkey()
    made[0].cancelled.emit()
    assert made[0].closed and c.state is State.IDLE and saved == []


def test_hotkey_ignored_while_selecting():
    c, made, _ = _flow()
    c.on_hotkey()
    c.on_hotkey()
    assert len(made) == 1


def test_missing_permission_stays_idle(qtbot):
    c, made, _ = _flow(permission=False)
    with qtbot.waitSignal(c.permission_missing):
        c.on_hotkey()
    assert c.state is State.IDLE and made == []


def test_capture_error_reported(qtbot):
    c, made, _ = _flow(capture_error=OSError("boom"))
    with qtbot.waitSignal(c.problem) as blocker:
        c.on_hotkey()
    assert "boom" in blocker.args[1] and c.state is State.IDLE and made == []
