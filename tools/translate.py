"""translate: detect the source language (langdetect) and translate offline with Argos,
going through English when there is no direct language pair.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from tools.base import Session, TokenSink, Tool, ToolResult

log = logging.getLogger(__name__)

# Argos' default sentence splitter (Stanza) downloads a resource list on every load, which
# breaks offline use. MiniSBD uses a small ONNX model cached once per language.
os.environ.setdefault("ARGOS_CHUNK_TYPE", "MINISBD")

PIVOT = "en"

LANGUAGES: dict[str, str] = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "pb": "Portuguese (Brazil)", "nl": "Dutch", "ru": "Russian",
    "uk": "Ukrainian", "pl": "Polish", "cs": "Czech", "sk": "Slovak", "sl": "Slovenian",
    "ro": "Romanian", "hu": "Hungarian", "bg": "Bulgarian", "el": "Greek", "tr": "Turkish",
    "sv": "Swedish", "da": "Danish", "nb": "Norwegian", "fi": "Finnish", "et": "Estonian",
    "lt": "Lithuanian", "lv": "Latvian", "ga": "Irish", "ca": "Catalan", "eu": "Basque",
    "gl": "Galician", "sq": "Albanian", "eo": "Esperanto", "zh": "Chinese",
    "zt": "Chinese (Traditional)", "ja": "Japanese", "ko": "Korean", "ar": "Arabic",
    "fa": "Persian", "he": "Hebrew", "hi": "Hindi", "bn": "Bengali", "ur": "Urdu",
    "ta": "Tamil", "th": "Thai", "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay",
    "tl": "Tagalog", "az": "Azerbaijani", "ky": "Kyrgyz",
}
LANGDETECT_TO_ARGOS = {"zh-cn": "zh", "zh-tw": "zt", "no": "nb"}
MIN_LETTERS_TO_DETECT = 3


class MissingPack(Exception):
    """A needed language pair is not installed."""

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        super().__init__(", ".join(f"{a}->{b}" for a, b in pairs))
        self.pairs = pairs


# ---------- pure helpers ----------

def language_name(code: str) -> str:
    return LANGUAGES.get(code, code)


def resolve_language(value: str) -> str | None:
    """Language code from a code or an English name ('French', 'fr'); None if unknown."""
    value = value.strip().lower()
    if value in LANGUAGES:
        return value
    for code, name in LANGUAGES.items():
        if name.lower() == value:
            return code
    return None


def to_argos_code(langdetect_code: str) -> str:
    return LANGDETECT_TO_ARGOS.get(langdetect_code, langdetect_code)


def plan_route(source: str, target: str, pairs: set[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """Hops to get from source to target with the installed pairs: direct, else via English."""
    if (source, target) in pairs:
        return [(source, target)]
    if PIVOT not in (source, target) and (source, PIVOT) in pairs and (PIVOT, target) in pairs:
        return [(source, PIVOT), (PIVOT, target)]
    return None


def missing_pairs(source: str, target: str, pairs: set[tuple[str, str]]) -> list[tuple[str, str]]:
    """The packs to download so source -> target works (direct if English is involved, else via English)."""
    if PIVOT in (source, target):
        return [(source, target)]
    return [p for p in ((source, PIVOT), (PIVOT, target)) if p not in pairs]


def detect_language(text: str) -> tuple[str, float] | None:
    """(argos code, probability) of the text's language, or None if it can't be told."""
    if sum(ch.isalpha() for ch in text) < MIN_LETTERS_TO_DETECT:
        return None
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException

    DetectorFactory.seed = 0  # deterministic results
    try:
        best = detect_langs(text)[0]
    except LangDetectException:
        return None
    return to_argos_code(best.lang), float(best.prob)


def installed_pairs_on_disk(packages_dir: Path) -> set[tuple[str, str]]:
    """(from, to) pairs of the Argos packages in `packages_dir` (reads metadata.json only)."""
    pairs: set[tuple[str, str]] = set()
    if not packages_dir.is_dir():
        return pairs
    for meta in packages_dir.glob("*/metadata.json"):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            pairs.add((data["from_code"], data["to_code"]))
        except (OSError, ValueError, KeyError):
            log.warning("Unreadable Argos package metadata: %s", meta)
    return pairs


def argos_packages_dir() -> Path:
    """Where Argos keeps installed packages (cheap import)."""
    import argostranslate.settings as argos_settings

    return Path(argos_settings.package_data_dir)


# ---------- engine ----------

class ArgosTranslator:
    """Offline translation with Argos. The heavy import happens on first use."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def installed_pairs(self) -> set[tuple[str, str]]:
        return installed_pairs_on_disk(argos_packages_dir())

    def reload(self) -> None:
        """Forget Argos' cached language list (call after installing a pack)."""
        import argostranslate.translate as at

        at.get_installed_languages.cache_clear()

    def translate(self, text: str, source: str, target: str) -> str:
        with self._lock:
            start = time.perf_counter()
            from setup_check import ensure_sentence_model

            try:
                ensure_sentence_model(source)  # no-op when present; repairs a failed install
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError("The sentence model for this language is missing and could not be "
                                   f"downloaded ({exc}). Connect to the internet once and try again.") from exc
            import argostranslate.translate as at

            languages = {lang.code: lang for lang in at.get_installed_languages()}
            if source not in languages or target not in languages:
                raise MissingPack([(source, target)])
            translation = languages[source].get_translation(languages[target])
            if translation is None:
                raise MissingPack([(source, target)])
            result = translation.translate(text)
            log.info("Argos %s->%s: %d chars in %.0f ms", source, target, len(text),
                     (time.perf_counter() - start) * 1000)
            return result


# ---------- tool ----------

class TranslateTool(Tool):
    name = "translate"
    description = ("Translate text into another language (offline). Detects the source language. "
                   "Omit text to translate all of the captured text; target_language defaults to "
                   "the user's setting.")
    input_schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Text to translate (default: all captured text)."},
            "target_language": {"type": "string",
                                "description": "Language name or code, e.g. 'English' or 'fr'."},
        },
        "required": [],
    }

    def run(self, args: dict[str, Any], session: Session, on_token: TokenSink | None) -> ToolResult:
        text: str = (args.get("text") or session.ocr_text()).strip()
        if not text:
            return ToolResult(False, "There is no text to translate.")
        wanted = args.get("target_language") or session.settings.target_language
        target = resolve_language(wanted)
        if target is None:
            return ToolResult(False, f"Unknown language: {wanted}")
        detected = detect_language(text)
        if detected is None:
            return ToolResult(False, "Couldn't tell which language this text is in.")
        source, prob = detected
        info = {"source": source, "source_name": language_name(source), "confidence": round(prob, 2),
                "target": target, "target_name": language_name(target)}
        if source == target:
            return ToolResult(True, text, {**info, "same_language": True})
        translator = session.engines.translator
        pairs = translator.installed_pairs()
        route = plan_route(source, target, pairs)
        if route is None:
            needed = missing_pairs(source, target, pairs)
            names = ", ".join(f"{language_name(a)} → {language_name(b)}" for a, b in needed)
            return ToolResult(False, f"Missing language pack: {names}.",
                              {**info, "missing": [list(p) for p in needed]})
        result = text
        for hop_source, hop_target in route:
            session.check()
            result = translator.translate(result, hop_source, hop_target)
        return ToolResult(True, result, {**info, "route": [list(p) for p in route]})
