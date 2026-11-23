"""Spoken reply: split streamed answers into sentences and speak them one by one.

`Speaker` (Qt main thread) keeps a sentence queue and drives a backend with a short QTimer, so
nothing blocks the UI and `stop()` empties the queue and cuts the current sentence at once.

Backends (chosen per OS behind one interface; Piper can be added later):
- macOS: `NSSpeechSynthesizer` in-process (pyobjc-framework-Cocoa, already installed): ~20 ms per
  sentence after a one-time ~0.7 s voice load. pyttsx3 was unusable here (silent from a worker
  thread, blocks the UI on the main thread); `say` costs ~1.1 s per sentence, so it is only the
  fallback.
- Windows / Linux: pyttsx3 in its own worker thread (SAPI5 / espeak work there).
"""

from __future__ import annotations

import logging
import queue
import re
import subprocess
import sys
import threading
import unicodedata
from collections.abc import Callable
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger(__name__)

POLL_MS = 40
ABBREVIATIONS = {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "st", "no", "approx", "u.s", "u.k", "a.m", "p.m"}
_END = re.compile(r"([.!?…]+)[\"')\]]*\s+|\n+")


# ---------- pure text helpers ----------

def _ends_with_abbreviation(text: str) -> bool:
    word = text.rstrip(".").split()[-1].lower() if text.strip() else ""
    return word in ABBREVIATIONS or (len(word) == 1 and word.isalpha())  # "J. Smith"


class SentenceSplitter:
    """Feed streamed text; get back sentences as soon as they are complete."""

    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, text: str) -> list[str]:
        self._buffer += text
        sentences: list[str] = []
        start = 0
        for match in _END.finditer(self._buffer):
            candidate = self._buffer[start:match.end()].strip()
            if match.group(1) and match.group(1) == "." and _ends_with_abbreviation(candidate):
                continue  # "e.g. this" is not the end of a sentence
            if candidate:
                sentences.append(candidate)
            start = match.end()
        self._buffer = self._buffer[start:]
        return sentences

    def flush(self) -> list[str]:
        rest, self._buffer = self._buffer.strip(), ""
        return [rest] if rest else []


def split_sentences(text: str) -> list[str]:
    """All sentences of a finished text."""
    splitter = SentenceSplitter()
    return splitter.feed(text) + splitter.flush()


def clean_for_speech(text: str) -> str:
    """Drop markdown, list markers, links and emoji so they are not read aloud."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [label](url) -> label
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"^\s*(#{1,6}|[-*•]|\d+[.)])\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`~]+", "", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("So", "Cs", "Co"))
    text = " ".join(text.split())
    return text if any(ch.isalnum() for ch in text) else ""


def copy_phrase(summary: str) -> str:
    """'Copied the translation (14 lines)\\npreview' -> 'Copied the translation, 14 lines'."""
    first = summary.splitlines()[0] if summary else ""
    return re.sub(r"\s*\((\d+ lines?)\)", r", \1", first).strip()


# ---------- backends ----------

class SpeechBackend(Protocol):
    def start(self, sentence: str) -> None: ...
    def is_speaking(self) -> bool: ...
    def stop(self) -> None: ...


class NSSpeechBackend:
    """macOS system voice in-process. Must be used on the main thread (Qt runs the Cocoa loop)."""

    def __init__(self) -> None:
        from AppKit import NSSpeechSynthesizer

        self._synth = NSSpeechSynthesizer.alloc().initWithVoice_(None)
        if self._synth is None:
            raise RuntimeError("NSSpeechSynthesizer unavailable")

    def start(self, sentence: str) -> None:
        if not self._synth.startSpeakingString_(sentence):
            raise RuntimeError("speech did not start")

    def is_speaking(self) -> bool:
        return bool(self._synth.isSpeaking())

    def stop(self) -> None:
        self._synth.stopSpeakingAtBoundary_(0)  # NSSpeechImmediateBoundary


class SayBackend:
    """macOS fallback: one `say` process per sentence (instant stop, ~1 s start)."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self, sentence: str) -> None:
        self._proc = subprocess.Popen(["say", sentence], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def is_speaking(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        if self.is_speaking():
            self._proc.terminate()  # type: ignore[union-attr]


class Pyttsx3Backend:
    """Windows/Linux: pyttsx3 in its own thread (runAndWait blocks there, not the UI)."""

    def __init__(self, engine_factory: Callable[[], Any] | None = None) -> None:
        self._factory = engine_factory
        self._jobs: queue.Queue[str | None] = queue.Queue()
        self._speaking = threading.Event()
        self._engine: Any = None
        self._ready = threading.Event()
        threading.Thread(target=self._run, name="tts", daemon=True).start()
        self._ready.wait(10)

    def _run(self) -> None:
        if self._factory is not None:
            self._engine = self._factory()
        else:
            import pyttsx3

            self._engine = pyttsx3.init()
        self._ready.set()
        while True:
            sentence = self._jobs.get()
            if sentence is None:
                return
            self._speaking.set()
            try:
                self._engine.say(sentence)
                self._engine.runAndWait()
            except Exception:  # noqa: BLE001
                log.exception("pyttsx3 failed")
            finally:
                self._speaking.clear()

    def start(self, sentence: str) -> None:
        self._speaking.set()
        self._jobs.put(sentence)

    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def stop(self) -> None:
        if self._engine is not None:
            self._engine.stop()


def make_backend() -> SpeechBackend | None:
    """The best backend for this OS, or None if speech is unavailable."""
    candidates: list[Callable[[], SpeechBackend]]
    if sys.platform == "darwin":
        candidates = [NSSpeechBackend, SayBackend]
    else:
        candidates = [Pyttsx3Backend]
    for factory in candidates:
        try:
            backend = factory()
            log.info("Speech backend: %s", type(backend).__name__)
            return backend
        except Exception:  # noqa: BLE001
            log.warning("Speech backend %s unavailable", factory.__name__, exc_info=True)
    return None


# ---------- the queue ----------

class Speaker(QObject):
    """Speaks queued sentences in order on the main thread. stop() is immediate."""

    def __init__(self, backend_factory: Callable[[], SpeechBackend | None] = make_backend,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._factory = backend_factory
        self._backend: SpeechBackend | None = None
        self._loaded = False
        self._queue: list[str] = []
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._pump)
        self.spoken: list[str] = []  # sentences handed to the backend (for tests / logs)

    @property
    def available(self) -> bool:
        return self._get_backend() is not None

    @property
    def busy(self) -> bool:
        backend = self._backend
        return bool(self._queue) or (backend is not None and backend.is_speaking())

    def _get_backend(self) -> SpeechBackend | None:
        if not self._loaded:
            self._loaded = True
            self._backend = self._factory()
        return self._backend

    def say(self, text: str) -> None:
        """Queue one sentence (cleaned; nothing queued if it has no words)."""
        sentence = clean_for_speech(text)
        if not sentence or self._get_backend() is None:
            return
        self._queue.append(sentence)
        self._pump()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        """Drop everything queued and cut the current sentence."""
        self._queue.clear()
        self._timer.stop()
        if self._backend is not None and self._backend.is_speaking():
            self._backend.stop()
            log.info("Speech stopped")

    def _pump(self) -> None:
        backend = self._backend
        if backend is None or backend.is_speaking():
            return
        if not self._queue:
            self._timer.stop()
            return
        sentence = self._queue.pop(0)
        try:
            backend.start(sentence)
            self.spoken.append(sentence)
        except Exception:  # noqa: BLE001 - never let speech break the app
            log.exception("Speaking failed")
            self._queue.clear()
