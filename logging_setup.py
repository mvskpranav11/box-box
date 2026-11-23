"""Logging configuration: rotating file log + console, with API-key redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import app_dir

_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def redact(text: str) -> str:
    """Mask anything that looks like an Anthropic API key."""
    return _KEY_PATTERN.sub("sk-ant-***", text)


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts keys from the final line, including tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def log_file_path() -> Path:
    """Return the path of the main log file."""
    return app_dir() / "logs" / "box_box.log"


def setup_logging(level: int = logging.INFO) -> Path:
    """Configure the root logger. Returns the log file path."""
    path = log_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = RedactingFormatter(_FORMAT)

    file_handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    console_handler = logging.StreamHandler()
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(file_handler)
    root.addHandler(console_handler)
    # Third-party HTTP logs can include request details; keep them quiet.
    for noisy in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return path
