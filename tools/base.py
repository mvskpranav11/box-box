"""Tool plumbing: the Tool base class, a tiny JSON-schema checker, the per-capture Session,
and `run_tool`, which validates, times, logs and never lets a tool crash the app.
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from capture import Capture, Rect
from config import Settings

log = logging.getLogger(__name__)

TokenSink = Callable[[str], None]


class Cancelled(Exception):
    """Raised inside a tool when the session was cancelled (Esc / click outside)."""


@dataclass(frozen=True)
class OcrBox:
    """One recognised text segment, in capture-image pixels."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    score: float = 1.0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def width(self) -> float:
        return self.x1 - self.x0


class OcrEngineLike(Protocol):
    def recognize(self, image: Any) -> list[OcrBox]: ...


class TranslatorLike(Protocol):
    def installed_pairs(self) -> set[tuple[str, str]]: ...
    def translate(self, text: str, source: str, target: str) -> str: ...


class VisionLike(Protocol):
    def describe(self, png: bytes, prompt: str, on_token: TokenSink,
                 should_stop: Callable[[], bool]) -> str: ...


@dataclass
class Engines:
    """The heavy back-ends. Real ones in main.py; fakes in tests."""

    ocr: OcrEngineLike
    translator: TranslatorLike
    vision: VisionLike
    llm: Any = None  # llm.ChatProvider (Phase 4)


@dataclass(frozen=True)
class ToolResult:
    """Outcome of a tool call. `text` is what the user/agent sees; `data` is structured extra."""

    ok: bool
    text: str
    data: dict[str, Any] = field(default_factory=dict)


class Session:
    """Everything about one capture: image, selection, cached OCR, cancellation, clipboard."""

    def __init__(self, capture: Capture, rect: Rect | None, settings: Settings,
                 engines: Engines, clipboard: Callable[[str], None]) -> None:
        self.capture = capture
        self.rect = rect
        self.settings = settings
        self.engines = engines
        self.clipboard = clipboard
        self._stop = threading.Event()
        self._ocr_lock = threading.Lock()
        self._ocr_lines: list[str] | None = None
        self.history: list[dict[str, Any]] = []  # agent conversation (user/assistant turns)
        self.last_translation = ""  # latest translation (Translate chip or agent), for "copy it"

    def cancel(self) -> None:
        self._stop.set()

    def should_stop(self) -> bool:
        return self._stop.is_set()

    def check(self) -> None:
        """Raise Cancelled if the session was cancelled."""
        if self._stop.is_set():
            raise Cancelled()

    def ocr_lines(self) -> list[str]:
        """OCR text lines in reading order; computed once per capture (other callers wait)."""
        with self._ocr_lock:
            if self._ocr_lines is None:
                self.check()
                from tools.read_text import ocr_capture

                self._ocr_lines = ocr_capture(self.capture, self.rect, self.engines.ocr)
            return self._ocr_lines

    def ocr_text(self) -> str:
        """OCR lines joined with newlines ('' when no text)."""
        return "\n".join(self.ocr_lines())

    @property
    def ocr_ready(self) -> bool:
        return self._ocr_lines is not None


class Tool(ABC):
    """A tool the chips (and in Phase 4 the agent) can call."""

    name: str = ""
    description: str = ""
    input_schema: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    @abstractmethod
    def run(self, args: dict[str, Any], session: Session, on_token: TokenSink | None) -> ToolResult:
        """Do the work. May raise Cancelled; other exceptions are turned into errors by run_tool."""

    def definition(self) -> dict[str, Any]:
        """Ollama/OpenAI-style function definition."""
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.input_schema}}


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
    "object": (dict,), "array": (list,),
}


def validate_args(schema: dict[str, Any], args: Any) -> list[str]:
    """Check args against our simple object schemas. Returns a list of problems (empty = valid)."""
    if not isinstance(args, dict):
        return ["arguments must be a JSON object"]
    props: dict[str, Any] = schema.get("properties", {})
    errors = [f"missing required field '{k}'" for k in schema.get("required", []) if k not in args]
    for key, value in args.items():
        if key not in props:
            errors.append(f"unknown field '{key}'")
            continue
        expected = props[key].get("type")
        allowed = props[key].get("enum")
        if allowed is not None and value not in allowed:
            errors.append(f"field '{key}' must be one of {', '.join(map(str, allowed))}")
            continue
        types = _JSON_TYPES.get(expected, (object,))
        if not isinstance(value, types) or (expected in ("integer", "number") and isinstance(value, bool)):
            errors.append(f"field '{key}' must be {expected}")
    return errors


def summarize_args(args: dict[str, Any], limit: int = 40) -> str:
    """Short, single-line summary of tool input for logs."""
    parts = []
    for key, value in args.items():
        text = str(value).replace("\n", " ")
        parts.append(f"{key}={text[:limit]}{'…' if len(text) > limit else ''}")
    return ", ".join(parts)


def run_tool(tool: Tool, args: dict[str, Any], session: Session,
             on_token: TokenSink | None = None) -> ToolResult:
    """Validate, run, time and log one tool call. Errors become ToolResult(ok=False)."""
    errors = validate_args(tool.input_schema, args)
    if errors:
        log.warning("Tool %s rejected input: %s", tool.name, "; ".join(errors))
        return ToolResult(False, f"Invalid input for {tool.name}: {'; '.join(errors)}")
    start = time.perf_counter()
    try:
        result = tool.run(args, session, on_token)
    except Cancelled:
        log.info("Tool %s(%s) cancelled", tool.name, summarize_args(args))
        raise
    except Exception as exc:  # noqa: BLE001 - tools must never crash the app
        log.exception("Tool %s failed", tool.name)
        result = ToolResult(False, f"{tool.name} failed: {exc}")
    log.info("Tool %s(%s) ok=%s in %.0f ms", tool.name, summarize_args(args), result.ok,
             (time.perf_counter() - start) * 1000)
    return result
