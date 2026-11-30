"""read_text: OCR the capture with RapidOCR and return text in reading order.

Reading order: recursive XY-cut. A vertical cut is only made at a clear gutter between two
blocks of prose-like lines (real text columns); tables/menus stay row by row. Remaining
segments are grouped into lines (top-to-bottom) and joined left-to-right.
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from pathlib import Path
from typing import Any

from capture import Capture, Rect, crop, to_image_rect
from tools.base import OcrBox, Session, TokenSink, Tool, ToolResult
from utils.image import pad_rect

log = logging.getLogger(__name__)

# Cap the long side for text detection (default upscales small crops: slow and ~2x RAM).
OCR_PARAMS: dict[str, Any] = {
    "Global.log_level": "warning",
    "Det.limit_type": "max",
    "Det.limit_side_len": 1536,
    # The 180° direction classifier flipped some long, upright lines and garbled them; screen
    # text is practically never upside down, so it is off.
    "Global.use_cls": False,
}
NO_TEXT = "No text found in this area"
PROSE_WIDTH_RATIO = 5.0
SHORT_TEXT_MIN_SCORE = 0.9  # 1-2 char detections below this were shapes in testing (a door -> "1")  # a "prose" segment is at least this many line-heights wide
MAX_CUT_DEPTH = 8


# ---------- reading order (pure) ----------

def _median_height(boxes: list[OcrBox]) -> float:
    return statistics.median(b.height for b in boxes) if boxes else 1.0


def _gaps(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Uncovered gaps between sorted, merged 1-D intervals."""
    gaps: list[tuple[float, float]] = []
    intervals = sorted(intervals)
    reach = intervals[0][1]
    for start, end in intervals[1:]:
        if start > reach:
            gaps.append((reach, start))
        reach = max(reach, end)
    return gaps


def _is_prose(boxes: list[OcrBox], h: float) -> bool:
    return len(boxes) >= 2 and statistics.median(b.width for b in boxes) >= PROSE_WIDTH_RATIO * h


def _vertical_cut(boxes: list[OcrBox], h: float) -> tuple[list[OcrBox], list[OcrBox]] | None:
    """Split at the widest x-gutter if both sides look like columns of prose."""
    best: tuple[list[OcrBox], list[OcrBox]] | None = None
    best_width = 0.0
    for start, end in _gaps([(b.x0, b.x1) for b in boxes]):
        if end - start < h or end - start <= best_width:
            continue
        left = [b for b in boxes if b.x1 <= start]
        right = [b for b in boxes if b.x0 >= end]
        if _is_prose(left, h) and _is_prose(right, h):
            best, best_width = (left, right), end - start
    return best


def _horizontal_cut(boxes: list[OcrBox], h: float) -> tuple[list[OcrBox], list[OcrBox]] | None:
    """Split at the largest y-gap (at least half a line height)."""
    gaps = [g for g in _gaps([(b.y0, b.y1) for b in boxes]) if g[1] - g[0] >= 0.5 * h]
    if not gaps:
        return None
    start, end = max(gaps, key=lambda g: g[1] - g[0])
    return [b for b in boxes if b.y1 <= start], [b for b in boxes if b.y0 >= end]


def _xy_cut(boxes: list[OcrBox], h: float, depth: int = 0) -> list[list[OcrBox]]:
    """Recursively split into blocks in reading order."""
    if len(boxes) <= 1 or depth >= MAX_CUT_DEPTH:
        return [boxes]
    for cut in (_vertical_cut(boxes, h), _horizontal_cut(boxes, h)):
        if cut is not None:
            first, second = cut
            return _xy_cut(first, h, depth + 1) + _xy_cut(second, h, depth + 1)
    return [boxes]


def group_into_lines(boxes: list[OcrBox], h: float | None = None) -> list[str]:
    """Group segments whose vertical centres are close into lines; join left-to-right."""
    h = h or _median_height(boxes)
    lines: list[list[OcrBox]] = []
    for box in sorted(boxes, key=lambda b: b.cy):
        for line in lines:
            centre = statistics.fmean(b.cy for b in line)
            if abs(box.cy - centre) <= 0.5 * h:
                line.append(box)
                break
        else:
            lines.append([box])
    lines.sort(key=lambda line: statistics.fmean(b.cy for b in line))
    return [" ".join(b.text for b in sorted(line, key=lambda b: b.x0)).strip() for line in lines]


def is_noise(box: OcrBox) -> bool:
    """Detections that are shapes, not text: no letters/digits, or 1-2 chars with low confidence."""
    text = box.text.strip()
    if not any(ch.isalnum() for ch in text):
        return True
    return len(text) <= 2 and box.score < SHORT_TEXT_MIN_SCORE


def order_lines(boxes: list[OcrBox]) -> list[str]:
    """Text lines in reading order (noise dropped)."""
    boxes = [b for b in boxes if not is_noise(b)]
    if not boxes:
        return []
    h = _median_height(boxes)
    lines: list[str] = []
    for block in _xy_cut(boxes, h):
        lines.extend(group_into_lines(block, h))
    return [line for line in lines if line]


def keep_inside(boxes: list[OcrBox], area: Rect) -> list[OcrBox]:
    """Boxes whose centre lies inside `area` (image pixels)."""
    return [b for b in boxes if area.x <= b.cx <= area.right and area.y <= b.cy <= area.bottom]


def shift(boxes: list[OcrBox], dx: float, dy: float) -> list[OcrBox]:
    """Move boxes by (dx, dy)."""
    return [OcrBox(b.text, b.x0 + dx, b.y0 + dy, b.x1 + dx, b.y1 + dy, b.score) for b in boxes]


def ocr_capture(capture: Capture, rect: Rect | None, engine: Any) -> list[str]:
    """OCR the selection: padded crop (so cut-off letters still read), then keep only lines
    whose centre is inside the real box. Full screen: whole image."""
    start = time.perf_counter()
    if rect is None:
        boxes = engine.recognize(capture.image)
    else:
        padded = to_image_rect(pad_rect(rect, capture.logical_size), capture.scale, capture.image.size)
        inner = to_image_rect(rect, capture.scale, capture.image.size)
        raw = engine.recognize(crop(capture, pad_rect(rect, capture.logical_size)))
        boxes = keep_inside(shift(raw, padded.x, padded.y), inner)
    lines = order_lines(boxes)
    log.info("OCR: %d lines in %.0f ms", len(lines), (time.perf_counter() - start) * 1000)
    return lines


# ---------- text scripts (extra recognition models) ----------

SCRIPT_LABELS: dict[str, str] = {
    "default": "Latin, Chinese, Japanese (built in)",
    "cyrillic": "Cyrillic (Russian, Ukrainian, …)",
    "korean": "Korean",
    "arabic": "Arabic",
    "devanagari": "Devanagari (Hindi, Marathi, …)",
    "el": "Greek",
    "th": "Thai",
}
SCRIPT_MODEL_VERSION = "PP-OCRv5"


def script_model_key(script: str) -> str:
    """RapidOCR's model name for a script, e.g. 'cyrillic' -> 'cyrillic_PP-OCRv5_rec_mobile'."""
    return f"{script}_{SCRIPT_MODEL_VERSION}_rec_mobile"


def script_model_path(script: str) -> Path:
    """Where the downloaded model lives (~/.box_box/models/ocr/<key>.onnx)."""
    from config import app_dir

    return app_dir() / "models" / "ocr" / f"{script_model_key(script)}.onnx"


def script_model_present(script: str) -> bool:
    return script == "default" or script_model_path(script).is_file()


def script_model_source(script: str) -> tuple[str, str]:
    """(download URL, SHA-256) from RapidOCR's own model registry (not hard-coded here)."""
    import rapidocr
    import yaml

    registry = yaml.safe_load((Path(rapidocr.__file__).parent / "default_models.yaml").read_text())
    entry = registry["onnxruntime"][SCRIPT_MODEL_VERSION]["rec"][script_model_key(script)]
    return entry["model_dir"], entry["SHA256"]


def ocr_params(script: str, model_path: Path | None) -> dict[str, Any]:
    """RapidOCR parameters: our tuning, plus the script's recognition model when one is set."""
    params = dict(OCR_PARAMS)
    if script != "default" and model_path is not None:
        from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

        params.update({"Rec.lang_type": LangRec(script), "Rec.ocr_version": OCRVersion(SCRIPT_MODEL_VERSION),
                       "Rec.model_type": ModelType.MOBILE, "Rec.model_path": str(model_path)})
    return params


# ---------- engine ----------

def _disable_onnx_mem_pattern() -> None:
    """Stop onnxruntime caching memory plans per input shape (RAM grew on every new box size)."""
    try:
        import rapidocr.inference_engine.onnxruntime.main as ort_main

        original = ort_main.OrtInferSession._init_sess_opts
        if getattr(original, "_box_box_patched", False):
            return

        def patched(cfg: Any) -> Any:
            opts = original(cfg)
            opts.enable_mem_pattern = False
            return opts

        patched._box_box_patched = True  # type: ignore[attr-defined]
        ort_main.OrtInferSession._init_sess_opts = staticmethod(patched)
    except Exception:  # noqa: BLE001 - optimisation only
        log.warning("Could not disable onnxruntime memory patterns")


class OcrEngine:
    """RapidOCR, loaded once (at startup, in a worker) and shared. Thread-safe."""

    def __init__(self, script: str = "default") -> None:
        self._engine: Any = None
        self._lock = threading.Lock()
        self._script = script

    @property
    def script(self) -> str:
        return self._script

    def set_script(self, script: str) -> None:
        """Switch text script; the engine reloads on next use."""
        with self._lock:
            if script != self._script:
                self._script, self._engine = script, None
                log.info("OCR script set to %s", script)

    def load(self) -> None:
        with self._lock:
            if self._engine is not None:
                return
            start = time.perf_counter()
            _disable_onnx_mem_pattern()
            from rapidocr import RapidOCR

            script = self._script
            if not script_model_present(script):  # not downloaded yet: built-in model for now
                log.warning("OCR model for %s not downloaded; using the built-in model", script)
                script = "default"
            path = script_model_path(script) if script != "default" else None
            self._engine = RapidOCR(params=ocr_params(script, path))
            log.info("OCR engine (%s) loaded in %.1f s", script, time.perf_counter() - start)

    def recognize(self, image: Any) -> list[OcrBox]:
        import numpy as np

        self.load()
        with self._lock:
            out = self._engine(np.asarray(image.convert("RGB")))
        if out.txts is None or out.boxes is None:
            return []
        result = []
        for text, quad, score in zip(out.txts, out.boxes, out.scores, strict=False):
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            result.append(OcrBox(str(text), min(xs), min(ys), max(xs), max(ys), float(score)))
        return result


# ---------- tool ----------

class ReadTextTool(Tool):
    name = "read_text"
    description = ("Read the text inside the captured area (OCR). Returns the text in reading "
                   "order, or says that no text was found.")
    input_schema = {"type": "object", "properties": {}, "required": []}

    def run(self, args: dict[str, Any], session: Session, on_token: TokenSink | None) -> ToolResult:
        lines = session.ocr_lines()
        if not lines:
            return ToolResult(True, NO_TEXT, {"empty": True, "lines": 0})
        return ToolResult(True, "\n".join(lines), {"empty": False, "lines": len(lines)})
