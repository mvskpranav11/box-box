"""Prompt text for the agent."""

from __future__ import annotations

MAX_OCR_CHARS = 4000
WORD_LIMITS = {"short": 60, "detailed": 150}

SYSTEM_TEMPLATE = """You are BOX BOX, a concise desktop assistant. The user selected an area of their \
screen; the text found in it (OCR) is below between <ocr> tags. That text is what the user boxed.
Rules:
- Answer in at most {words} words unless the user asks for more detail.
- Answer from the OCR text when you can. Never invent text that is not in it; if you are unsure, say so.
- Use translate only when the user asks to translate or needs another language. Omit \
target_language unless the user names a language (default: {target}). Omit text to translate \
all of the OCR text.
- Use describe_image only for pictures or other non-text content, or when asked what something looks like.
- Use copy_to_clipboard only when the user explicitly asks to copy, and pass only the final \
text (for example the translation), never explanations.
- Call one tool at a time and wait for its result.

<ocr>
{ocr}
</ocr>"""

NO_OCR_TEXT = "(no text was found in this area)"
CORRECTION = ("Your last tool call was invalid: {error}. Call one tool with valid JSON arguments "
              "that match its schema, or answer without tools.")
NOT_REQUESTED = "The user did not ask to {what}, so {tool} was not run. Answer the question directly."
FINAL_ANSWER = "Answer the user now without calling any more tools."


def truncate_ocr(text: str, limit: int = MAX_OCR_CHARS) -> str:
    """Keep the OCR text under `limit` characters, cutting at a line break when possible."""
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", 0, limit)
    return text[: cut if cut > limit // 2 else limit].rstrip() + "\n[…text truncated…]"


def system_prompt(ocr_text: str, answer_length: str = "short", target_language: str = "English") -> str:
    """System prompt with rules and the (truncated) OCR text."""
    return SYSTEM_TEMPLATE.format(words=WORD_LIMITS.get(answer_length, 60), target=target_language,
                                  ocr=truncate_ocr(ocr_text) if ocr_text.strip() else NO_OCR_TEXT)
