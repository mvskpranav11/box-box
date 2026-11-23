"""The four BOX BOX tools. Each has name, description, input_schema and run()."""

from __future__ import annotations

from tools.base import Tool
from tools.copy_to_clipboard import CopyToClipboardTool
from tools.describe_image import DescribeImageTool
from tools.read_text import ReadTextTool
from tools.translate import TranslateTool

READ_TEXT = ReadTextTool()
TRANSLATE = TranslateTool()
DESCRIBE_IMAGE = DescribeImageTool()
COPY_TO_CLIPBOARD = CopyToClipboardTool()

ALL_TOOLS: dict[str, Tool] = {t.name: t for t in (READ_TEXT, TRANSLATE, DESCRIBE_IMAGE, COPY_TO_CLIPBOARD)}


def get_tool(name: str) -> Tool | None:
    """Look up a tool by name."""
    return ALL_TOOLS.get(name)
