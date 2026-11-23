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
