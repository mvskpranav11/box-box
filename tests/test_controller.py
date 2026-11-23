import logging

import pytest

from controller import Controller, InvalidTransition, State, can_transition


def test_happy_path_and_tool_loop():
    path = [State.SELECTING, State.ASKING, State.THINKING, State.ACTING, State.THINKING,
            State.ANSWERING, State.ASKING, State.THINKING, State.ANSWERING, State.IDLE]
    c = Controller("X")
    for s in path:
        c.transition(s)
    assert c.state is State.IDLE


@pytest.mark.parametrize("src", list(State))
def test_esc_to_idle_from_anywhere(src):
    assert can_transition(src, State.IDLE)


@pytest.mark.parametrize("src,dst", [(State.IDLE, State.ASKING), (State.SELECTING, State.THINKING),
                                     (State.ACTING, State.ANSWERING), (State.ANSWERING, State.THINKING)])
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
