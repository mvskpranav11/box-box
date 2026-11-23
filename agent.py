"""The agent loop: qwen2.5:3b (via llm.ChatProvider) with the BOX BOX tools.

Each step: check cancellation -> THINKING (model call, streamed) -> if it asks for a tool,
ACTING (run the first requested tool only) -> feed the result back -> repeat. At most
MAX_TOOL_STEPS tool steps, then one final call without tools. An invalid tool call gets one
correction retry; a second invalid call ends tool use.

Guards (the 3B model ignores these rules in practice, so they are enforced in code):
- copy_to_clipboard only runs if the user's message asks to copy;
- translate only runs if the user asks to translate or names a language;
- translate's target_language is dropped unless the user names a language; a partial quote of the
  OCR text (or no text) is replaced by the whole OCR text;
- after a translation in the same question, copying the untranslated OCR text copies the
  translation instead (the model kept passing the original text);
- read_text is only offered when no OCR text is in the prompt (it would be redundant).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import tools
from llm import ChatProvider, ToolCall
from prompts import CORRECTION, FINAL_ANSWER, NOT_REQUESTED, system_prompt
from tools.base import Session, Tool, ToolResult, run_tool, validate_args
from tools.translate import LANGUAGES

log = logging.getLogger(__name__)

MAX_TOOL_STEPS = 4
STEP_LINES = {
    "read_text": "Reading text…",
    "translate": "Translating…",
    "describe_image": "Looking at the image…",
    "copy_to_clipboard": "Copying…",
}
COPY_INTENT = re.compile(r"\b(copy|copies|copied|clipboard|paste)\b", re.IGNORECASE)
TRANSLATE_INTENT = re.compile(r"\btranslat\w*\b", re.IGNORECASE)
TOOL_MARKUP = re.compile(r"<tool_call>|^\s*\{\s*\"name\"\s*:", re.IGNORECASE)
NO_ANSWER = "Sorry, I couldn't come up with an answer."


# ---------- pure helpers ----------

def wants_copy(message: str) -> bool:
    return bool(COPY_INTENT.search(message))


def names_language(message: str) -> bool:
    """True if the message names a language ('French', 'in Spanish')."""
    words = message.lower()
    return any(re.search(rf"\b{re.escape(name.lower())}\b", words)
               for name in LANGUAGES.values() if "(" not in name)


def wants_translation(message: str) -> bool:
    return bool(TRANSLATE_INTENT.search(message)) or names_language(message)


def _squash(text: str) -> str:
    return " ".join(text.split()).lower()


def fix_translate_args(args: dict[str, Any], question: str, ocr_text: str) -> dict[str, Any]:
    """Drop a target the user didn't ask for; use the whole OCR text for a partial quote of it."""
    fixed = dict(args)
    if not names_language(question):
        fixed.pop("target_language", None)
    text = str(fixed.get("text") or "")
    if ocr_text and (not text.strip() or (_squash(text) in _squash(ocr_text)
                                          and len(_squash(text)) < len(_squash(ocr_text)))):
        fixed.pop("text", None)  # the tool then translates all of the OCR text
    return fixed


def is_ocr_quote(text: str, ocr_text: str) -> bool:
    """True if `text` is (part of) the OCR text, or the OCR text plus a little framing."""
    a, b = _squash(text), _squash(ocr_text)
    return bool(a) and bool(b) and (a in b or b in a)


def guard(call: ToolCall, question: str, ocr_text: str,
          last_translation: str = "") -> tuple[dict[str, Any] | None, str | None]:
    """Return (args to run with, None) or (None, refusal message for the model)."""
    args = dict(call.arguments or {})
    if call.name == "copy_to_clipboard":
        if not wants_copy(question):
            return None, NOT_REQUESTED.format(what="copy anything", tool=call.name)
        if last_translation and is_ocr_quote(str(args.get("text", "")), ocr_text):
            args["text"] = last_translation
    if call.name == "translate":
        if not wants_translation(question):
            return None, NOT_REQUESTED.format(what="translate", tool=call.name)
        args = fix_translate_args(args, question, ocr_text)
    return args, None


def assistant_tool_message(call: ToolCall) -> dict[str, Any]:
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": call.name, "arguments": call.arguments or {}}}]}


def tool_message(name: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "content": content, "tool_name": name}


@dataclass
class AgentResult:
    """Final answer plus what happened on the way."""

    text: str
    tools_used: list[str] = field(default_factory=list)
    steps: int = 0
    copied: bool = False


# ---------- the loop ----------

class Agent:
    """Runs one user question (with the session's history) to a final answer."""

    def __init__(self, provider: ChatProvider, session: Session,
                 available: dict[str, Tool] | None = None, max_steps: int = MAX_TOOL_STEPS) -> None:
        self.provider = provider
        self.session = session
        self.available = available or tools.ALL_TOOLS
        self.max_steps = max_steps

    def tool_definitions(self, ocr_text: str) -> list[dict[str, Any]]:
        """All tools, except read_text when the OCR text is already in the prompt."""
        return [t.definition() for name, t in self.available.items()
                if not (name == "read_text" and ocr_text.strip())]

    def run(self, question: str, io: Any) -> AgentResult:
        session = self.session
        io.phase("THINKING")
        io.step("Reading text…" if not session.ocr_ready else "Thinking…")
        ocr_text = session.ocr_text()
        settings = session.settings
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt(ocr_text, settings.answer_length,
                                                        settings.target_language)},
            *session.history,
            {"role": "user", "content": question},
        ]
        definitions = self.tool_definitions(ocr_text)
        result = AgentResult("")
        self._last_translation = ""
        retried = False
        tools_allowed = True

        while True:
            session.check()
            use_tools = tools_allowed and result.steps < self.max_steps
            io.phase("THINKING")
            content, calls = self._model_turn(messages, definitions if use_tools else None, io,
                                              keep_step=bool(result.tools_used))
            invalid = self._invalid_reason(content, calls) if use_tools else None

            if invalid is not None:
                io.clear()
                if retried:
                    log.warning("Second invalid tool call (%s); answering without tools", invalid)
                    tools_allowed = False
                    messages.append({"role": "user", "content": FINAL_ANSWER})
                else:
                    log.warning("Invalid tool call (%s); asking for a correction", invalid)
                    retried = True
                    messages.append({"role": "user", "content": CORRECTION.format(error=invalid)})
                continue

            if use_tools and calls:
                io.clear()
                if len(calls) > 1:
                    log.info("Model requested %d tools at once; running only %s",
                             len(calls), calls[0].name)
                self._run_call(calls[0], question, ocr_text, messages, result, io)
                if result.steps >= self.max_steps:
                    log.info("Reached %d tool steps; asking for the final answer", self.max_steps)
                    messages.append({"role": "user", "content": FINAL_ANSWER})
                continue

            text = content.strip() or NO_ANSWER
            session.history += [{"role": "user", "content": question},
                                {"role": "assistant", "content": text}]
            result.text = text
            log.info("Agent answered after %d tool step(s): %s", result.steps, result.tools_used)
            return result

    # ----- internals -----

    def _model_turn(self, messages: list[dict[str, Any]], definitions: list[dict[str, Any]] | None,
                    io: Any, keep_step: bool = False) -> tuple[str, list[ToolCall]]:
        """One streamed model call. Text streams to the bubble as it arrives; the last tool step
        line (e.g. "Copied") stays, "Thinking…" is cleared."""
        parts: list[str] = []
        calls: list[ToolCall] = []
        for chunk in self.provider.chat_stream(messages, definitions, self.session.should_stop):
            self.session.check()
            calls.extend(chunk.tool_calls)
            if chunk.content and not calls:
                if not parts:
                    io.phase("ANSWERING")
                    if not keep_step:
                        io.step("")
                parts.append(chunk.content)
                io.token(chunk.content)
        return "".join(parts), calls

    def _invalid_reason(self, content: str, calls: list[ToolCall]) -> str | None:
        """Why the tool request is unusable, or None if it is fine / there is none."""
        if not calls:
            return "tool call written as text instead of a real call" if TOOL_MARKUP.search(content) else None
        call = calls[0]
        tool = self.available.get(call.name)
        if tool is None:
            return f"unknown tool '{call.name}'"
        if call.arguments is None:
            return "arguments are not valid JSON"
        errors = validate_args(tool.input_schema, call.arguments)
        return "; ".join(errors) if errors else None

    def _run_call(self, call: ToolCall, question: str, ocr_text: str,
                  messages: list[dict[str, Any]], result: AgentResult, io: Any) -> None:
        """Guard, run and record one tool call (counts as a step either way)."""
        result.steps += 1
        messages.append(assistant_tool_message(call))
        args, refusal = guard(call, question, ocr_text, self._last_translation)
        if refusal is not None:
            log.info("Guard blocked %s: %s", call.name, refusal)
            messages.append(tool_message(call.name, refusal))
            return
        io.phase("ACTING")
        io.step(STEP_LINES.get(call.name, f"Running {call.name}…"))
        outcome: ToolResult = run_tool(self.available[call.name], args or {}, self.session)
        result.tools_used.append(call.name)
        if call.name == "translate" and outcome.ok:
            self._last_translation = outcome.text
        if call.name == "copy_to_clipboard" and outcome.ok:
            result.copied = True
            io.step("Copied")
        messages.append(tool_message(call.name, outcome.text))
