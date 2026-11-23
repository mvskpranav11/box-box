"""Run every chip on the 5 sample screenshots with the REAL engines (RapidOCR, Argos, moondream).

    .venv/bin/python scripts/run_samples.py

Needs Ollama running with moondream, and the es->en and fr->en Argos packs. Prints results,
pass/fail per check, time per action and peak RAM. The clipboard is captured in memory
(the real clipboard is not touched). Exit code 1 if any check fails.
"""

from __future__ import annotations

import difflib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

from capture import Capture, Rect  # noqa: E402
from chips import copy_text_action, describe_action, translate_action  # noqa: E402
from config import Settings  # noqa: E402
from tools.base import Engines, Session  # noqa: E402
from tools.describe_image import OllamaVision  # noqa: E402
from tools.read_text import NO_TEXT, OcrEngine  # noqa: E402
from tools.translate import ArgosTranslator  # noqa: E402

SIMILARITY_PASS = 0.9


class PrintIO:
    """Collects step lines / tokens like the bubble would."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.tokens: list[str] = []

    def step(self, text: str) -> None:
        self.steps.append(text)

    def token(self, text: str) -> None:
        self.tokens.append(text)

    def progress(self, _pct: int) -> None:
        pass

    @staticmethod
    def should_stop() -> bool:
        return False


class Peak:
    def __init__(self) -> None:
        self.proc, self.mb = psutil.Process(), 0.0

    def sample(self) -> None:
        self.mb = max(self.mb, self.proc.memory_info().rss / 2**20)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, " ".join(a.split()), " ".join(b.split())).ratio()


def ollama_model_gb() -> str:
    try:
        import ollama

        models = ollama.Client(timeout=5).ps().models
        return ", ".join(f"{m.model} {m.size / 2**30:.1f} GB" for m in models) or "none loaded"
    except Exception as exc:  # noqa: BLE001
        return f"unknown ({exc})"


def main() -> int:
    meta = json.loads((ROOT / "samples" / "samples.json").read_text(encoding="utf-8"))
    scale, (lw, lh) = meta["scale"], meta["logical_size"]
    engines = Engines(OcrEngine(), ArgosTranslator(), OllamaVision(Settings().vision_model))
    peak = Peak()
    t = time.perf_counter()
    engines.ocr.load()
    print(f"OCR engine load: {time.perf_counter() - t:.1f} s")
    failures: list[str] = []
    rows: list[tuple[str, str, float, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        print(f"    [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        if not ok:
            failures.append(f"{sample['file']}: {name}")

    for sample in meta["samples"]:
        image = Image.open(ROOT / "samples" / sample["file"]).convert("RGB")
        rect = Rect(*sample["rect"]) if sample["rect"] else None
        cap = Capture(image, Rect(0, 0, lw, lh), scale, datetime.now())
        clipboard: list[str] = []
        session = Session(cap, rect, Settings(), engines, clipboard.append)
        print(f"\n=== {sample['file']}  ({'box ' + str(sample['rect']) if rect else 'full screen'})")

        for label, action in (("Copy text", copy_text_action), ("Translate", translate_action),
                              ("Describe", describe_action)):
            io = PrintIO()
            start = time.perf_counter()
            outcome = action(session, io)
            seconds = time.perf_counter() - start
            peak.sample()
            shown = outcome.text.replace("\n", " | ")
            print(f"  {label} ({seconds:.2f} s) steps={io.steps}\n    -> {shown[:160]}")
            rows.append((sample["file"], label, seconds, outcome.step))
            if label == "Copy text":
                if sample["text"]:
                    got = clipboard[-1] if clipboard else ""
                    sim = similarity(got, sample["text"])
                    check("clipboard has only the boxed text", sim >= SIMILARITY_PASS,
                          f"similarity {sim:.2f}")
                    check("one clipboard write", len(clipboard) == 1, f"{len(clipboard)} writes")
                else:
                    check("no text found + Describe offered",
                          outcome.text == NO_TEXT and outcome.offer is not None and not clipboard,
                          outcome.text)
            elif label == "Translate":
                if sample["language"]:
                    got = outcome.data.get("source")
                    check("source language detected", got == sample["language"],
                          f"expected {sample['language']}, got {got} "
                          f"(p={outcome.data.get('confidence')})")
                    check("translation produced", bool(outcome.payload), outcome.step or outcome.text[:60])
                else:
                    check("no text found", outcome.text == NO_TEXT, outcome.text)
            else:
                check("description produced", bool(outcome.payload) and "".join(io.tokens).strip() != "",
                      f"{len(outcome.payload)} chars streamed")
                keywords = sample.get("describe_keywords")
                if keywords:
                    hit = [k for k in keywords if k in outcome.payload.lower()]
                    check("description mentions the picture", bool(hit), f"matched {hit}")

    print("\n=== Timing (seconds)")
    for file, label, seconds, _step in rows:
        print(f"  {file:26s} {label:10s} {seconds:6.2f}")
    print(f"\nPeak app RAM: {peak.mb:.0f} MB   Ollama: {ollama_model_gb()}")
    print(f"\n{'ALL CHECKS PASSED' if not failures else 'FAILED: ' + '; '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
