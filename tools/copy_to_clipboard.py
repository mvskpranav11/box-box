"""copy_to_clipboard: put the clean payload (extracted text or a translation) on the clipboard.

The actual clipboard write happens on the Qt main thread (Session.clipboard emits a signal).
"""

from __future__ import annotations

from typing import Any

from tools.base import Session, TokenSink, Tool, ToolResult

PREVIEW_CHARS = 60


def copy_summary(text: str) -> tuple[int, str]:
    """(number of lines, one-line preview) for the bubble."""
    lines = [line for line in text.splitlines() if line.strip()] or [text]
    preview = lines[0].strip()
    if len(preview) > PREVIEW_CHARS:
        preview = preview[: PREVIEW_CHARS - 1].rstrip() + "…"
    return len(lines), preview


class CopyToClipboardTool(Tool):
    name = "copy_to_clipboard"
    description = ("Copy text to the clipboard. Only use when the user explicitly asks to copy. "
                   "Pass only the text itself (no explanations).")
    input_schema = {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "Exactly the text to copy."}},
        "required": ["text"],
    }

    def run(self, args: dict[str, Any], session: Session, on_token: TokenSink | None) -> ToolResult:
        text: str = args["text"].strip()
        if not text:
            return ToolResult(False, "There is nothing to copy.")
        session.check()
        session.clipboard(text)
        count, preview = copy_summary(text)
        return ToolResult(True, f"Copied ({count} line{'s' if count != 1 else ''})\n{preview}",
                          {"lines": count, "preview": preview})
