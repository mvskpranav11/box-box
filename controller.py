"""Application state machine and session flow. Every transition is logged.

IDLE -> SELECTING -> CHOOSING -> THINKING <-> ACTING -> ANSWERING -> IDLE
Chip actions (no LLM): CHOOSING -> ACTING -> ANSWERING.
Follow-ups / another chip: ANSWERING -> CHOOSING. Any state -> IDLE (Esc / click outside).

Voice: hold Space / the mic -> record (state unchanged: CHOOSING or ANSWERING) -> release ->
transcribe in a worker -> the transcript goes into the question box to edit and send with Enter.

Flow: hotkey -> capture -> overlay (SELECTING) -> selection: OCR starts at once in a worker,
chips appear (CHOOSING) -> chip: tool chain in a worker (ACTING), bubble shows step lines and
the answer (ANSWERING). Ask / follow-up question: the agent runs in a worker and reports its
phase (THINKING <-> ACTING -> ANSWERING). Esc cancels everything and drops the session.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from agent import Agent, AgentResult
from chips import ACTIONS, Chip, ChipOutcome
from tools.base import Session
from tts import MIN_CHARS_TO_DETECT, SentenceSplitter, copy_phrase, split_sentences
from voice_input import MAX_RECORD_S, NO_MIC, Heard
from workers import TaskIO, TaskWorker

log = logging.getLogger(__name__)


class State(Enum):
    """Controller states."""

    IDLE = "IDLE"
    SELECTING = "SELECTING"
    CHOOSING = "CHOOSING"
    THINKING = "THINKING"
    ACTING = "ACTING"
    ANSWERING = "ANSWERING"


ALLOWED: dict[State, frozenset[State]] = {
    State.IDLE: frozenset({State.SELECTING}),
    State.SELECTING: frozenset({State.CHOOSING}),
    State.CHOOSING: frozenset({State.THINKING, State.ACTING}),
    State.THINKING: frozenset({State.ACTING, State.ANSWERING}),
    State.ACTING: frozenset({State.THINKING, State.ANSWERING}),
    State.ANSWERING: frozenset({State.CHOOSING}),
}


def can_transition(src: State, dst: State) -> bool:
    """True if src -> dst is allowed. Any state may go to IDLE (cancel/finish)."""
    return dst is State.IDLE or dst in ALLOWED[src]


class InvalidTransition(RuntimeError):
    """Raised when a disallowed transition is requested."""


@dataclass
class Services:
    """Side effects the controller drives; injected so the flow is unit-testable."""

    has_permission: Callable[[], bool]
    take_capture: Callable[[], Any]  # -> capture.Capture
    make_overlay: Callable[[Any, Any], Any]  # (Capture, Mode) -> overlay.Overlay
    on_selection: Callable[[Any, Any], None]  # (Capture, Selection) -> None (debug save, settings)
    make_session: Callable[[Any, Any], Session]  # (Capture, Rect | None) -> Session
    download_pack: Callable[[str, str, TaskIO], str]  # (source, target, io) -> status line
    after_download: Callable[[], None]  # e.g. reload Argos' language list
    # Voice (Phase 5). None = voice off (e.g. in older tests).
    recorder: Any = None  # voice_input.Recorder
    transcriber: Any = None  # voice_input.Transcriber
    mic_available: Callable[[], bool] = field(default=lambda: False)
    speech_model_present: Callable[[], bool] = field(default=lambda: True)
    download_speech_model: Callable[[TaskIO], str] | None = None
    speaker: Any = None  # tts.Speaker (Phase 6); None = no spoken reply


SETUP_ERROR_MARKERS = ("Ollama is not running", "Ollama stopped responding", "is not installed. Run: ollama pull")


def is_setup_error(text: str) -> bool:
    """True for answers that mean Ollama or a model is missing (the fix is in Setup)."""
    return any(marker in text for marker in SETUP_ERROR_MARKERS)


class Controller(QObject):
    """Owns the current state and the current capture session."""

    state_changed = Signal(object, object)  # (old State, new State)
    problem = Signal(str, str)  # (title, message) for a tray notification
    permission_missing = Signal()
    voice_reply_changed = Signal(bool)  # toggled from the bubble (app saves + syncs the tray)

    def __init__(
        self,
        hotkey_label: str,
        parent: QObject | None = None,
        services: Services | None = None,
        mode: Any = None,
        voice_reply: bool = False,
    ) -> None:
        super().__init__(parent)
        self._state = State.IDLE
        self._hotkey_label = hotkey_label
        self._services = services
        self._mode = mode  # last-used overlay.Mode
        self._overlay: Any = None
        self._capture: Any = None
        self._session: Session | None = None
        self._workers: set[TaskWorker] = set()
        self._offer_data: dict[str, Any] = {}
        self._wired_bubble: Any = None
        self._voice_reply = voice_reply
        self._splitter = SentenceSplitter()
        self._spoke_stream = False
        self._voice_language_set = False
        self._record_timer = QTimer(self)
        self._record_timer.setSingleShot(True)
        self._record_timer.timeout.connect(self.stop_talk)

    # ----- state -----

    @property
    def state(self) -> State:
        return self._state

    @property
    def mode(self) -> Any:
        """Last-used selection mode (preselected next time)."""
        return self._mode

    @mode.setter
    def mode(self, value: Any) -> None:
        self._mode = value

    @property
    def session(self) -> Session | None:
        return self._session

    @property
    def overlay(self) -> Any:
        return self._overlay

    def transition(self, dst: State) -> None:
        """Move to `dst`, logging it; raise InvalidTransition if not allowed."""
        src = self._state
        if not can_transition(src, dst):
            raise InvalidTransition(f"{src.value} -> {dst.value}")
        self._state = dst
        log.info("State %s -> %s", src.value, dst.value)
        self.state_changed.emit(src, dst)

    def set_hotkey_label(self, label: str) -> None:
        self._hotkey_label = label

    # ----- spoken reply -----

    @property
    def voice_reply(self) -> bool:
        return self._voice_reply

    def set_voice_reply(self, on: bool) -> None:
        """Turn the spoken reply on/off (off also stops speech now)."""
        self._voice_reply = on
        log.info("Voice reply %s", "on" if on else "off")
        if not on:
            self._speech_reset()
        if self._overlay is not None and self._overlay.bubble is not None:
            self._overlay.bubble.set_voice_reply(on, self._speaker is not None)

    @property
    def _speaker(self) -> Any:
        return self._services.speaker if self._services is not None else None

    def _speech_reset(self) -> None:
        """Stop talking and forget any half sentence (new action, Esc, push-to-talk…)."""
        if self._speaker is not None:
            self._speaker.stop()
        self._splitter = SentenceSplitter()
        self._spoke_stream = False
        self._voice_language_set = False

    def _choose_voice(self, text: str) -> None:
        """Once per answer: detect its language (from enough text) and tell the speaker."""
        if self._voice_language_set or self._speaker is None or len(text) < MIN_CHARS_TO_DETECT:
            return
        from tools.translate import detect_language

        detected = detect_language(text)
        self._speaker.set_language(detected[0] if detected else None)
        self._voice_language_set = True

    def _speak_token(self, text: str) -> None:
        """Streamed answer text: speak each sentence as soon as it is complete."""
        if self._voice_reply and self._speaker is not None:
            for sentence in self._splitter.feed(text):
                self._choose_voice(sentence)
                self._speaker.say(sentence)
            self._spoke_stream = True

    def _speak_final(self, text: str, copied: bool = False) -> None:
        """Answer finished: speak the rest (streamed) or the whole answer. Never step lines."""
        if not self._voice_reply or self._speaker is None:
            return
        if copied:
            sentences = [copy_phrase(text)]  # "Copied the translation, 14 lines" — not the text
        elif self._spoke_stream:
            # Skip a trailing half sentence the final (trimmed) answer dropped.
            sentences = [x for x in self._splitter.flush() if x in text]
        else:
            sentences = split_sentences(text)
        if not copied:
            self._choose_voice(text)
        for sentence in sentences:
            self._speaker.say(sentence)
        self._splitter = SentenceSplitter()
        self._spoke_stream = False
        self._voice_language_set = False

    # ----- hotkey / selection -----

    def on_hotkey(self) -> None:
        """Hotkey handler (main thread): capture and show the overlay when idle."""
        log.info("Hotkey pressed (%s) in state %s", self._hotkey_label, self._state.value)
        if self._state is not State.IDLE:
            log.info("Busy; hotkey ignored")
            return
        if self._services is None:
            return
        self._start_selection(self._services)

    def _start_selection(self, services: Services) -> None:
        if not services.has_permission():
            log.warning("Screen Recording permission missing")
            self.permission_missing.emit()
            return
        try:
            self._capture = services.take_capture()
        except Exception as exc:  # noqa: BLE001 - report, stay idle
            log.exception("Screen capture failed")
            self.problem.emit("BOX BOX: screenshot failed", str(exc))
            return
        self.transition(State.SELECTING)
        overlay = services.make_overlay(self._capture, self._mode)
        overlay.selected.connect(self._on_selected)
        overlay.cancelled.connect(self.cancel)
        if hasattr(overlay, "talk_pressed"):
            overlay.talk_pressed.connect(self.start_talk)
            overlay.talk_released.connect(self.stop_talk)
        self._overlay = overlay
        overlay.present()

    def _on_selected(self, selection: Any) -> None:
        services = self._services
        if self._state is not State.SELECTING or services is None or self._overlay is None:
            return
        self._mode = selection.mode
        self._overlay.lock_selection(selection)
        self.transition(State.CHOOSING)
        try:
            services.on_selection(self._capture, selection)
        except Exception:  # noqa: BLE001 - debug save / settings are not critical
            log.exception("Post-selection hook failed")
        session = services.make_session(self._capture, selection.rect)
        self._session = session
        self._start_task("ocr", session, lambda io: session.ocr_lines())
        chips = self._overlay.show_chips(ask_enabled=True)
        chips.chosen.connect(self.on_chip)

    # ----- chips -----

    def on_chip(self, chip: Chip) -> None:
        """Run a chip action in a worker and show its progress in the bubble."""
        session, overlay = self._session, self._overlay
        if session is None or overlay is None:
            return
        if chip is Chip.ASK:
            self._open_ask()
            return
        if chip not in ACTIONS:
            return
        if self._state not in (State.CHOOSING, State.ANSWERING):
            return
        if self._state is State.ANSWERING:
            self.transition(State.CHOOSING)
        self.transition(State.ACTING)
        self._speech_reset()
        log.info("Chip %s", chip.value)
        overlay.chip_panel.set_busy(True)
        bubble = self._bubble()
        bubble.clear_answer()
        bubble.set_step("")
        action = ACTIONS[chip]
        worker = self._start_task(chip.value, session, lambda io: action(session, io))
        worker.step.connect(lambda text: self._if_current(session, bubble.set_step, text))
        worker.token.connect(lambda text: self._if_current(session, self._on_token, text))
        worker.succeeded.connect(lambda outcome: self._if_current(session, self._on_outcome, outcome))
        worker.failed.connect(lambda msg: self._if_current(session, self._on_outcome,
                                                           ChipOutcome(f"Something went wrong: {msg}")))

    def _bubble(self) -> Any:
        """The bubble, created and wired once per session."""
        bubble = self._overlay.show_bubble()
        if self._wired_bubble is not bubble:
            bubble.offer_clicked.connect(self._on_offer)
            bubble.question_submitted.connect(self.ask)
            bubble.talk_pressed.connect(self.start_talk)
            bubble.talk_released.connect(self.stop_talk)
            services = self._services
            voice_on = services is not None and services.recorder is not None and services.mic_available()
            bubble.set_mic_available(voice_on, NO_MIC)
            bubble.set_voice_reply(self._voice_reply, self._speaker is not None)
            bubble.voice_toggled.connect(self._on_bubble_voice_toggled)
            self._wired_bubble = bubble
        return bubble

    def _on_bubble_voice_toggled(self, on: bool) -> None:
        self.set_voice_reply(on)
        self.voice_reply_changed.emit(on)

    # ----- voice (push-to-talk) -----

    def start_talk(self) -> None:
        """Space / mic pressed: start recording (opens Ask if needed)."""
        services = self._services
        if (services is None or services.recorder is None or self._session is None
                or self._state not in (State.CHOOSING, State.ANSWERING) or services.recorder.recording):
            return
        self._speech_reset()  # the mic must not hear our own voice
        bubble = self._bubble()
        bubble.show_input(focus=False)
        if not services.mic_available():
            bubble.set_step(NO_MIC)
            return
        if not services.speech_model_present():
            bubble.set_step("The speech model is needed once (about 145 MB).")
            self._offer_data = {}
            bubble.show_offer("speech_model", "Download speech model")
            return
        try:
            services.recorder.start()
        except Exception as exc:  # noqa: BLE001 - device busy / PortAudio errors
            log.exception("Could not start recording")
            bubble.set_step(f"Couldn't use the microphone: {exc}")
            return
        bubble.set_recording(True)
        bubble.set_step("Listening…")
        self._record_timer.start(int(MAX_RECORD_S * 1000))

    def stop_talk(self) -> None:
        """Space / mic released (or 30 s passed): transcribe in a worker."""
        services, session = self._services, self._session
        if services is None or services.recorder is None or not services.recorder.recording:
            return
        self._record_timer.stop()
        audio = services.recorder.stop()
        bubble = self._bubble()
        bubble.set_recording(False)
        if session is None:
            return
        bubble.set_step("Transcribing…")
        transcriber = services.transcriber
        worker = self._start_task("transcribe", session,
                                  lambda io: transcriber.transcribe(audio, session.should_stop))
        worker.succeeded.connect(lambda heard: self._if_current(session, self._on_heard, heard))
        worker.failed.connect(lambda msg: self._if_current(session, self._on_heard,
                                                           Heard(problem=f"Transcription failed: {msg}")))

    def _on_heard(self, heard: Heard) -> None:
        bubble = self._bubble()
        if heard.problem:
            bubble.set_step(heard.problem)
            bubble.input.setFocus()
            return
        bubble.set_question(heard.text)
        bubble.set_step("Edit if needed, then press Enter")

    def _download_speech_model(self) -> None:
        services, session = self._services, self._session
        if services is None or session is None or services.download_speech_model is None:
            return
        bubble = self._bubble()
        bubble.set_progress(0)
        bubble.set_step("Downloading the speech model…")
        worker = self._start_task("speech-model", session, services.download_speech_model)
        worker.progress.connect(lambda pct: self._if_current(session, bubble.set_progress, pct))
        worker.succeeded.connect(lambda _m: self._if_current(session, self._after_speech_model))
        worker.failed.connect(lambda msg: self._if_current(session, self._speech_model_failed, msg))

    def _after_speech_model(self) -> None:
        bubble = self._bubble()
        bubble.set_progress(None)
        bubble.set_step("Speech model ready — hold Space or the mic to talk")

    def _speech_model_failed(self, msg: str) -> None:
        bubble = self._bubble()
        bubble.set_progress(None)
        bubble.set_step(f"Download failed: {msg}")
        bubble.show_offer("speech_model", "Retry download")

    # ----- Ask / agent -----

    def _open_ask(self) -> None:
        """Ask chip: open the bubble with the question box focused."""
        if self._state not in (State.CHOOSING, State.ANSWERING):
            return
        bubble = self._bubble()
        if not bubble.text:
            bubble.set_step("Ask anything about this area")
        bubble.show_input()

    def ask(self, question: str) -> None:
        """Run the agent on a typed question (first question or follow-up)."""
        session, overlay = self._session, self._overlay
        question = question.strip()
        if session is None or overlay is None or not question:
            return
        if self._state not in (State.CHOOSING, State.ANSWERING):
            return
        if self._state is State.ANSWERING:
            self.transition(State.CHOOSING)
        log.info("Ask: %s", question[:80])
        self._speech_reset()
        bubble = self._bubble()
        bubble.clear_answer()
        bubble.show_input("Ask a follow-up…", focus=False)
        bubble.set_input_enabled(False)
        overlay.chip_panel.set_busy(True)
        provider = session.engines.llm
        worker = self._start_task("agent", session, lambda io: Agent(provider, session).run(question, io))
        worker.phase.connect(lambda name: self._if_current(session, self._apply_phase, name))
        worker.step.connect(lambda text: self._if_current(session, bubble.set_step, text))
        worker.token.connect(lambda text: self._if_current(session, self._agent_token, text))
        worker.cleared.connect(lambda: self._if_current(session, self._agent_cleared))
        worker.succeeded.connect(lambda result: self._if_current(session, self._on_agent_done, result))
        worker.failed.connect(lambda msg: self._if_current(session, self._on_agent_done,
                                                           AgentResult(f"Something went wrong: {msg}")))

    def _agent_token(self, text: str) -> None:
        self._overlay.bubble.append_text(text)
        self._speak_token(text)

    def _agent_cleared(self) -> None:
        self._overlay.bubble.set_text("")
        self._speech_reset()

    def _apply_phase(self, name: str) -> None:
        """Follow the agent's phase where the state machine allows it."""
        dst = State[name]
        if dst is not self._state and can_transition(self._state, dst) and dst is not State.IDLE:
            self.transition(dst)

    def _on_agent_done(self, result: AgentResult) -> None:
        self._apply_phase("ANSWERING")
        bubble = self._overlay.bubble
        if bubble.step_is_ongoing:
            bubble.set_step("")
        bubble.set_text(result.text)
        bubble.set_payload(result.text)
        bubble.set_input_enabled(True)
        if is_setup_error(result.text):
            self.problem.emit("BOX BOX: setup needed", result.text)
        self._speak_final(result.text, copied=result.copied)
        self._overlay.chip_panel.set_busy(False)

    def _on_token(self, text: str) -> None:
        if self._state is State.ACTING:
            self.transition(State.ANSWERING)
        self._overlay.bubble.append_text(text)
        self._speak_token(text)

    def _on_outcome(self, outcome: ChipOutcome) -> None:
        if self._state is State.ACTING:
            self.transition(State.ANSWERING)
        bubble = self._overlay.bubble
        bubble.set_progress(None)
        bubble.set_text(outcome.text)
        if is_setup_error(outcome.text):
            self.problem.emit("BOX BOX: setup needed", outcome.text)  # final text (streamed answers are trimmed to a full sentence)
        bubble.set_step(outcome.step)
        bubble.set_payload(outcome.payload)
        self._speak_final(outcome.text, copied=outcome.step == "Copied")
        if outcome.offer:
            key, label = outcome.offer
            self._offer_data = outcome.data
            bubble.show_offer(key, label)
        self._overlay.chip_panel.set_busy(False)
        bubble.set_input_enabled(True)

    def _on_offer(self, key: str) -> None:
        if key == "describe":
            self.on_chip(Chip.DESCRIBE)
        elif key == "download":
            self._download_missing(self._offer_data.get("missing", []))
        elif key == "speech_model":
            self._download_speech_model()

    def _download_missing(self, pairs: list[list[str]]) -> None:
        session, services, overlay = self._session, self._services, self._overlay
        if session is None or services is None or not pairs or self._state is not State.ANSWERING:
            return
        self.transition(State.CHOOSING)
        self.transition(State.ACTING)
        bubble = overlay.bubble
        overlay.chip_panel.set_busy(True)

        def download(io: TaskIO) -> str:
            lines = []
            for source, target in pairs:
                io.step(f"Downloading language pack {source} → {target}…")
                lines.append(services.download_pack(source, target, io))
            services.after_download()
            return "\n".join(lines)

        worker = self._start_task("download", session, download)
        worker.step.connect(lambda text: self._if_current(session, bubble.set_step, text))
        worker.progress.connect(lambda pct: self._if_current(session, bubble.set_progress, pct))
        worker.succeeded.connect(lambda _msg: self._if_current(session, self._after_download))
        retry = ChipOutcome  # failed download: show the error and offer a retry of the same packs
        worker.failed.connect(lambda msg: self._if_current(session, self._on_outcome, retry(
            f"Download failed: {msg}", offer=("download", "Retry download"), data={"missing": pairs})))
        bubble.set_progress(0)

    def _after_download(self) -> None:
        self._overlay.bubble.set_progress(None)
        self.transition(State.ANSWERING)
        self._overlay.chip_panel.set_busy(False)
        self.on_chip(Chip.TRANSLATE)

    # ----- workers -----

    def _start_task(self, name: str, session: Session, fn: Callable[[TaskIO], Any]) -> TaskWorker:
        worker = TaskWorker(name, fn, session.should_stop, self)
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._forget(w))
        worker.start()
        return worker

    def _forget(self, worker: TaskWorker) -> None:
        self._workers.discard(worker)
        worker.deleteLater()

    def _if_current(self, session: Session, fn: Callable[..., None], *args: Any) -> None:
        """Only apply worker results that belong to the live session."""
        if session is self._session and not session.should_stop():
            fn(*args)

    def wait_for_workers(self, timeout_ms: int = 3000) -> None:
        """Block until background workers end (used on quit and in tests)."""
        for worker in list(self._workers):
            worker.wait(timeout_ms)

    # ----- cancel -----

    def cancel(self) -> None:
        """Esc / click outside: stop recording and workers, close the overlay, drop the session, go IDLE."""
        self._record_timer.stop()
        self._speech_reset()
        recorder = self._services.recorder if self._services is not None else None
        if recorder is not None and recorder.recording:
            recorder.stop()
        if self._session is not None:
            self._session.cancel()
        self._session = None
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.close()
        self._capture = None
        self._wired_bubble = None
        if self._state is not State.IDLE:
            self.transition(State.IDLE)
