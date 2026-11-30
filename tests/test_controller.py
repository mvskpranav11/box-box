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


# ---------- session flow: real overlay (offscreen), fake engines ----------

import time  # noqa: E402
from datetime import datetime  # noqa: E402

from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from capture import Capture, Rect  # noqa: E402
from chips import Chip  # noqa: E402
from config import Settings  # noqa: E402
from controller import Services  # noqa: E402
from overlay import Mode, Overlay, Selection  # noqa: E402
from llm import ToolCall  # noqa: E402
from tests.fakes import FakeOcr, FakeTranslator, FakeVision, ScriptedProvider  # noqa: E402
from tools.base import Engines, OcrBox, Session  # noqa: E402


def _capture():
    return Capture(Image.new("RGB", (800, 600), "white"), Rect(0, 0, 400, 300), 2.0, datetime(2026, 1, 1))


RIGS: list = []


@pytest.fixture(autouse=True)
def _cleanup_sessions():
    """Cancel any live session (stops workers) after each test."""
    yield
    while RIGS:
        rig = RIGS.pop()
        rig.c.cancel()
        rig.c.wait_for_workers()


class Rig:
    """Controller + real Overlay + fake engines, with hooks recorded."""

    def __init__(self, qtbot, permission=True, capture_error=None, ocr=None, translator=None,
                 vision=None, download_error=None, llm=None, voice=None, speaker=None, voice_reply=False):
        self.qtbot, self.saved, self.copied, self.downloads, self.overlays = qtbot, [], [], [], []
        self.translator = translator or FakeTranslator()
        self.engines = Engines(ocr or FakeOcr([OcrBox("Hola amigo, ¿cómo estás hoy?", 100, 60, 300, 90)]),
                               self.translator, vision or FakeVision(), llm or ScriptedProvider([]))

        def take():
            if capture_error:
                raise capture_error
            return _capture()

        def make_overlay(cap, mode):
            o = Overlay(cap, mode or Mode.BOX)  # deletes itself on close; not registered with qtbot
            self.overlays.append(o)
            return o

        def download(src, dst, io):
            if download_error:
                raise download_error
            io.progress(50)
            self.downloads.append((src, dst))
            self.translator.pairs.add((src, dst))
            return "ok"

        services = Services(
            has_permission=lambda: permission, take_capture=take, make_overlay=make_overlay,
            on_selection=lambda c, sel: self.saved.append(sel),
            make_session=lambda cap, rect: Session(cap, rect, Settings(), self.engines, self.copied.append),
            download_pack=download, after_download=lambda: None, speaker=speaker, **(voice or {}))
        self.c = Controller("X", services=services, mode=Mode.BOX, voice_reply=voice_reply)
        RIGS.append(self)


    @property
    def overlay(self):
        return self.overlays[-1]

    def select_box(self):
        """Drag a box on the backdrop. Starts below the toolbar (top centre, ~y 16-56; its width
        depends on font metrics, so a press near it could land on a button on some machines)."""
        self.c.on_hotkey()
        o = self.overlay
        QTest.mousePress(o, Qt.MouseButton.LeftButton, pos=QPoint(50, 100))
        QTest.mouseMove(o, QPoint(250, 200))
        QTest.mouseRelease(o, Qt.MouseButton.LeftButton, pos=QPoint(250, 200))
        assert self.c.state is State.CHOOSING, f"no selection was made (state {self.c.state})"

    def chip(self, chip):
        self.c.on_chip(chip)
        self.qtbot.waitUntil(lambda: self.c.state is State.ANSWERING
                             and self.overlay.chip_panel.buttons[Chip.COPY].isEnabled(), timeout=15000)
        self.c.wait_for_workers()
        self.qtbot.wait(20)


def test_hotkey_opens_overlay_with_last_mode(qtbot):
    r = Rig(qtbot)
    r.c.on_hotkey()
    assert r.c.state is State.SELECTING and r.overlay.isVisible() and r.overlay.mode is Mode.BOX


def test_selection_starts_ocr_and_shows_chips(qtbot, caplog):
    caplog.set_level(logging.INFO)
    r = Rig(qtbot)
    r.select_box()
    assert r.c.state is State.CHOOSING and r.saved == [Selection(Mode.BOX, Rect(50, 100, 200, 100))]
    assert r.overlay.chip_panel is not None and r.overlay.chip_panel.isVisible()
    qtbot.waitUntil(lambda: r.c.session.ocr_ready, timeout=3000)
    assert "SELECTING -> CHOOSING" in caplog.text


def test_copy_chip_copies_only_text(qtbot):
    r = Rig(qtbot)
    r.select_box()
    r.chip(Chip.COPY)
    b = r.overlay.bubble
    assert r.copied == ["Hola amigo, ¿cómo estás hoy?"]
    assert b.step.text() == "Copied" and b.text.startswith("Copied (1 line)")
    assert b.payload == "Hola amigo, ¿cómo estás hoy?"


def test_translate_chip(qtbot):
    r = Rig(qtbot)
    r.select_box()
    r.chip(Chip.TRANSLATE)
    b = r.overlay.bubble
    assert b.step.text() == "Translated from Spanish" and b.text == "[es->en] Hola amigo, ¿cómo estás hoy?"


def test_describe_chip_streams(qtbot):
    r = Rig(qtbot)
    r.select_box()
    r.chip(Chip.DESCRIBE)
    assert r.overlay.bubble.text == "A red circle." and r.overlay.bubble.payload == "A red circle."


def test_no_text_offers_describe(qtbot):
    r = Rig(qtbot, ocr=FakeOcr([]))
    r.select_box()
    r.chip(Chip.COPY)
    b = r.overlay.bubble
    assert b.text == "No text found in this area" and b.offer.isVisibleTo(b) and r.copied == []
    b.offer.click()
    qtbot.waitUntil(lambda: b.text == "A red circle.", timeout=15000)
    r.c.wait_for_workers()


def test_missing_pack_download_then_translate(qtbot):
    r = Rig(qtbot, translator=FakeTranslator(pairs=[]))
    r.select_box()
    r.chip(Chip.TRANSLATE)
    b = r.overlay.bubble
    assert "Missing language pack" in b.text and b.offer.text() == "Download language pack"
    b.offer.click()
    qtbot.waitUntil(lambda: b.step.text() == "Translated from Spanish", timeout=15000)
    r.c.wait_for_workers()
    assert r.downloads == [("es", "en")]


def test_download_failure_reported(qtbot):
    r = Rig(qtbot, translator=FakeTranslator(pairs=[]), download_error=OSError("offline"))
    r.select_box()
    r.chip(Chip.TRANSLATE)
    r.overlay.bubble.offer.click()
    qtbot.waitUntil(lambda: "Download failed: offline" in r.overlay.bubble.text, timeout=15000)
    r.c.wait_for_workers()
    b = r.overlay.bubble
    assert not b.progress.isVisibleTo(b) and b.offer.text() == "Retry download" and b.offer.isVisibleTo(b)


def test_tool_error_shown_not_crash(qtbot):
    r = Rig(qtbot, vision=FakeVision(error=RuntimeError("Ollama is not running")))
    r.select_box()
    r.chip(Chip.DESCRIBE)
    assert "Ollama is not running" in r.overlay.bubble.text and r.c.state is State.ANSWERING


def test_second_chip_after_answer(qtbot, caplog):
    caplog.set_level(logging.INFO)
    r = Rig(qtbot)
    r.select_box()
    r.chip(Chip.COPY)
    r.chip(Chip.TRANSLATE)
    assert "ANSWERING -> CHOOSING" in caplog.text and r.overlay.bubble.step.text() == "Translated from Spanish"


def test_esc_mid_action_cancels(qtbot):
    class SlowVision(FakeVision):
        def describe(self, png, prompt, on_token, should_stop):
            for _ in range(200):
                if should_stop():
                    from tools.base import Cancelled
                    raise Cancelled()
                time.sleep(0.01)
            return "late"

    r = Rig(qtbot, vision=SlowVision())
    r.select_box()
    r.c.on_chip(Chip.DESCRIBE)
    overlay = r.overlay
    QTest.keyClick(overlay, Qt.Key.Key_Escape)
    assert r.c.state is State.IDLE and r.c.session is None
    r.c.wait_for_workers()  # worker sees the cancel and stops quickly


def test_click_outside_cancels(qtbot):
    r = Rig(qtbot)
    r.select_box()
    QTest.mouseClick(r.overlay, Qt.MouseButton.LeftButton, pos=QPoint(390, 10))
    assert r.c.state is State.IDLE


def test_hotkey_ignored_while_busy(qtbot):
    r = Rig(qtbot)
    r.c.on_hotkey()
    r.c.on_hotkey()
    assert len(r.overlays) == 1


def test_missing_permission_stays_idle(qtbot):
    r = Rig(qtbot, permission=False)
    with qtbot.waitSignal(r.c.permission_missing):
        r.c.on_hotkey()
    assert r.c.state is State.IDLE and r.overlays == []


def test_capture_error_reported(qtbot):
    r = Rig(qtbot, capture_error=OSError("boom"))
    with qtbot.waitSignal(r.c.problem) as blocker:
        r.c.on_hotkey()
    assert "boom" in blocker.args[1] and r.c.state is State.IDLE


# ---------- Ask / agent ----------

def _ask(r, qtbot, question, expect_text=None):
    """Send a question and wait until its answer is shown (by text when given: robust under load)."""
    r.overlay.bubble.input.setText(question)
    QTest.keyClick(r.overlay.bubble.input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: r.c.state is State.ANSWERING and r.overlay.bubble.input.isEnabled()
                    and (expect_text is None or r.overlay.bubble.text == expect_text), timeout=15000)
    r.c.wait_for_workers()
    qtbot.wait(20)


def test_ask_chip_opens_focused_input(qtbot):
    r = Rig(qtbot)
    r.select_box()
    assert r.overlay.chip_panel.buttons[Chip.ASK].isEnabled()
    r.overlay.chip_panel.buttons[Chip.ASK].click()
    b = r.overlay.bubble
    assert b.input.isVisibleTo(b) and b.step.text() == "Ask anything about this area"
    assert r.c.state is State.CHOOSING


def test_ask_runs_agent_with_tools_and_states(qtbot, caplog):
    caplog.set_level(logging.INFO)
    llm = ScriptedProvider([ToolCall("translate", {}), ToolCall("copy_to_clipboard", {"what": "translation"})])
    r = Rig(qtbot, llm=llm)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    _ask(r, qtbot, "translate this and copy it")
    b = r.overlay.bubble
    assert r.copied == ["[es->en] Hola amigo, ¿cómo estás hoy?"]
    assert b.text.startswith("Copied the translation (1 line)") and b.step.text() == "Copied"
    for t in ("CHOOSING -> THINKING", "THINKING -> ACTING", "ACTING -> THINKING", "ACTING -> ANSWERING"):
        assert t in caplog.text


def test_follow_up_keeps_history(qtbot, caplog):
    caplog.set_level(logging.INFO)
    llm = ScriptedProvider(["It greets a friend.", "Hola means hello."])
    r = Rig(qtbot, llm=llm)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    _ask(r, qtbot, "what does this say?", "It greets a friend.")
    _ask(r, qtbot, "what does hola mean?", "Hola means hello.")
    assert len(llm.calls) == 2
    assert [m["role"] for m in llm.calls[1]["messages"]] == ["system", "user", "assistant", "user"]
    assert "ANSWERING -> CHOOSING" in caplog.text


def test_esc_during_agent_stops_it(qtbot):
    llm = ScriptedProvider([" ".join(["word"] * 400)], delay=0.01)
    r = Rig(qtbot, llm=llm)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    r.overlay.bubble.input.setText("what does this say?")
    QTest.keyClick(r.overlay.bubble.input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: r.c.state is State.ANSWERING, timeout=3000)
    start = time.perf_counter()
    QTest.keyClick(r.overlay.bubble.input, Qt.Key.Key_Escape)  # Esc from the question box
    assert r.c.state is State.IDLE
    r.c.wait_for_workers()
    assert time.perf_counter() - start < 1.0


def test_agent_error_shown(qtbot):
    class Broken(ScriptedProvider):
        def chat_stream(self, messages, tools, should_stop, on_status=None):
            raise RuntimeError("Ollama is not running. Open the Ollama app and try again.")
            yield

    r = Rig(qtbot, llm=Broken([]))
    r.select_box()
    r.c.on_chip(Chip.ASK)
    _ask(r, qtbot, "what does this say?")
    assert "Ollama is not running" in r.overlay.bubble.text


# ---------- voice (push-to-talk) ----------

import numpy as np  # noqa: E402

from voice_input import DIDNT_CATCH, NO_MIC, Heard  # noqa: E402


class FakeRecorder:
    def __init__(self, audio=None, start_error=None):
        self.recording, self.starts, self.audio, self.start_error = False, 0, audio, start_error

    def start(self):
        if self.start_error:
            raise self.start_error
        self.recording, self.starts = True, self.starts + 1

    def stop(self):
        self.recording = False
        return self.audio if self.audio is not None else np.full(16000, 0.1, np.float32)


class FakeTranscriber:
    def __init__(self, heard=Heard(text="translate this and copy it")):
        self.heard, self.calls = heard, 0

    def transcribe(self, audio, should_stop=lambda: False):
        self.calls += 1
        return self.heard


def voice(recorder=None, transcriber=None, mic=True, model=True, download=None):
    return {"recorder": recorder or FakeRecorder(), "transcriber": transcriber or FakeTranscriber(),
            "mic_available": lambda: mic, "speech_model_present": lambda: model,
            "download_speech_model": download}


def _wait_heard(r, qtbot, step):
    qtbot.waitUntil(lambda: r.overlay.bubble.step.text().startswith(step), timeout=15000)
    r.c.wait_for_workers()


def test_space_on_backdrop_records_and_fills_question_box(qtbot):
    v = voice()
    r = Rig(qtbot, voice=v)
    r.select_box()
    QTest.keyPress(r.overlay, Qt.Key.Key_Space)
    b = r.overlay.bubble
    assert v["recorder"].recording and b.step.text() == "Listening…" and b.input.isVisibleTo(b)
    QTest.keyRelease(r.overlay, Qt.Key.Key_Space)
    _wait_heard(r, qtbot, "Edit if needed")
    assert b.input.text() == "translate this and copy it" and not v["recorder"].recording
    assert r.c.state is State.CHOOSING  # not sent: editable first


def test_spoken_question_can_be_edited_and_sent(qtbot):
    llm = ScriptedProvider(["It says the train leaves at eight."])
    r = Rig(qtbot, llm=llm, voice=voice(transcriber=FakeTranscriber(Heard(text="what does this say"))))
    r.select_box()
    r.overlay.chip_panel.buttons[Chip.ASK].click()
    b = r.overlay.bubble
    b.mic.pressed.emit()
    b.mic.released.emit()
    _wait_heard(r, qtbot, "Edit if needed")
    b.input.setText(b.input.text() + "?")  # user edits
    _ask(r, qtbot, b.input.text())
    assert llm.calls[0]["messages"][-1]["content"] == "what does this say?"
    assert b.text == "It says the train leaves at eight."


def test_space_in_empty_box_talks_but_types_when_text_present(qtbot):
    v = voice()
    r = Rig(qtbot, voice=v)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    b = r.overlay.bubble
    QTest.keyPress(b.input, Qt.Key.Key_Space)
    assert v["recorder"].recording
    QTest.keyRelease(b.input, Qt.Key.Key_Space)
    _wait_heard(r, qtbot, "Edit if needed")
    QTest.keyClick(b.input, Qt.Key.Key_Space)  # box has text now: a normal space
    assert b.input.text().endswith(" ") and v["recorder"].starts == 1


def test_autorepeat_starts_only_once(qtbot):
    v = voice()
    r = Rig(qtbot, voice=v)
    r.select_box()
    QTest.keyPress(r.overlay, Qt.Key.Key_Space)
    r.c.start_talk()  # a repeat / second press while recording is ignored
    assert v["recorder"].starts == 1


def test_empty_audio_says_didnt_catch(qtbot):
    r = Rig(qtbot, voice=voice(transcriber=FakeTranscriber(Heard(problem=DIDNT_CATCH))))
    r.select_box()
    r.c.start_talk()
    r.c.stop_talk()
    _wait_heard(r, qtbot, DIDNT_CATCH)
    assert r.overlay.bubble.input.text() == ""


def test_no_microphone_means_typing_only(qtbot):
    v = voice(mic=False)
    r = Rig(qtbot, voice=v)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    b = r.overlay.bubble
    assert not b.mic.isEnabled() and b.mic.toolTip() == NO_MIC
    QTest.keyClick(b.input, Qt.Key.Key_Space)
    assert b.input.text() == " " and v["recorder"].starts == 0


def test_esc_while_recording_stops_it(qtbot):
    v = voice()
    r = Rig(qtbot, voice=v)
    r.select_box()
    r.c.start_talk()
    QTest.keyClick(r.overlay, Qt.Key.Key_Escape)
    assert not v["recorder"].recording and r.c.state is State.IDLE and v["transcriber"].calls == 0


def test_missing_speech_model_offers_download(qtbot):
    present = [False]

    def download(io):
        io.progress(50)
        present[0] = True
        return "ok"

    v = voice(model=False, download=download)
    v["speech_model_present"] = lambda: present[0]
    r = Rig(qtbot, voice=v)
    r.select_box()
    r.c.start_talk()
    b = r.overlay.bubble
    assert b.offer.text() == "Download speech model" and not v["recorder"].recording
    b.offer.click()
    _wait_heard(r, qtbot, "Speech model ready")
    r.c.start_talk()
    assert v["recorder"].recording


def test_mic_start_error_reported(qtbot):
    r = Rig(qtbot, voice=voice(recorder=FakeRecorder(start_error=OSError("device busy"))))
    r.select_box()
    r.c.start_talk()
    assert "device busy" in r.overlay.bubble.step.text()


# ---------- spoken reply ----------

class FakeSpeaker:
    def __init__(self):
        self.said, self.stops, self.languages = [], 0, []

    def set_language(self, language):
        self.languages.append(language)

    def say(self, s):
        self.said.append(s)

    def stop(self):
        self.stops += 1


def test_agent_answer_spoken_while_streaming(qtbot):
    sp = FakeSpeaker()
    llm = ScriptedProvider(["The train leaves at eight. Buy a ticket at the station. Thanks"], delay=0.02)
    r = Rig(qtbot, llm=llm, speaker=sp, voice_reply=True)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    r.overlay.bubble.input.setText("what does this say?")
    QTest.keyClick(r.overlay.bubble.input, Qt.Key.Key_Return)
    # the first sentence is spoken before the answer has finished streaming
    qtbot.waitUntil(lambda: sp.said == ["The train leaves at eight."], timeout=15000)
    assert r.c.state is State.ANSWERING and r.overlay.bubble.input.isEnabled() is False
    qtbot.waitUntil(lambda: r.overlay.bubble.input.isEnabled(), timeout=15000)
    r.c.wait_for_workers()
    assert sp.said == ["The train leaves at eight.", "Buy a ticket at the station.", "Thanks"]
    assert not any("…" in s or "Thinking" in s for s in sp.said)  # step lines never spoken


def test_translate_chip_spoken_copy_chip_says_only_copied(qtbot):
    sp = FakeSpeaker()
    r = Rig(qtbot, speaker=sp, voice_reply=True)
    r.select_box()
    r.chip(Chip.TRANSLATE)
    assert sp.said == ["[es->en] Hola amigo, ¿cómo estás hoy?"]
    r.chip(Chip.COPY)
    assert sp.said[-1] == "Copied, 1 line"


def test_voice_reply_off_speaks_nothing(qtbot):
    sp = FakeSpeaker()
    r = Rig(qtbot, speaker=sp, voice_reply=False)
    r.select_box()
    r.chip(Chip.TRANSLATE)
    assert sp.said == []


def test_bubble_toggle_turns_voice_on_and_off(qtbot):
    sp = FakeSpeaker()
    r = Rig(qtbot, speaker=sp, voice_reply=False)
    r.select_box()
    r.chip(Chip.COPY)
    b = r.overlay.bubble
    with qtbot.waitSignal(r.c.voice_reply_changed) as blocker:
        b.voice.click()
    assert blocker.args == [True] and r.c.voice_reply and b.voice.text() == "🔈"
    r.chip(Chip.TRANSLATE)
    assert sp.said
    stops = sp.stops
    b.voice.click()
    assert not r.c.voice_reply and sp.stops > stops  # turning off stops speech now


def test_esc_stops_speech(qtbot):
    sp = FakeSpeaker()
    r = Rig(qtbot, speaker=sp, voice_reply=True)
    r.select_box()
    r.chip(Chip.TRANSLATE)
    stops = sp.stops
    QTest.keyClick(r.overlay, Qt.Key.Key_Escape)
    assert sp.stops > stops and r.c.state is State.IDLE


def test_push_to_talk_stops_speech(qtbot):
    sp = FakeSpeaker()
    r = Rig(qtbot, speaker=sp, voice_reply=True, voice=voice())
    r.select_box()
    r.chip(Chip.TRANSLATE)
    stops = sp.stops
    r.c.start_talk()
    assert sp.stops > stops


def test_no_speaker_hides_toggle(qtbot):
    r = Rig(qtbot)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    assert not r.overlay.bubble.voice.isVisibleTo(r.overlay.bubble)


# ---------- error cases (Phase 7 audit) ----------

from controller import is_setup_error  # noqa: E402


def test_is_setup_error():
    assert is_setup_error("Something went wrong: Ollama is not running. Open the Ollama app and try again.")
    assert is_setup_error("describe_image failed: Model qwen2.5vl:3b is not installed. Run: ollama pull qwen2.5vl:3b")
    assert is_setup_error("Ollama stopped responding. Open the Ollama app and try again.")
    assert not is_setup_error("The train leaves at eight.")


def test_ollama_down_during_ask_notifies_setup(qtbot):
    class Down(ScriptedProvider):
        def chat_stream(self, messages, tools, should_stop, on_status=None):
            raise RuntimeError("Ollama is not running. Open the Ollama app and try again.")
            yield

    r = Rig(qtbot, llm=Down([]))
    r.select_box()
    r.c.on_chip(Chip.ASK)
    with qtbot.waitSignal(r.c.problem, timeout=15000) as blocker:
        r.overlay.bubble.input.setText("what does this say?")
        QTest.keyClick(r.overlay.bubble.input, Qt.Key.Key_Return)
    assert blocker.args[0] == "BOX BOX: setup needed" and "Ollama is not running" in r.overlay.bubble.text
    r.c.wait_for_workers()


def test_missing_vision_model_during_describe_notifies_setup(qtbot):
    err = RuntimeError("Model qwen2.5vl:3b is not installed. Run: ollama pull qwen2.5vl:3b")
    r = Rig(qtbot, vision=FakeVision(error=err))
    r.select_box()
    with qtbot.waitSignal(r.c.problem, timeout=15000) as blocker:
        r.c.on_chip(Chip.DESCRIBE)
    assert "ollama pull qwen2.5vl:3b" in blocker.args[1]
    r.c.wait_for_workers()


def test_failing_ocr_reported_not_crash(qtbot):
    def boom(image):
        raise RuntimeError("onnxruntime exploded")

    r = Rig(qtbot, ocr=FakeOcr(fn=boom))
    r.select_box()
    r.chip(Chip.COPY)
    assert "onnxruntime exploded" in r.overlay.bubble.text and r.c.state is State.ANSWERING


def test_answer_language_picks_voice(qtbot):
    sp = FakeSpeaker()
    llm = ScriptedProvider(["Le train part à huit heures du matin. Merci beaucoup."])
    r = Rig(qtbot, llm=llm, speaker=sp, voice_reply=True)
    r.select_box()
    r.c.on_chip(Chip.ASK)
    _ask(r, qtbot, "say it in French", "Le train part à huit heures du matin. Merci beaucoup.")
    assert sp.languages[:1] == ["fr"] and len(sp.said) == 2
