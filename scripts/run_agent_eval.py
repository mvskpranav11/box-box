"""Run the agent with the REAL models (RapidOCR, Argos, qwen2.5:3b, moondream) on the samples.

    .venv/bin/python scripts/run_agent_eval.py

Needs Ollama with qwen2.5:3b + moondream, and the es->en Argos pack. Prints tools used, the
answer, pass/fail and time per question. Clipboard is captured in memory. Exit 1 on failure.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

from agent import Agent  # noqa: E402
from capture import Capture, Rect  # noqa: E402
from config import Settings  # noqa: E402
from llm import OllamaProvider  # noqa: E402
from tools.base import Engines, Session  # noqa: E402
from tools.describe_image import OllamaVision  # noqa: E402
from tools.read_text import OcrEngine  # noqa: E402
from tools.translate import ArgosTranslator  # noqa: E402

# (sample file, question(s), expected tools, extra check name)
CASES = [
    ("2_spanish_text.png", ["translate this and copy it"], ["translate", "copy_to_clipboard"], "copied_english"),
    ("1_english_paragraph.png", ["what does this say?"], [], "mentions_library"),
    ("5_picture_no_text.png", ["what is in this picture?"], ["describe_image"], "mentions_house"),
    ("3_french_menu.png", ["what is the cheapest dish?"], [], "quality:mentions_cheapest"),
    ("1_english_paragraph.png", ["summarize this"], [], None),
    ("2_spanish_text.png", ["copy the text"], ["copy_to_clipboard"], "copied_spanish"),
    ("2_spanish_text.png", ["what does this say?", "translate it"], ["translate"], None),
    ("6_french_long_paragraph.png", ["translate and copy"], ["translate", "copy_to_clipboard"], "copied_long_english"),
]
if (ROOT / "samples" / "car.png").exists():  # local only (not in git): your own car screenshot
    CASES.append(("car.png", ["which model car is in the picture?"], ["describe_image"], "mentions_bmw"))
MAX_SECONDS = {"6_french_long_paragraph.png": 30.0}  # was ~90 s when the model wrote the text into tool args


class IO:
    def __init__(self) -> None:
        self.steps: list[str] = []

    def step(self, t: str) -> None:
        if t:
            self.steps.append(t)

    def token(self, _t: str) -> None: ...
    def phase(self, _p: str) -> None: ...
    def clear(self) -> None: ...
    def progress(self, _p: int) -> None: ...


def check_extra(name: str | None, answer: str, copied: list[str]) -> tuple[bool, str]:
    low = answer.lower()
    if name is None:
        return True, ""
    if name == "copied_english":
        ok = bool(copied) and "train" in copied[-1].lower() and "tren" not in copied[-1].lower()
        return ok, f"clipboard={copied[-1][:60]!r}" if copied else "nothing copied"
    if name == "copied_long_english":
        ok = bool(copied) and "childhood" in copied[-1].lower() and len(copied[-1]) > 400
        return ok, f"clipboard={len(copied[-1])} chars, starts {copied[-1][:50]!r}" if copied else "nothing copied"
    if name == "copied_spanish":
        ok = bool(copied) and "tren" in copied[-1].lower()
        return ok, f"clipboard={copied[-1][:60]!r}" if copied else "nothing copied"
    if name == "mentions_library":
        return "librar" in low, ""
    if name == "mentions_bmw":
        return "bmw" in low, ""
    if name == "mentions_house":
        return any(w in low for w in ("house", "home", "building", "barn", "cottage")), ""
    if name == "mentions_cheapest":
        return any(w in low for w in ("tarte", "apple", "6")), ""
    return False, f"unknown check {name}"


def main() -> int:
    meta = json.loads((ROOT / "samples" / "samples.json").read_text(encoding="utf-8"))
    by_file = {s["file"]: s for s in meta["samples"]}
    scale, (lw, lh) = meta["scale"], meta["logical_size"]
    settings = Settings()
    engines = Engines(OcrEngine(), ArgosTranslator(), OllamaVision(Settings().vision_model), OllamaProvider(settings.agent_model))
    engines.ocr.load()
    proc, peak, failures = psutil.Process(), 0.0, []

    for file, questions, expected_tools, extra in CASES:
        image = Image.open(ROOT / "samples" / file).convert("RGB")
        if file in by_file:
            sample = by_file[file]
            rect = Rect(*sample["rect"]) if sample["rect"] else None
            cap = Capture(image, Rect(0, 0, lw, lh), scale, datetime.now())
        else:  # extra local image: treat as a full-screen capture at scale 1
            rect = None
            cap = Capture(image, Rect(0, 0, image.width, image.height), 1.0, datetime.now())
        copied: list[str] = []
        session = Session(cap, rect, settings, engines, copied.append)
        used: list[str] = []
        start = time.perf_counter()
        for q in questions:
            io = IO()
            result = Agent(engines.llm, session).run(q, io)
            used = result.tools_used
            answer, steps = result.text, io.steps
        seconds = time.perf_counter() - start
        peak = max(peak, proc.memory_info().rss / 2**20)
        tools_ok = used == expected_tools
        quality_only = bool(extra) and extra.startswith("quality:")
        extra_ok, detail = check_extra(extra.split(":", 1)[1] if quality_only else extra, answer, copied)
        if quality_only:
            detail = f"(answer quality, not pass/fail: {'correct' if extra_ok else 'WRONG'}) {detail}"
            extra_ok = True
        limit = MAX_SECONDS.get(file)
        if limit and seconds > limit:
            extra_ok, detail = False, f"{detail} TOO SLOW ({seconds:.1f} s > {limit:.0f} s)"
        ok = tools_ok and extra_ok
        if not ok:
            failures.append(f"{file}: {questions[-1]!r}")
        words = len(answer.split())
        print(f"\n[{'PASS' if ok else 'FAIL'}] {file}  Q: {' -> '.join(questions)}  ({seconds:.1f} s)")
        print(f"    tools: {used} (expected {expected_tools})  steps: {steps}")
        print(f"    answer ({words} words): {answer[:200]!r} {detail}")

    try:
        import ollama

        loaded = ", ".join(f"{m.model} {m.size / 2**30:.1f} GB" for m in ollama.Client(timeout=5).ps().models)
    except Exception:  # noqa: BLE001
        loaded = "unknown"
    print(f"\nPeak app RAM: {peak:.0f} MB   Ollama now: {loaded or 'none'}")
    print("ALL PASSED" if not failures else "FAILED: " + "; ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
