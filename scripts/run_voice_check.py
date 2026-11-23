"""Check speech-to-text with the REAL Whisper model, without a microphone (macOS only).

    .venv/bin/python scripts/run_voice_check.py

Uses macOS `say` to speak test questions at 44.1 kHz (a typical mic rate), then runs the same
path the app uses: resample to 16 kHz -> judge_audio -> Transcriber (local files only).
Also checks silence -> "Didn't catch that" and all-zero audio -> mic blocked. Exit 1 on failure.
"""

from __future__ import annotations

import difflib
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import psutil  # noqa: E402

from voice_input import DIDNT_CATCH, MIC_BLOCKED, Transcriber, resample, whisper_model_present  # noqa: E402

QUESTIONS = [
    "Translate this text into French and copy it.",
    "What does this say?",
    "What is in this picture?",
    "Summarize this paragraph in one sentence.",
]
MIC_RATE = 44_100


def speak(text: str, folder: Path) -> np.ndarray:
    """Speech audio at MIC_RATE via `say` + `afconvert`."""
    aiff, wav = folder / "q.aiff", folder / "q.wav"
    subprocess.run(["say", "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{MIC_RATE}", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def main() -> int:
    if sys.platform != "darwin":
        print("This check uses macOS `say`; skip on other systems.")
        return 0
    if not whisper_model_present():
        print("Speech model not downloaded (start BOX BOX and hold Space once).")
        return 1
    failures: list[str] = []
    t = Transcriber()
    start = time.perf_counter()
    t.load()
    print(f"Whisper load: {time.perf_counter() - start:.1f} s")
    with tempfile.TemporaryDirectory() as tmp:
        for q in QUESTIONS:
            audio = resample(speak(q, Path(tmp)), MIC_RATE)
            start = time.perf_counter()
            heard = t.transcribe(audio)
            seconds = time.perf_counter() - start
            sim = difflib.SequenceMatcher(None, q.lower(), heard.text.lower()).ratio()
            ok = sim >= 0.9
            print(f"[{'PASS' if ok else 'FAIL'}] {audio.size / 16000:.1f} s audio -> {seconds:.2f} s  "
                  f"{heard.text or heard.problem!r} (similarity {sim:.2f})")
            if not ok:
                failures.append(q)
    for name, audio, expected in [("silence", np.full(32000, 1e-4, np.float32), DIDNT_CATCH),
                                  ("blocked mic", np.zeros(32000, np.float32), MIC_BLOCKED)]:
        got = t.transcribe(audio).problem
        print(f"[{'PASS' if got == expected else 'FAIL'}] {name} -> {got!r}")
        if got != expected:
            failures.append(name)
    print(f"Peak RAM: {psutil.Process().memory_info().rss / 2**20:.0f} MB")
    print("ALL PASSED" if not failures else f"FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
