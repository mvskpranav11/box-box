"""Measure spoken-reply timing with the REAL macOS speech synthesizer, silently (audio -> file).

    .venv/bin/python scripts/run_tts_check.py

Streams a typical answer at qwen2.5:3b's measured speed (~14 tokens/s) through the app's
SentenceSplitter; when the first sentence completes it is handed to the synthesizer, and we
measure when audio actually starts versus when the whole answer has finished streaming.
Also checks which backend the app would pick. macOS only. Exit 1 on failure.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tts import SentenceSplitter, make_backend  # noqa: E402

ANSWER = ("The car in the picture is a BMW M3. It has a red body, black wheels and a lowered stance. "
          "It is parked inside a garage with concrete walls.")
TOKENS_PER_S = 14.0
CHARS_PER_TOKEN = 4


def pump(seconds: float) -> None:
    from Foundation import NSDate, NSRunLoop

    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


def main() -> int:
    if sys.platform != "darwin":
        print("macOS only; skip.")
        return 0
    from AppKit import NSSpeechSynthesizer
    from Foundation import NSURL

    backend = make_backend()
    print(f"Backend the app uses: {type(backend).__name__}")
    synth = NSSpeechSynthesizer.alloc().initWithVoice_(None)
    synth.startSpeakingString_toURL_("Warm up.", NSURL.fileURLWithPath_(os.path.join(tempfile.gettempdir(), "bb_warm.aiff")))
    while synth.isSpeaking():  # one-time voice load (~0.7 s), done at app start in practice
        pump(0.01)

    out = Path(tempfile.gettempdir()) / "bb_tts_check.aiff"
    out.unlink(missing_ok=True)
    splitter = SentenceSplitter()
    chunks = [ANSWER[i:i + CHARS_PER_TOKEN] for i in range(0, len(ANSWER), CHARS_PER_TOKEN)]
    start = time.perf_counter()
    first_sentence_at = audio_at = None
    for chunk in chunks:
        pump(1 / TOKENS_PER_S)  # the model producing the next token
        sentences = splitter.feed(chunk)
        if sentences and first_sentence_at is None:
            first_sentence_at = time.perf_counter() - start
            synth.startSpeakingString_toURL_(sentences[0], NSURL.fileURLWithPath_(str(out)))
        if first_sentence_at is not None and audio_at is None and out.exists() and out.stat().st_size > 4096:
            audio_at = time.perf_counter() - start
    stream_done_at = time.perf_counter() - start
    while audio_at is None and time.perf_counter() - start < 10:
        pump(0.005)
        if out.exists() and out.stat().st_size > 4096:
            audio_at = time.perf_counter() - start
    out.unlink(missing_ok=True)
    print(f"First sentence complete at {first_sentence_at:.2f} s")
    print(f"Speech audio started at   {audio_at:.2f} s  (+{(audio_at - first_sentence_at) * 1000:.0f} ms)")
    print(f"Whole answer streamed at  {stream_done_at:.2f} s")
    ok = backend is not None and audio_at is not None and audio_at < stream_done_at
    print("PASS: speech starts within the first sentence, before the answer finishes"
          if ok else "FAIL: speech did not start before the answer finished")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
