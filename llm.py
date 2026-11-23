"""LLM provider interface (chat + streaming + tool calls) and the Ollama implementation.

Only Ollama exists; the small `ChatProvider` protocol is what a cloud provider would implement.
`unload_other_models` keeps one Ollama model in memory at a time (8 GB laptops).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from tools.base import Cancelled

log = logging.getLogger(__name__)

AGENT_KEEP_ALIVE = "5m"
AGENT_TIMEOUT_S = 180.0
AGENT_OPTIONS = {"temperature": 0.2}
OLLAMA_STOPPED = "Ollama stopped responding. Open the Ollama app and try again."


@dataclass(frozen=True)
class ToolCall:
    """A tool call requested by the model. `arguments` is None if they could not be parsed."""

    name: str
    arguments: dict[str, Any] | None


@dataclass(frozen=True)
class ChatChunk:
    """One streamed piece of a model reply: text and/or tool calls."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class ChatProvider(Protocol):
    """Streaming chat with optional tools. `on_status` gets short notes like "Loading the model…"."""

    def chat_stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                    should_stop: Callable[[], bool],
                    on_status: Callable[[str], None] | None = None) -> Iterator[ChatChunk]: ...


def is_loaded(client: Any, model: str) -> bool:
    """True if Ollama already has `model` in memory (False if unknown)."""
    try:
        return any(same_model(m.model, model) for m in client.ps().models)
    except Exception:  # noqa: BLE001
        return False


def same_model(a: str, b: str) -> bool:
    """'moondream' == 'moondream:latest'."""
    norm = lambda n: n if ":" in n else f"{n}:latest"  # noqa: E731
    return norm(a.strip().lower()) == norm(b.strip().lower())


def unload_other_models(client: Any, keep: str) -> list[str]:
    """Unload every loaded Ollama model except `keep` (keep_alive=0). Returns what was unloaded."""
    unloaded = []
    try:
        loaded = [m.model for m in client.ps().models]
    except Exception:  # noqa: BLE001 - best effort; the real call will report Ollama errors
        return unloaded
    for name in loaded:
        if not same_model(name, keep):
            try:
                client.generate(model=name, keep_alive=0)
                unloaded.append(name)
            except Exception:  # noqa: BLE001
                log.warning("Could not unload %s", name)
    if unloaded:
        log.info("Unloaded %s to make room for %s", ", ".join(unloaded), keep)
    return unloaded


def _parse_arguments(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        import json

        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


class OllamaProvider:
    """Ollama chat with tool calling and streaming."""

    def __init__(self, model: str, client_factory: Callable[[], Any] | None = None) -> None:
        self.model = model
        self._client_factory = client_factory

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        import ollama

        return ollama.Client(timeout=AGENT_TIMEOUT_S)

    def chat_stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                    should_stop: Callable[[], bool],
                    on_status: Callable[[str], None] | None = None) -> Iterator[ChatChunk]:
        import ollama

        client = self._client()
        unload_other_models(client, self.model)
        if on_status is not None and not is_loaded(client, self.model):
            on_status("Loading the model…")
        start, first = time.perf_counter(), None
        try:
            stream = client.chat(model=self.model, messages=messages, tools=tools or None, stream=True,
                                 keep_alive=AGENT_KEEP_ALIVE, options=AGENT_OPTIONS)
            for part in stream:
                if should_stop():
                    stream.close()
                    raise Cancelled()
                message = part.message
                calls = [ToolCall(tc.function.name, _parse_arguments(tc.function.arguments))
                         for tc in (message.tool_calls or [])]
                if message.content or calls:
                    first = first or time.perf_counter() - start
                    yield ChatChunk(message.content or "", calls)
        except ConnectionError as exc:
            raise RuntimeError("Ollama is not running. Open the Ollama app and try again.") from exc
        except Exception as exc:  # noqa: BLE001 - mid-stream network errors (httpx) -> clear message
            import httpx

            if isinstance(exc, httpx.HTTPError):
                raise RuntimeError(OLLAMA_STOPPED) from exc
            raise
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise RuntimeError(f"Model {self.model} is not installed. Run: ollama pull {self.model}") from exc
            raise
        log.info("%s: first chunk %.1f s, total %.1f s", self.model, first or 0.0,
                 time.perf_counter() - start)
