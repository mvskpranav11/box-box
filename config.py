"""User settings for BOX BOX, stored as JSON in ~/.box_box/settings.json.

Ollama model names live here too; nothing secret is stored (the app is offline).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

VALID_MODES = ("box", "full")
VALID_ANSWER_LENGTHS = ("short", "detailed")
DEFAULT_AGENT_MODEL = "qwen2.5:3b"
DEFAULT_VISION_MODEL = "qwen2.5vl:3b"  # better at specific questions; "moondream" is faster
DEFAULT_TARGET_LANGUAGE = "English"
# Text scripts OCR can read; "default" = the bundled model (Latin, Chinese, Japanese). Details
# (labels, model files) live in tools/read_text.py.
OCR_SCRIPTS = ("default", "cyrillic", "korean", "arabic", "devanagari", "el", "th")


def app_dir() -> Path:
    """Return the app data directory (overridable with BOX_BOX_HOME for dev/tests)."""
    override = os.environ.get("BOX_BOX_HOME")
    return Path(override).expanduser() if override else Path.home() / ".box_box"


def settings_path() -> Path:
    """Return the path of settings.json."""
    return app_dir() / "settings.json"


def is_macos(platform: str | None = None) -> bool:
    """True when running on macOS (or when `platform` names darwin)."""
    return (platform or sys.platform) == "darwin"


def default_hotkey(platform: str | None = None) -> str:
    """Default global hotkey for the OS: same physical keys, OS-native names."""
    return "ctrl+option+b" if is_macos(platform) else "ctrl+alt+b"


@dataclass
class Settings:
    """All user-editable settings. Field defaults are the shipped defaults."""

    voice_reply: bool = False
    default_mode: str = "box"
    hotkey: str = field(default_factory=default_hotkey)
    target_language: str = DEFAULT_TARGET_LANGUAGE
    agent_model: str = DEFAULT_AGENT_MODEL
    vision_model: str = DEFAULT_VISION_MODEL
    answer_length: str = "short"
    ocr_script: str = "default"
    voice_by_language: bool = True


def _coerce(name: str, value: Any, default: Any) -> Any:
    """Return `value` if it is valid for setting `name`, else `default`."""
    if type(value) is not type(default):
        return default
    if name == "default_mode" and value not in VALID_MODES:
        return default
    if name == "ocr_script" and value not in OCR_SCRIPTS:
        return default
    if name == "answer_length" and value not in VALID_ANSWER_LENGTHS:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    return value


def settings_from_dict(data: dict[str, Any]) -> Settings:
    """Build Settings from a dict, ignoring unknown keys and fixing bad values."""
    defaults = Settings()
    values = {}
    for f in fields(Settings):
        default = getattr(defaults, f.name)
        if f.name in data:
            fixed = _coerce(f.name, data[f.name], default)
            if fixed is not data[f.name]:
                log.warning("Invalid value for setting %r; using default", f.name)
            values[f.name] = fixed
        else:
            values[f.name] = default
    return Settings(**values)


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from disk; return defaults if the file is missing or corrupt."""
    path = path or settings_path()
    if not path.exists():
        return Settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Could not read %s (%s); using defaults", path, exc)
        return Settings()
    if not isinstance(data, dict):
        log.warning("Settings file %s is not a JSON object; using defaults", path)
        return Settings()
    return settings_from_dict(data)


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Write settings to disk atomically."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    tmp.replace(path)
