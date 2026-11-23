"""describe_image: send the capture to the vision model (settings.vision_model, via Ollama:
qwen2.5vl:3b by default, moondream optional) and return a short description or answer."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from config import DEFAULT_VISION_MODEL
from tools.base import Cancelled, Session, TokenSink, Tool, ToolResult
from utils.image import to_png_bytes, vision_image

log = logging.getLogger(__name__)

VISION_KEEP_ALIVE = "30s"  # free moondream's RAM soon after use (8 GB laptops)
VISION_TIMEOUT_S = 180.0
# moondream is very prompt-sensitive: longer instructions ("briefly, in two or three
# sentences") produced garbled openings in testing; the plain prompt is reliable for it.
DEFAULT_PROMPT = "Describe this image."
BRIEF_PROMPT = "Describe this image in two or three sentences."  # fine for qwen2.5vl
MAX_TOKENS = 160
# moondream (via Ollama) returns an empty answer for most specific questions ("What model of car
# is this?", "What color is the house?"); a reply shorter than this falls back to DEFAULT_PROMPT.
MIN_ANSWER_WORDS = 4
OLLAMA_STOPPED = "Ollama stopped responding. Open the Ollama app and try again."


def is_moondream(model: str) -> bool:
    return model.strip().lower().startswith("moondream")


def build_prompt(question: str | None, model: str = "moondream") -> str:
    """The focus question as-is, otherwise a description request (plain one for moondream)."""
    question = (question or "").strip()
    if question:
        return question
    return DEFAULT_PROMPT if is_moondream(model) else BRIEF_PROMPT


def trim_to_sentence(text: str) -> str:
    """Drop a trailing half sentence (the token cap can cut mid-sentence)."""
    text = text.strip()
    end = max(text.rfind(". "), text.rfind("! "), text.rfind("? "))
    if text.endswith((".", "!", "?")) or end < 0:
        return text
    return text[: end + 1]


class OllamaVision:
    """The vision model through the Ollama client, streaming tokens."""

    def __init__(self, model: str = DEFAULT_VISION_MODEL, client_factory: Callable[[], Any] | None = None) -> None:
        self._model = model
        self._client_factory = client_factory

    @property
    def model(self) -> str:
        return self._model

    @model.setter
    def model(self, name: str) -> None:
        self._model = name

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
        except Exception as exc:  # noqa: BLE001 - mid-stream network errors (httpx) -> clear message
            import httpx

            if isinstance(exc, httpx.HTTPError):
                raise RuntimeError(OLLAMA_STOPPED) from exc
            raise
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise RuntimeError(f"Model {self._model} is not installed. Run: ollama pull {self._model}") from exc
            raise
        log.info("%s: first token %.1f s, total %.1f s", self._model,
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
        sink = on_token or (lambda _t: None)
        vision = session.engines.vision
        prompt = build_prompt(args.get("question"), getattr(vision, "model", "moondream"))
        text = vision.describe(png, prompt, sink, session.should_stop)
        session.check()
        fallback = False
        if len(text.split()) < MIN_ANSWER_WORDS and prompt not in (DEFAULT_PROMPT, BRIEF_PROMPT):
            log.info("Vision model gave %r to a focused question; asking for a plain description", text)
            text = vision.describe(png, DEFAULT_PROMPT, sink, session.should_stop)
            session.check()
            fallback = True
        if not text:
            return ToolResult(False, "The image model returned no description.")
        if fallback:
            # Tell the agent this is a general description, not a direct answer to the question.
            return ToolResult(True, f"The image model could not answer the question directly. "
                                    f"Its description of the image: {text}", {"fallback": True})
        return ToolResult(True, text)
