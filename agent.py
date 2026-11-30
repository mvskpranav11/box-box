"""The agent loop: qwen2.5:3b (via llm.ChatProvider) with the BOX BOX tools.

Each step: check cancellation -> THINKING (model call, streamed) -> if it asks for a tool,
ACTING (run the first requested tool only) -> feed the result back -> repeat. At most
MAX_TOOL_STEPS tool steps, then one final call without tools. An invalid tool call gets one
correction retry; a second invalid call ends tool use. A successful copy ends the turn with a
short "Copied …" summary (no extra model call that would echo the text).

Agent-facing tool schemas never ask the model to write long text (writing the boxed text into
tool arguments took ~40 s per call on an 8 GB laptop): translate takes `what` = text | answer
(+ optional target_language) and copy_to_clipboard takes `what` = translation | text | answer; the
code supplies the actual text. A required short choice matters: with no text field at all the
model invented one anyway (294 tokens, 17 s); with `what` it writes ~40 tokens (4 s).
Chips call the tools directly with full text.

Guards (the 3B model ignores these rules in practice, so they are enforced in code):
- copy_to_clipboard only runs if the user's message asks to copy;
- translate only runs if the user asks to translate or names a language; its target_language is
  dropped unless the user names a language;
- copying "text" right after translating in the same question copies the translation;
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
COPY_WHAT = ("translation", "text", "answer")
TRANSLATE_WHAT = ("text", "answer")
COPY_LABEL = {"translation": "translation", "text": "text", "answer": "answer"}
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


AGENT_SCHEMAS: dict[str, tuple[str, dict[str, Any]]] = {
    "translate": (
        "Translate into another language (offline). Choose what to translate; the text is "
        "supplied automatically.",
        {"type": "object", "properties": {
            "what": {"type": "string", "enum": list(TRANSLATE_WHAT),
                     "description": "text = the captured text, answer = your previous answer."},
            "target_language": {"type": "string",
                                "description": "Only if the user names a language, e.g. 'French'."}},
         "required": ["what"]},
    ),
    "copy_to_clipboard": (
        "Copy to the clipboard. Only when the user asks to copy. Choose what to copy; the text "
        "is supplied automatically.",
        {"type": "object", "properties": {"what": {
            "type": "string", "enum": list(COPY_WHAT),
            "description": "translation = the latest translation, text = the captured text, "
                           "answer = your previous answer."}},
         "required": ["what"]},
    ),
}


def agent_definition(tool: Tool) -> dict[str, Any]:
    """The tool as the model sees it (short-argument schema where one exists)."""
    if tool.name not in AGENT_SCHEMAS:
        return tool.definition()
    description, schema = AGENT_SCHEMAS[tool.name]
    return {"type": "function", "function": {"name": tool.name, "description": description,
                                             "parameters": schema}}


def agent_schema(tool: Tool) -> dict[str, Any]:
    return AGENT_SCHEMAS[tool.name][1] if tool.name in AGENT_SCHEMAS else tool.input_schema


def normalize_args(name: str, args: dict[str, Any], has_translation: bool) -> dict[str, Any]:
    """Be lenient with the small model: drop long text it adds anyway, infer a missing `what`."""
    if name == "translate":
        what = str(args.get("what", "")).strip().lower()
        fixed: dict[str, Any] = {"what": what if what in TRANSLATE_WHAT else "text"}
        if isinstance(args.get("target_language"), str) and args["target_language"].strip():
            fixed["target_language"] = args["target_language"]
        return fixed
    if name == "copy_to_clipboard":
        what = str(args.get("what", "")).strip().lower()
        if what not in COPY_WHAT:
            what = "translation" if has_translation else "text"
        return {"what": what}
    return dict(args)


def guard(call: ToolCall, question: str) -> tuple[dict[str, Any] | None, str | None]:
    """Return (args to run with, None) or (None, refusal message for the model)."""
    args = dict(call.arguments or {})
    if call.name == "copy_to_clipboard" and not wants_copy(question):
        return None, NOT_REQUESTED.format(what="copy anything", tool=call.name)
    if call.name == "translate":
        if not wants_translation(question):
            return None, NOT_REQUESTED.format(what="translate", tool=call.name)
        if not names_language(question):
            args.pop("target_language", None)
    return args, None


def copy_payload(what: str, ocr_text: str, last_translation: str, last_answer: str,
                 translated_now: bool) -> tuple[str, str] | tuple[None, str]:
    """(text to copy, label) or (None, message for the model)."""
    if what == "text" and translated_now and last_translation:
        what = "translation"  # "translate this and copy it": the model often says "text"
    if what == "translation":
        return (last_translation, "translation") if last_translation else (
            None, "There is no translation yet. Call translate first.")
    if what == "answer":
        return (last_answer, "answer") if last_answer else (None, "There is no previous answer to copy.")
    return (ocr_text, "text") if ocr_text.strip() else (None, "There is no captured text to copy.")


def assistant_tool_message(call: ToolCall) -> dict[str, Any]:
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": call.name, "arguments": call.arguments or {}}}]}


def tool_message(name: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "content": content, "tool_name": name}


@dataclass(frozen=True)
class AgentOptions:
    """Design switches. Defaults = the shipped behaviour; the others exist for the benchmark's
    ablations (scripts/benchmark.py) to measure what each decision is worth."""

    short_schemas: bool = True  # False: tools' own schemas (model writes the text into arguments)
    guards: bool = True  # False: no copy/translate intent checks, no target/payload fixes
    offer_read_text: bool = False  # True: offer read_text even when OCR text is in the prompt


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
                 available: dict[str, Tool] | None = None, max_steps: int = MAX_TOOL_STEPS,
                 options: AgentOptions = AgentOptions()) -> None:
        self.provider = provider
        self.session = session
        self.available = available or tools.ALL_TOOLS
        self.max_steps = max_steps
        self.options = options

    def tool_definitions(self, ocr_text: str) -> list[dict[str, Any]]:
        """All tools (agent-facing schemas), except read_text when OCR text is in the prompt."""
        define = agent_definition if self.options.short_schemas else Tool.definition
        return [define(t) for name, t in self.available.items()
                if self.options.offer_read_text or not (name == "read_text" and ocr_text.strip())]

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
        self._translated_now = False
        retried = False
        tools_allowed = True

        while True:
            session.check()
            use_tools = tools_allowed and result.steps < self.max_steps
            io.phase("THINKING")
            content, calls = self._model_turn(messages, definitions if use_tools else None, io,
                                              keep_step=bool(result.tools_used))
            calls = [self._normalized(c) for c in calls]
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
                if result.copied:
                    return self._finish(question, result.text, result)
                if result.steps >= self.max_steps:
                    log.info("Reached %d tool steps; asking for the final answer", self.max_steps)
                    messages.append({"role": "user", "content": FINAL_ANSWER})
                continue

            return self._finish(question, content.strip() or NO_ANSWER, result)

    # ----- internals -----

    def _finish(self, question: str, text: str, result: AgentResult) -> AgentResult:
        self.session.history += [{"role": "user", "content": question},
                                 {"role": "assistant", "content": text}]
        result.text = text
        log.info("Agent answered after %d tool step(s): %s", result.steps, result.tools_used)
        return result

    def _normalized(self, call: ToolCall) -> ToolCall:
        if call.arguments is None or not self.options.short_schemas:
            return call
        return ToolCall(call.name, normalize_args(call.name, call.arguments,
                                                  bool(self.session.last_translation)))

    def _last_answer(self) -> str:
        answers = [m["content"] for m in self.session.history if m["role"] == "assistant"]
        return answers[-1] if answers else ""

    def _model_turn(self, messages: list[dict[str, Any]], definitions: list[dict[str, Any]] | None,
                    io: Any, keep_step: bool = False) -> tuple[str, list[ToolCall]]:
        """One streamed model call. Text streams to the bubble as it arrives; the last tool step
        line (e.g. "Copied") stays, "Thinking…" is cleared."""
        parts: list[str] = []
        calls: list[ToolCall] = []
        for chunk in self.provider.chat_stream(messages, definitions, self.session.should_stop,
                                               on_status=io.step):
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
        schema = agent_schema(tool) if self.options.short_schemas else tool.input_schema
        errors = validate_args(schema, call.arguments)
        return "; ".join(errors) if errors else None

    def _run_call(self, call: ToolCall, question: str, ocr_text: str,
                  messages: list[dict[str, Any]], result: AgentResult, io: Any) -> None:
        """Guard, run and record one tool call (counts as a step either way)."""
        result.steps += 1
        messages.append(assistant_tool_message(call))
        if self.options.guards:
            args, refusal = guard(call, question)
        else:
            args, refusal = dict(call.arguments or {}), None
        if refusal is not None:
            log.info("Guard blocked %s: %s", call.name, refusal)
            messages.append(tool_message(call.name, refusal))
            return
        label = "text"
        if call.name == "copy_to_clipboard" and self.options.short_schemas:
            text, label = copy_payload(args["what"], ocr_text, self.session.last_translation,
                                       self._last_answer(), self._translated_now and self.options.guards)
            if text is None:
                messages.append(tool_message(call.name, label))
                return
            args = {"text": text}
        if call.name == "translate" and self.options.short_schemas:
            source = self._last_answer() if args.pop("what") == "answer" else ocr_text
            if not source.strip():
                messages.append(tool_message(call.name, "There is no text to translate."))
                return
            args["text"] = source
        io.phase("ACTING")
        io.step(STEP_LINES.get(call.name, f"Running {call.name}…"))
        outcome: ToolResult = run_tool(self.available[call.name], args or {}, self.session)
        result.tools_used.append(call.name)
        if call.name == "translate" and outcome.ok:
            self.session.last_translation = outcome.text
            self._translated_now = True
        if call.name == "copy_to_clipboard" and outcome.ok:
            result.copied = True
            result.text = outcome.text.replace("Copied (", f"Copied the {label} (", 1)
            io.step("Copied")
        messages.append(tool_message(call.name, outcome.text))
