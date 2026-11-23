"""describe_image: send the capture to moondream (via Ollama) and return a short description."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from config import VISION_MODEL
from tools.base import Cancelled, Session, TokenSink, Tool, ToolResult
from utils.image import to_png_bytes, vision_image

log = logging.getLogger(__name__)

VISION_KEEP_ALIVE = "30s"  # free moondream's RAM soon after use (8 GB laptops)
VISION_TIMEOUT_S = 180.0
# moondream is very prompt-sensitive: longer instructions ("briefly, in two or three
# sentences") produced garbled openings in testing; the plain prompt is reliable.
DEFAULT_PROMPT = "Describe this image."
MAX_TOKENS = 160


def build_prompt(question: str | None) -> str:
    """Prompt for moondream: the focus question as-is, otherwise a plain description request."""
    question = (question or "").strip()
    return question or DEFAULT_PROMPT


def trim_to_sentence(text: str) -> str:
    """Drop a trailing half sentence (the token cap can cut mid-sentence)."""
    text = text.strip()
    end = max(text.rfind(". "), text.rfind("! "), text.rfind("? "))
    if text.endswith((".", "!", "?")) or end < 0:
        return text
    return text[: end + 1]


class OllamaVision:
    """moondream through the Ollama client, streaming tokens."""

    def __init__(self, model: str = VISION_MODEL, client_factory: Callable[[], Any] | None = None) -> None:
        self._model = model
        self._client_factory = client_factory

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        import ollama

        return ollama.Client(timeout=VISION_TIMEOUT_S)

    def describe(self, png: bytes, prompt: str, on_token: TokenSink,
                 should_stop: Callable[[], bool]) -> str:
        import ollama

        from llm import unload_other_models

        start, first = time.perf_counter(), None
        parts: list[str] = []
        try:
            client = self._client()
            unload_other_models(client, self._model)  # one model in memory at a time
            stream = client.generate(model=self._model, prompt=prompt, images=[png],
                                             stream=True, keep_alive=VISION_KEEP_ALIVE,
                                             options={"num_predict": MAX_TOKENS})
            for chunk in stream:
                if should_stop():
                    stream.close()
                    raise Cancelled()
                token = chunk.response or ""
                if token:
                    first = first or time.perf_counter() - start
                    parts.append(token)
                    on_token(token)
        except ConnectionError as exc:
            raise RuntimeError("Ollama is not running. Open the Ollama app and try again.") from exc
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise RuntimeError(f"Model {self._model} is not installed. Run: ollama pull {self._model}") from exc
            raise
        log.info("moondream: first token %.1f s, total %.1f s",
                 first or 0.0, time.perf_counter() - start)
        return trim_to_sentence("".join(parts))


class DescribeImageTool(Tool):
    name = "describe_image"
    description = ("Describe what is in the captured image (pictures, charts, UI, anything that "
                   "is not plain text). Optional focus question.")
    input_schema = {
        "type": "object",
        "properties": {"question": {"type": "string", "description": "Optional thing to focus on."}},
        "required": [],
    }

    def run(self, args: dict[str, Any], session: Session, on_token: TokenSink | None) -> ToolResult:
        png = to_png_bytes(vision_image(session.capture, session.rect))
        text = session.engines.vision.describe(png, build_prompt(args.get("question")),
                                               on_token or (lambda _t: None), session.should_stop)
        session.check()
        if not text:
            return ToolResult(False, "The image model returned no description.")
        return ToolResult(True, text)
