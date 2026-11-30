"""BOX BOX benchmark: OCR, translation, agent models, vision models and design ablations.

    .venv/bin/python scripts/benchmark.py                 # everything still missing (resumable)
    .venv/bin/python scripts/benchmark.py --suites ocr    # one suite
    .venv/bin/python scripts/benchmark.py --force         # re-run even if cached

Each (suite, variant) runs in its own process so memory numbers are not mixed; results go to
bench/results/<suite>__<variant>.json. Then run scripts/plot_benchmark.py for charts + tables.
Needs Ollama with qwen2.5:3b, qwen2.5:7b, qwen2.5vl:3b, moondream and Argos es/fr/de->en packs.
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BENCH = ROOT / "bench"
RESULTS = BENCH / "results"
SUITES: dict[str, list[str]] = {
    "ocr": ["default", "tuned"],
    "translate": ["argos"],
    "agent": ["qwen2.5:3b", "qwen2.5:7b"],
    "vision": ["qwen2.5vl:3b", "moondream"],
    "schema": ["short", "long"],
    "guards": ["on", "off"],
    "readtext": ["withheld", "offered"],
}
CLIP_PASS, ANSWER_PASS = 70.0, 50.0  # chrF thresholds


def is_translation_payload(clip: str, en_ref: str, source: str) -> bool:
    """The copied text is the whole translation: closer to the English reference than to the
    original, and not just a fragment (>= 60% of the reference length). Translation *quality* is
    scored separately (translate suite); this checks the payload only."""
    from scripts.bench_metrics import chrf

    return bool(clip) and chrf(clip, en_ref) > chrf(clip, source) and len(clip) >= 0.6 * len(en_ref)


# ---------- shared helpers (worker side) ----------

def load_cases() -> dict[str, Any]:
    return json.loads((BENCH / "cases.json").read_text(encoding="utf-8"))


def capture_for(case: dict[str, Any], scale: int) -> Any:
    from PIL import Image

    from capture import Capture, Rect

    image = Image.open(ROOT / case["image"]).convert("RGB")
    return Capture(image, Rect(0, 0, image.width // scale, image.height // scale), scale, datetime.now())


def rect_for(case: dict[str, Any]) -> Any:
    from capture import Rect

    return Rect(*case["rect"]) if case.get("rect") else None


class Meter:
    """Peak RSS of this process and system swap use."""

    def __init__(self) -> None:
        import psutil

        self.proc, self.peak = psutil.Process(), 0.0
        self.swap_start = psutil.swap_memory().used / 2**20

    def sample(self) -> None:
        self.peak = max(self.peak, self.proc.memory_info().rss / 2**20)

    def swap_now(self) -> float:
        import psutil

        return psutil.swap_memory().used / 2**20


def ollama_loaded() -> dict[str, float]:
    try:
        import ollama

        return {m.model: round(m.size / 2**30, 2) for m in ollama.Client(timeout=5).ps().models}
    except Exception:  # noqa: BLE001
        return {}


def unload_all() -> None:
    try:
        import ollama

        client = ollama.Client(timeout=30)
        for m in client.ps().models:
            client.generate(model=m.model, keep_alive=0)
    except Exception:  # noqa: BLE001
        pass


class IO:
    def step(self, _t: str) -> None: ...
    def token(self, _t: str) -> None: ...
    def phase(self, _p: str) -> None: ...
    def clear(self) -> None: ...
    def progress(self, _p: int) -> None: ...


def engines(agent_model: str = "qwen2.5:3b", vision_model: str = "qwen2.5vl:3b") -> Any:
    from llm import OllamaProvider
    from tools.base import Engines
    from tools.describe_image import OllamaVision
    from tools.read_text import OcrEngine
    from tools.translate import ArgosTranslator

    return Engines(OcrEngine(), ArgosTranslator(), OllamaVision(vision_model), OllamaProvider(agent_model))


# ---------- suites (each returns per-case rows) ----------

def suite_ocr(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    from scripts.bench_metrics import cer
    from tools import read_text
    from tools.read_text import OcrEngine, ocr_capture

    if variant == "default":
        read_text.OCR_PARAMS = {"Global.log_level": "warning"}  # library defaults
    engine = OcrEngine()
    start = time.perf_counter()
    engine.load()
    rows = [{"case": "_load", "seconds": time.perf_counter() - start}]
    for case in doc["cases"]:
        if case["kind"] == "scene":
            continue
        cap = capture_for(case, doc["scale"])
        times, text = [], ""
        for _ in range(2):
            t = time.perf_counter()
            text = "\n".join(ocr_capture(cap, rect_for(case), engine))
            times.append(time.perf_counter() - t)
        meter.sample()
        rows.append({"case": case["id"], "kind": case["kind"], "style": case["style"], "lang": case["lang"],
                     "cer": cer(text, case["text"]), "seconds": min(times), "output": text[:300]})
    return rows


def suite_translate(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    from scripts.bench_metrics import chrf
    from tools.translate import ArgosTranslator, detect_language

    tr = ArgosTranslator()
    rows = []
    for case in doc["cases"]:
        if case["kind"] != "paragraph" or case["lang"] == "en":
            continue
        detected = detect_language(case["text"])
        t = time.perf_counter()
        out = tr.translate(case["text"], case["lang"], "en")
        meter.sample()
        rows.append({"case": case["id"], "lang": case["lang"], "detected": detected[0] if detected else None,
                     "chrf": chrf(out, case["en_ref"]), "seconds": time.perf_counter() - t, "output": out[:300]})
    return rows


def run_agent(engs: Any, doc: dict[str, Any], case: dict[str, Any], question: str, options: Any) -> dict[str, Any]:
    from agent import Agent
    from config import Settings
    from tools.base import Session

    copied: list[str] = []
    session = Session(capture_for(case, doc["scale"]), rect_for(case), Settings(), engs, copied.append)
    session.ocr_lines()  # the app OCRs at selection time, before the question
    t = time.perf_counter()
    try:
        result = Agent(engs.llm, session, options=options).run(question, IO())
        text, used, error = result.text, result.tools_used, ""
    except Exception as exc:  # noqa: BLE001
        text, used, error = "", [], str(exc)
    return {"answer": text, "tools": used, "clipboard": copied, "seconds": time.perf_counter() - t, "error": error}


def score_agent(row: dict[str, Any], item: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    from scripts.bench_metrics import chrf, mentions_any

    check = item.get("check", {})
    ok = True
    if "chrf_ref" in check:
        row["answer_chrf"] = chrf(row["answer"], check["chrf_ref"])
        ok = ok and row["answer_chrf"] >= ANSWER_PASS
    if "clipboard_ref" in check:
        clip = row["clipboard"][-1] if row["clipboard"] else ""
        row["clipboard_chrf"] = chrf(clip, check["clipboard_ref"])
        if case.get("lang") not in (None, "en") and "translate" in item["tools"]:
            ok = ok and is_translation_payload(clip, check["clipboard_ref"], case["text"])
        else:
            ok = ok and row["clipboard_chrf"] >= CLIP_PASS
    if "any" in check:
        ok = ok and mentions_any(row["answer"], check["any"])
    row["tools_ok"] = row["tools"] == item["tools"]
    row["answer_ok"] = ok
    row["quality_only"] = bool(item.get("quality_only"))
    return row


def suite_agent(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    from agent import AgentOptions

    unload_all()
    engs = engines(agent_model=variant)
    engs.ocr.load()
    by_id = {c["id"]: c for c in doc["cases"]}
    rows = []
    for item in doc["agent"]:
        case = by_id[item["case"]]
        row = run_agent(engs, doc, case, item["q"], AgentOptions())
        rows.append({"case": case["id"], "q": item["q"], **score_agent(row, item, case),
                     "expected_tools": item["tools"], "ollama": ollama_loaded()})
        meter.sample()
    return rows


def suite_vision(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    import tools
    from config import Settings
    from scripts.bench_metrics import mentions_any
    from tools.base import Session, run_tool

    unload_all()
    engs = engines(vision_model=variant)
    items = [(c, v) for c in doc["cases"] for v in c.get("vision", [])]
    car = ROOT / "samples" / "car.png"
    if car.exists():  # local only (not in git)
        items.append(({"id": "car", "image": "samples/car.png", "rect": None, "_scale": 1},
                      {"q": "What make and model is this car?", "any": ["bmw"]}))
    rows = []
    for case, v in items:
        scale = case.get("_scale", doc["scale"])
        session = Session(capture_for(case, scale), rect_for(case), Settings(), engs, lambda _t: None)
        t = time.perf_counter()
        result = run_tool(tools.DESCRIBE_IMAGE, {"question": v["q"]}, session)
        rows.append({"case": case["id"], "q": v["q"], "answer": result.text[:300], "ok": result.ok and
                     mentions_any(result.text, v["any"]), "fallback": bool(result.data.get("fallback")),
                     "error": "" if result.ok else result.text, "seconds": time.perf_counter() - t,
                     "ollama": ollama_loaded()})
        meter.sample()
    return rows


def suite_schema(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    """Ablation: short-choice tool schemas (shipped) vs the tools' own long-text schemas."""
    from agent import AgentOptions
    from scripts.bench_metrics import chrf

    engs = engines()
    engs.ocr.load()
    by_id = {c["id"]: c for c in doc["cases"]}
    rows = []
    for case_id in doc["long_paragraphs"]:
        case = by_id[case_id]
        row = run_agent(engs, doc, case, "translate and copy", AgentOptions(short_schemas=variant == "short"))
        clip = row["clipboard"][-1] if row["clipboard"] else ""
        row["clipboard_chrf"] = chrf(clip, case["en_ref"])
        row["ok"] = is_translation_payload(clip, case["en_ref"], case["text"])
        rows.append({"case": case_id, **row})
        meter.sample()
    return rows


def suite_guards(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    """Ablation: code guards on (shipped) vs off — unrequested copies and wrong copy payloads."""
    from agent import AgentOptions
    from scripts.bench_metrics import chrf

    engs = engines()
    engs.ocr.load()
    options = AgentOptions(guards=variant == "on")
    para = [c for c in doc["cases"] if c["kind"] == "paragraph"]
    rows = []
    for case in [c for c in para if c["lang"] == "en"][:6]:
        for q in ("what does this say?", "summarize this"):
            row = run_agent(engs, doc, case, q, options)
            rows.append({"case": case["id"], "q": q, "type": "no_copy_requested",
                         "unrequested_copy": bool(row["clipboard"]), **row})
            meter.sample()
    for case in [c for c in para if c["lang"] != "en"][:6]:
        row = run_agent(engs, doc, case, "translate this and copy it", options)
        clip = row["clipboard"][-1] if row["clipboard"] else ""
        rows.append({"case": case["id"], "q": "translate this and copy it", "type": "translate_copy",
                     "clipboard_chrf": chrf(clip, case["en_ref"]),
                     "right_payload": is_translation_payload(clip, case["en_ref"], case["text"]),
                     **row})
        meter.sample()
    return rows


def suite_readtext(variant: str, doc: dict[str, Any], meter: Meter) -> list[dict[str, Any]]:
    """Ablation: read_text withheld when OCR text is in the prompt (shipped) vs offered."""
    from agent import AgentOptions

    engs = engines()
    engs.ocr.load()
    options = AgentOptions(offer_read_text=variant == "offered")
    rows = []
    for case in [c for c in doc["cases"] if c["kind"] == "paragraph" and c["lang"] == "en"][:10]:
        row = run_agent(engs, doc, case, "what does this say?", options)
        rows.append({"case": case["id"], "no_tools": row["tools"] == [], **row})
        meter.sample()
    return rows


SUITE_FUNCS = {"ocr": suite_ocr, "translate": suite_translate, "agent": suite_agent, "vision": suite_vision,
               "schema": suite_schema, "guards": suite_guards, "readtext": suite_readtext}


def environment() -> dict[str, Any]:
    import psutil

    try:
        chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    except Exception:  # noqa: BLE001
        chip = platform.processor()
    try:
        ollama_v = subprocess.run(["ollama", "--version"], capture_output=True, text=True).stdout.strip().split()[-1]
    except Exception:  # noqa: BLE001
        ollama_v = "?"
    return {"date": datetime.now().isoformat(timespec="minutes"), "os": f"{platform.system()} {platform.release()}",
            "machine": chip, "ram_gb": round(psutil.virtual_memory().total / 2**30), "python": platform.python_version(),
            "ollama": ollama_v}


def worker(suite: str, variant: str) -> int:
    """Run one (suite, variant) in this process and write its JSON."""
    doc = load_cases()
    meter = Meter()
    start = time.perf_counter()
    rows = SUITE_FUNCS[suite](variant, doc, meter)
    meter.sample()
    out = {"suite": suite, "variant": variant, "env": environment(), "wall_seconds": time.perf_counter() - start,
           "peak_rss_mb": round(meter.peak), "swap_mb_start": round(meter.swap_start),
           "swap_mb_end": round(meter.swap_now()), "rows": rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{suite}__{variant.replace(':', '_')}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False),
                                                                         encoding="utf-8")
    return 0


def rescore() -> None:
    """Re-apply the scoring rules to saved results (no model calls)."""
    doc = load_cases()
    by_id = {c["id"]: c for c in doc["cases"]}
    items = {(q["case"], q["q"]): q for q in doc["agent"]}
    for path in RESULTS.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        for row in data["rows"]:
            case = by_id.get(row.get("case"), {})
            clip = (row.get("clipboard") or [""])[-1]
            if data["suite"] == "agent":
                score_agent(row, items[(row["case"], row["q"])], case)
            elif data["suite"] == "schema":
                row["ok"] = is_translation_payload(clip, case["en_ref"], case["text"])
            elif data["suite"] == "guards" and row.get("type") == "translate_copy":
                row["right_payload"] = is_translation_payload(clip, case["en_ref"], case["text"])
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--suites", default=",".join(SUITES))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--rescore", action="store_true", help="re-score saved results, no model calls")
    parser.add_argument("--worker", nargs=2, metavar=("SUITE", "VARIANT"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(*args.worker)
    if args.rescore:
        rescore()
        print("Re-scored saved results.")
        return 0
    failed = []
    for suite in args.suites.split(","):
        for variant in SUITES[suite]:
            path = RESULTS / f"{suite}__{variant.replace(':', '_')}.json"
            if path.exists() and not args.force:
                print(f"[cached] {suite} / {variant}")
                continue
            print(f"[run] {suite} / {variant} …", flush=True)
            start = time.perf_counter()
            code = subprocess.call([sys.executable, __file__, "--worker", suite, variant])
            print(f"      done in {time.perf_counter() - start:.0f} s (exit {code})", flush=True)
            if code:
                failed.append(f"{suite}/{variant}")
    print("All suites done." if not failed else f"Failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
