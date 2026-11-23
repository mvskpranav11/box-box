"""Voice input: push-to-talk recording (sounddevice) and offline transcription (faster-whisper).

- `Recorder` captures mono audio at the device's own rate (the audio callback only appends
  samples) and stops by itself after MAX_RECORD_S. `stop()` returns 16 kHz float32 audio.
- `Transcriber` wraps faster-whisper base int8 on CPU, loaded once with local files only
  (never touches the network at runtime).
- Pure helpers (unit-tested): resampling, silence / blocked-mic detection, transcript cleanup.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from config import app_dir

log = logging.getLogger(__name__)

WHISPER_RATE = 16_000
MAX_RECORD_S = 30.0
MIN_SPEECH_S = 0.3  # shorter than this is treated as "nothing said"
SILENCE_RMS = 0.003  # below this the recording is effectively silent
WHISPER_MODEL = "base"
WHISPER_COMPUTE = "int8"

DIDNT_CATCH = "Didn't catch that"
MIC_BLOCKED = ("Microphone access is blocked. Open System Settings > Privacy & Security > "
               "Microphone, turn on the app you launched BOX BOX from (e.g. Terminal), then restart BOX BOX.")
NO_MIC = "No microphone found — type your question instead"


def whisper_model_dir() -> Path:
    """Where the Whisper model lives (~/.box_box/models/whisper-base)."""
    return app_dir() / "models" / f"whisper-{WHISPER_MODEL}"


def whisper_model_present(path: Path | None = None) -> bool:
    """True if the converted model files are on disk."""
    path = path or whisper_model_dir()
    return (path / "model.bin").is_file() and (path / "config.json").is_file()


# ---------- pure helpers ----------

def resample(audio: np.ndarray, src_rate: int, dst_rate: int = WHISPER_RATE) -> np.ndarray:
    """Linear-interpolation resample of mono float32 audio (good enough for speech)."""
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if src_rate == dst_rate or audio.size == 0:
        return audio
    duration = audio.size / src_rate
    n_out = max(1, int(round(duration * dst_rate)))
    src_t = np.arange(audio.size) / src_rate
    dst_t = np.arange(n_out) / dst_rate
    return np.interp(dst_t, src_t, audio).astype(np.float32)


def rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0


def is_all_zero(audio: np.ndarray) -> bool:
    """macOS feeds exact zeros when microphone access is denied."""
    return audio.size > 0 and not np.any(audio)


def is_too_quiet_or_short(audio: np.ndarray, rate: int = WHISPER_RATE) -> bool:
    return audio.size < MIN_SPEECH_S * rate or rms(audio) < SILENCE_RMS


def clean_transcript(segments: list[str]) -> str:
    """Join segment texts, collapse whitespace; '' if nothing useful."""
    text = " ".join(s.strip() for s in segments if s and s.strip())
    text = " ".join(text.split())
    return "" if not any(ch.isalnum() for ch in text) else text


@dataclass(frozen=True)
class Heard:
    """Result of one push-to-talk: text (maybe empty) or a problem message."""

    text: str = ""
    problem: str = ""


def judge_audio(audio: np.ndarray) -> str:
    """'' if the audio is worth transcribing, else the message to show."""
    if is_all_zero(audio):
        return MIC_BLOCKED
    if is_too_quiet_or_short(audio):
        return DIDNT_CATCH
    return ""


# ---------- recording ----------

def has_microphone() -> bool:
    """True if an input device exists."""
    try:
        import sounddevice as sd

        sd.query_devices(kind="input")
        return True
    except Exception:  # noqa: BLE001 - PortAudio errors, no device
        return False


class Recorder:
    """Push-to-talk recorder. start() on press, stop() on release (returns 16 kHz audio)."""

    def __init__(self, stream_factory: Callable[..., Any] | None = None) -> None:
        self._stream_factory = stream_factory
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stream: Any = None
        self._rate = WHISPER_RATE
        self._started = 0.0

    @property
    def recording(self) -> bool:
        return self._stream is not None

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._started if self.recording else 0.0

    def start(self) -> None:
        """Open the default input and start collecting audio. Raises if no microphone."""
        if self.recording:
            return
        import sounddevice as sd

        factory = self._stream_factory or sd.InputStream
        self._rate = int(sd.query_devices(kind="input")["default_samplerate"]) if self._stream_factory is None else WHISPER_RATE
        with self._lock:
            self._chunks = []
        self._stream = factory(samplerate=self._rate, channels=1, dtype="float32", callback=self._on_audio)
        self._stream.start()
        self._started = time.monotonic()
        log.info("Recording started (%d Hz)", self._rate)

    def _on_audio(self, indata: Any, frames: int, time_info: Any, status: Any) -> None:
        """Audio thread: just store a copy of the samples (cap at MAX_RECORD_S)."""
        with self._lock:
            if sum(c.size for c in self._chunks) < MAX_RECORD_S * self._rate:
                self._chunks.append(np.array(indata, dtype=np.float32).reshape(-1))

    def stop(self) -> np.ndarray:
        """Stop and return the recording as 16 kHz mono float32 (empty if never started)."""
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                log.warning("Closing the audio stream failed", exc_info=True)
        with self._lock:
            audio = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.float32)
            self._chunks = []
        log.info("Recording stopped: %.1f s", audio.size / self._rate if self._rate else 0)
        return resample(audio, self._rate)


# ---------- transcription ----------

class Transcriber:
    """faster-whisper base int8 on CPU; loaded once (startup worker), thread-safe."""

    def __init__(self, model_dir: Path | None = None, model_factory: Callable[[], Any] | None = None) -> None:
        self._model_dir = model_dir or whisper_model_dir()
        self._model_factory = model_factory
        self._model: Any = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            start = time.perf_counter()
            if self._model_factory is not None:
                self._model = self._model_factory()
            else:
                if not whisper_model_present(self._model_dir):
                    raise FileNotFoundError("The speech model is not downloaded yet (Check setup).")
                from faster_whisper import WhisperModel

                self._model = WhisperModel(str(self._model_dir), device="cpu",
                                           compute_type=WHISPER_COMPUTE, local_files_only=True)
            log.info("Whisper loaded in %.1f s", time.perf_counter() - start)

    def transcribe(self, audio: np.ndarray, should_stop: Callable[[], bool] = lambda: False) -> Heard:
        """Speech -> text. Empty / silent / blocked audio gives a Heard with a problem."""
        problem = judge_audio(audio)
        if problem:
            return Heard(problem=problem)
        self.load()
        start = time.perf_counter()
        with self._lock:
            segments, info = self._model.transcribe(audio, beam_size=1, vad_filter=True)
            texts = []
            for seg in segments:  # generator: decoding happens while iterating
                if should_stop():
                    return Heard()
                texts.append(seg.text)
        text = clean_transcript(texts)
        log.info("Transcribed %.1f s of audio in %.1f s (%s): %d chars", audio.size / WHISPER_RATE,
                 time.perf_counter() - start, getattr(info, "language", "?"), len(text))
        return Heard(text=text) if text else Heard(problem=DIDNT_CATCH)
