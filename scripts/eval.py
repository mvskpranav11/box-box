"""Run the BOX BOX eval set with the REAL engines and report accuracy, tools used and time.

    .venv/bin/python scripts/eval.py                    # all cases in eval/cases.json
    .venv/bin/python scripts/eval.py --actions copy,ask # only some actions
    .venv/bin/python scripts/eval.py --ids car          # cases whose id contains "car"

Needs Ollama (agent + vision model from your settings) and the Argos packs used by the cases
(es->en, fr->en). The clipboard is captured in memory. Writes eval/report.md. Exit 1 on failure.
Add your own screenshots: put the image in eval/ (or samples/) and add a case to eval/cases.json.
"""

from __future__ import annotations

import argparse
import difflib
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

from agent import Agent  # noqa: E402
from capture import Capture, Rect  # noqa: E402
from chips import ACTIONS, Chip  # noqa: E402
from config import load_settings  # noqa: E402
from llm import OllamaProvider  # noqa: E402
from tools.base import Engines, Session  # noqa: E402
from tools.describe_image import OllamaVision  # noqa: E402
from tools.read_text import NO_TEXT, OcrEngine  # noqa: E402
from tools.translate import ArgosTranslator  # noqa: E402

CHIPS = {"copy": Chip.COPY, "translate": Chip.TRANSLATE, "describe": Chip.DESCRIBE}
SIMILARITY_PASS = 0.9


class IO:
    """Collects step lines like the bubble would."""

    def __init__(self) -> None:
        self.steps: list[str] = []

    def step(self, text: str) -> None:
        if text:
            self.steps.append(text)

    def token(self, _t: str) -> None: ...
    def phase(self, _p: str) -> None: ...
    def clear(self) -> None: ...
    def progress(self, _p: int) -> None: ...

    @staticmethod
    def should_stop() -> bool:
        return False


@dataclass
class Outcome:
    case_id: str
    action: str
    passed: bool
    quality_only: bool
    seconds: float
    tools: list[str]
    answer: str
    notes: list[str] = field(default_factory=list)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, " ".join(a.split()).lower(), " ".join(b.split()).lower()).ratio()


def check(expect: dict[str, Any], answer: str, tools: list[str], data: dict[str, Any],
          clipboard: list[str], seconds: float) -> list[str]:
    """List of failed expectations (empty = pass). Pure: unit-testable."""
    fails: list[str] = []
    low, clip = answer.lower(), (clipboard[-1] if clipboard else "")
    if "tools" in expect and tools != expect["tools"]:
        fails.append(f"tools {tools} != {expect['tools']}")
    if "clipboard_similar" in expect:
        sim = similarity(clip, expect["clipboard_similar"])
        if sim < SIMILARITY_PASS:
            fails.append(f"clipboard similarity {sim:.2f}")
    if "clipboard_writes" in expect and len(clipboard) != expect["clipboard_writes"]:
        fails.append(f"{len(clipboard)} clipboard writes")
    if "clipboard_contains" in expect and expect["clipboard_contains"].lower() not in clip.lower():
        fails.append(f"clipboard lacks {expect['clipboard_contains']!r}")
    if "clipboard_lacks" in expect and expect["clipboard_lacks"].lower() in clip.lower():
        fails.append(f"clipboard has {expect['clipboard_lacks']!r}")
    if "language" in expect and data.get("source") != expect["language"]:
        fails.append(f"language {data.get('source')} != {expect['language']}")
    if expect.get("answer_not_empty") and not answer.strip():
        fails.append("empty answer")
    if expect.get("no_text") and (answer != NO_TEXT or clipboard):
        fails.append("expected 'No text found'")
    if "contains_any" in expect and not any(w.lower() in low for w in expect["contains_any"]):
        fails.append(f"answer mentions none of {expect['contains_any']}")
    if "max_seconds" in expect and seconds > expect["max_seconds"]:
        fails.append(f"too slow ({seconds:.1f} s > {expect['max_seconds']} s)")
    return fails


def make_session(case: dict[str, Any], defaults: dict[str, Any], engines: Engines, settings: Any,
                 clipboard: list[str]) -> Session:
    image = Image.open(ROOT / case["image"]).convert("RGB")
    scale = case.get("scale", defaults["scale"])
    screen = case.get("screen", defaults["screen"])
    if screen == "image":
        screen = [round(image.width / scale), round(image.height / scale)]
    cap = Capture(image, Rect(0, 0, *screen), scale, datetime.now())
    rect = Rect(*case["rect"]) if case.get("rect") else None
    return Session(cap, rect, settings, engines, clipboard.append)


def run_case(case: dict[str, Any], defaults: dict[str, Any], engines: Engines, settings: Any) -> Outcome:
    clipboard: list[str] = []
    session = make_session(case, defaults, engines, settings, clipboard)
    io = IO()
    start = time.perf_counter()
    data: dict[str, Any] = {}
    if case["action"] == "ask":
        tools: list[str] = []
        for question in case["questions"]:
            result = Agent(engines.llm, session).run(question, io)
            tools = result.tools_used  # tools of the last question
        answer = result.text
    else:
        outcome = ACTIONS[CHIPS[case["action"]]](session, io)
        answer, data = outcome.text, outcome.data
        tools = []
    seconds = time.perf_counter() - start
    fails = check(case.get("expect", {}), answer, tools, data, clipboard, seconds)
    quality = bool(case.get("quality_only"))
    return Outcome(case["id"], case["action"], not fails or quality, quality, seconds, tools,
                   answer, fails if fails else [])


def write_report(outcomes: list[Outcome], skipped: list[str], peak_mb: float, settings: Any, path: Path) -> str:
    scored = [o for o in outcomes if not o.quality_only]
    passed = sum(o.passed for o in scored)
    times = [o.seconds for o in outcomes] or [0.0]
    lines = [
        f"# BOX BOX eval — {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"Models: agent `{settings.agent_model}`, vision `{settings.vision_model}`",
        f"**Accuracy: {passed}/{len(scored)} passed** ({100 * passed / max(1, len(scored)):.0f}%)"
        + (f", {len(outcomes) - len(scored)} quality-only" if len(outcomes) != len(scored) else "")
        + (f", {len(skipped)} skipped ({', '.join(skipped)})" if skipped else ""),
        f"Time per request: median {statistics.median(times):.1f} s, max {max(times):.1f} s; "
        f"peak app RAM {peak_mb:.0f} MB",
        "",
        "| Case | Action | Result | Tools used | Time | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        result = "quality: " + ("ok" if not o.notes else "WRONG") if o.quality_only else ("PASS" if o.passed else "FAIL")
        notes = "; ".join(o.notes) or o.answer.replace("\n", " ")[:70].replace("|", "/")
        lines.append(f"| {o.case_id} | {o.action} | {result} | {', '.join(o.tools) or '—'} | {o.seconds:.1f} s | {notes} |")
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", default=str(ROOT / "eval" / "cases.json"))
    parser.add_argument("--actions", default="", help="comma list: copy,translate,describe,ask")
    parser.add_argument("--ids", default="", help="only cases whose id contains this text")
    args = parser.parse_args()
    doc = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    settings = load_settings()
    engines = Engines(OcrEngine(), ArgosTranslator(), OllamaVision(settings.vision_model),
                      OllamaProvider(settings.agent_model))
    engines.ocr.load()
    wanted = set(filter(None, args.actions.split(",")))
    proc, peak, outcomes, skipped = psutil.Process(), 0.0, [], []
    for case in doc["cases"]:
        if (wanted and case["action"] not in wanted) or (args.ids and args.ids not in case["id"]):
            continue
        if not (ROOT / case["image"]).exists():
            if case.get("optional"):
                skipped.append(case["id"])
                continue
            raise FileNotFoundError(case["image"])
        o = run_case(case, doc["defaults"], engines, settings)
        peak = max(peak, proc.memory_info().rss / 2**20)
        outcomes.append(o)
        tag = ("QUAL " + ("ok" if not o.notes else "WRONG")) if o.quality_only else ("PASS" if o.passed else "FAIL")
        print(f"[{tag}] {o.case_id:42s} {o.seconds:5.1f} s  tools={o.tools}  {('; '.join(o.notes) or o.answer[:60])!r}")
    report = write_report(outcomes, skipped, peak, settings, ROOT / "eval" / "report.md")
    print("\n" + "\n".join(report.splitlines()[2:5]))
    print(f"Report: {ROOT / 'eval' / 'report.md'}")
    return 0 if all(o.passed for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
