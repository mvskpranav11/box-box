"""First-run / on-failure checks: is Ollama running, are the needed models pulled, and is
there an Argos language pack into the target language? Plus the one-time language-pack
download (with progress) that the Translate chip offers.

The check logic is plain Python with clients passed in, so tests use fakes.
`SetupCheckWorker` runs the checks off the UI thread.
"""

from __future__ import annotations

import json
import logging
import ssl
import tempfile
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Protocol

from PySide6.QtCore import QThread, Signal

from config import Settings

log = logging.getLogger(__name__)

OLLAMA_TIMEOUT_S = 5.0
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"


class OllamaLister(Protocol):
    """The part of `ollama.Client` the check needs."""

    def list(self) -> Any: ...


@dataclass(frozen=True)
class SetupProblem:
    """One thing that is wrong, plus how the user fixes it."""

    title: str
    fix: str


@dataclass(frozen=True)
class SetupReport:
    """Result of a setup check. `ok` is True when there are no problems."""

    problems: tuple[SetupProblem, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.problems


def normalize_model_name(name: str) -> str:
    """Ollama treats a name without a tag as ':latest' (moondream == moondream:latest)."""
    name = name.strip().lower()
    return name if ":" in name else f"{name}:latest"


def installed_model_names(response: Any) -> list[str]:
    """Extract model names from an `ollama.Client.list()` response (object or dict form)."""
    models = getattr(response, "models", None)
    if models is None and isinstance(response, dict):
        models = response.get("models", [])
    names: list[str] = []
    for m in models or []:
        name = getattr(m, "model", None)
        if name is None and isinstance(m, dict):
            name = m.get("model") or m.get("name")
        if name:
            names.append(str(name))
    return names


def missing_models(required: Iterable[str], installed: Iterable[str]) -> list[str]:
    """Return the required model names that are not installed (order kept, no duplicates)."""
    have = {normalize_model_name(n) for n in installed}
    missing: list[str] = []
    for name in required:
        if normalize_model_name(name) not in have and name not in missing:
            missing.append(name)
    return missing


def required_models(settings: Settings) -> list[str]:
    """Models BOX BOX needs: the agent model and the vision model (both from settings)."""
    return [settings.agent_model, settings.vision_model]


def ollama_down_problem() -> SetupProblem:
    """The problem reported when Ollama can't be reached."""
    return SetupProblem(
        "Ollama is not running",
        f"Open the Ollama app (or run `ollama serve`). Not installed? Get it from "
        f"{OLLAMA_DOWNLOAD_URL}",
    )


def check_setup(client: OllamaLister, models: Iterable[str]) -> SetupReport:
    """Check that Ollama answers and every model in `models` is pulled."""
    try:
        response = client.list()
    except ConnectionError:
        return SetupReport((ollama_down_problem(),))
    except Exception as exc:  # noqa: BLE001 - any client/HTTP error means "can't use Ollama"
        log.warning("Ollama check failed: %s", exc)
        return SetupReport((SetupProblem(
            "Could not talk to Ollama", f"Restart the Ollama app and try again ({exc}).",
        ),))
    problems = tuple(
        SetupProblem(f"Model {name} is not installed", f"Run: ollama pull {name}")
        for name in missing_models(models, installed_model_names(response))
    )
    return SetupReport(problems)


# ---------- language packs ----------

PACK_USER_AGENT = "box-box/0.3"  # the pack server rejects Python's default User-Agent
DOWNLOAD_CHUNK = 1 << 18


def can_translate_into(target: str, pairs: set[tuple[str, str]]) -> bool:
    """True if at least one installed route ends in `target` (directly or via English)."""
    if any(dst == target for _src, dst in pairs):
        return True
    return target != "en" and ("en", target) in pairs


def language_pack_problem(target: str, pairs: set[tuple[str, str]]) -> SetupProblem | None:
    """A problem if nothing can be translated into the target language yet."""
    if can_translate_into(target, pairs):
        return None
    return SetupProblem(
        "No translation language packs installed",
        "Press Translate once and BOX BOX will offer to download the pack "
        "(about 60–300 MB per language, one time only).",
    )


def ssl_context() -> ssl.SSLContext:
    """Certificates from certifi (python.org builds on macOS ship without system certs)."""
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _open(url: str, timeout: float = 60.0) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": PACK_USER_AGENT})
    return urllib.request.urlopen(request, context=ssl_context(), timeout=timeout)


def find_pack(index: list[dict[str, Any]], source: str, target: str) -> dict[str, Any] | None:
    """The newest index entry for source -> target, if any."""
    matches = [p for p in index if p.get("from_code") == source and p.get("to_code") == target
               and p.get("links")]
    return max(matches, key=lambda p: version_key(str(p.get("package_version", "")))) if matches else None


def version_key(version: str) -> tuple[int, ...]:
    """'1.10' > '1.9' (numeric, not text, comparison)."""
    return tuple(int(part) if part.isdigit() else 0 for part in version.split("."))


def download_file(url: str, dest: Path, progress: Callable[[int], None],
                  should_stop: Callable[[], bool]) -> None:
    """Download with percent progress; stops (and deletes the file) if should_stop()."""
    with _open(url) as response, open(dest, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while chunk := response.read(DOWNLOAD_CHUNK):
            if should_stop():
                out.close()
                dest.unlink(missing_ok=True)
                raise InterruptedError("Download cancelled")
            out.write(chunk)
            done += len(chunk)
            progress(int(done * 100 / total) if total else -1)


def sentence_model_lang(source: str, available: Iterable[str]) -> str:
    """MiniSBD model name Argos will use for `source` (same mapping/fallback as Argos)."""
    from argostranslate.sbd import MiniSBDSentencizer

    lang = MiniSBDSentencizer.LANGUAGE_CODE_MAPPING.get(source, source)
    return lang if lang in set(available) else "en"


def ensure_sentence_model(source: str, should_stop: Callable[[], bool] = lambda: False) -> Path:
    """Make sure Argos' MiniSBD sentence-splitter model for `source` is on disk.

    MiniSBD downloads with urllib's default SSL settings, which fail on python.org builds
    (no system certificates), so we fetch the file ourselves (certifi + User-Agent).
    Cheap no-op when the file already exists.
    """
    from argostranslate import sbd  # noqa: F401 - sets minisbd's cache dir to Argos' data dir
    from minisbd import models

    lang = sentence_model_lang(source, models.list_models())
    filename = models.MODELS[lang]
    dest = Path(models.cache_dir) / Path(filename).name
    if dest.is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    Path(str(dest) + ".lock").unlink(missing_ok=True)  # stale lock from a failed MiniSBD download
    tmp = dest.with_suffix(dest.suffix + ".part")
    download_file(models.REPO_URL + filename, tmp, lambda _pct: None, should_stop)
    tmp.replace(dest)
    log.info("Downloaded sentence model %s", dest.name)
    return dest


def download_language_pack(source: str, target: str, progress: Callable[[int], None],
                           should_stop: Callable[[], bool]) -> str:
    """Fetch the Argos index, download and install source -> target. Returns a status line."""
    import tools.translate  # noqa: F401 - sets ARGOS_CHUNK_TYPE before Argos loads
    import argostranslate.package as argos_package
    import argostranslate.settings as argos_settings

    with _open(argos_settings.remote_package_index, timeout=30) as response:
        raw = response.read()
    index = json.loads(raw)
    Path(argos_settings.local_package_index).parent.mkdir(parents=True, exist_ok=True)
    Path(argos_settings.local_package_index).write_bytes(raw)
    entry = find_pack(index, source, target)
    if entry is None:
        raise LookupError(f"No language pack exists for {source} -> {target}")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pack.argosmodel"
        download_file(entry["links"][0], path, progress, should_stop)
        progress(-1)
        argos_package.install_from_path(path)
    ensure_sentence_model(source, should_stop)
    log.info("Installed language pack %s -> %s (v%s)", source, target, entry.get("package_version"))
    return f"Installed {source} → {target}"


# ---------- speech model (Whisper) ----------

WHISPER_REPO_URL = "https://huggingface.co/Systran/faster-whisper-base/resolve/main/"
WHISPER_FILES = ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin")  # model.bin last (largest)


def speech_model_problem(present: bool) -> SetupProblem | None:
    """A problem if the Whisper model has not been downloaded yet."""
    if present:
        return None
    return SetupProblem("Speech model not downloaded",
                        "Hold Space (or the mic button) once and BOX BOX will offer the one-time "
                        "download (about 145 MB). Typing works without it.")


def download_speech_model(dest: Path, progress: Callable[[int], None],
                          should_stop: Callable[[], bool]) -> str:
    """Download faster-whisper base into `dest` (certifi + progress). Returns a status line."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in WHISPER_FILES:
        target = dest / name
        if target.is_file():
            continue
        part = target.with_suffix(target.suffix + ".part")
        report = progress if name == "model.bin" else (lambda _pct: None)
        download_file(WHISPER_REPO_URL + name, part, report, should_stop)
        part.replace(target)
    log.info("Speech model downloaded to %s", dest)
    return "Speech model ready"


# ---------- first-run checklist (setup window) ----------

MAC_PANES = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "input": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
}
MODEL_SIZES = {"qwen2.5:3b": "1.9 GB", "qwen2.5vl:3b": "3.2 GB", "moondream": "1.7 GB"}


@dataclass(frozen=True)
class SetupItem:
    """One row of the setup checklist. ok=None means "can't tell yet"."""

    key: str
    label: str
    ok: bool | None
    detail: str
    action: str = ""  # "url:<url>", "pull:<model>", "speech", "pack:<target>", "panes:<a>,<b>"
    action_label: str = ""


@dataclass(frozen=True)
class SetupFacts:
    """Everything the checklist needs, gathered off the UI thread (or faked in tests)."""

    ollama_ok: bool
    installed_models: tuple[str, ...]
    agent_model: str
    vision_model: str
    target: str  # Argos language code
    target_name: str
    pairs: frozenset[tuple[str, str]]
    speech_present: bool
    is_mac: bool
    accessibility: bool | None = None
    screen_recording: bool | None = None
    ocr_script: str = "default"
    ocr_script_present: bool = True


def model_item(key: str, label: str, model: str, facts: SetupFacts) -> SetupItem:
    if not facts.ollama_ok:
        return SetupItem(key, label, None, f"{model}: start Ollama first")
    if not missing_models([model], facts.installed_models):
        return SetupItem(key, label, True, f"{model} installed")
    size = MODEL_SIZES.get(model) or MODEL_SIZES.get(model.split(":")[0], "")
    return SetupItem(key, label, False, f"{model} is not installed" + (f" ({size})" if size else ""),
                     f"pull:{model}", "Download")


def setup_items(facts: SetupFacts) -> list[SetupItem]:
    """The checklist rows, in the order the user should fix them."""
    items = [
        SetupItem("ollama", "Ollama", True, "Running") if facts.ollama_ok else
        SetupItem("ollama", "Ollama", False, "Not running. Open the Ollama app, or install it.",
                  f"url:{OLLAMA_DOWNLOAD_URL}", "Get Ollama"),
        model_item("agent_model", "Agent model", facts.agent_model, facts),
        model_item("vision_model", "Image model", facts.vision_model, facts),
    ]
    if can_translate_into(facts.target, set(facts.pairs)):
        items.append(SetupItem("language", "Translation", True, f"Can translate into {facts.target_name}"))
    else:
        items.append(SetupItem("language", "Translation", False,
                               f"No language pack into {facts.target_name} yet (60–300 MB each)",
                               f"pack:{facts.target}", "Choose language…"))
    if facts.ocr_script != "default":
        from tools.read_text import SCRIPT_LABELS

        label = SCRIPT_LABELS.get(facts.ocr_script, facts.ocr_script)
        items.append(SetupItem("ocr_script", "Text script", True, f"{label} model ready")
                     if facts.ocr_script_present else
                     SetupItem("ocr_script", "Text script", False, f"{label} model not downloaded (about 8 MB)",
                               f"ocrscript:{facts.ocr_script}", "Download"))
    items.append(SetupItem("speech", "Speech model", True, "Whisper base ready") if facts.speech_present else
                 SetupItem("speech", "Speech model", False, "Not downloaded (about 145 MB). Typing works without it.",
                           "speech", "Download"))
    if facts.is_mac:
        items += [
            SetupItem("hotkey_permission", "Hotkey permission", facts.accessibility,
                      "Accessibility + Input Monitoring allowed" if facts.accessibility else
                      "Allow the app you start BOX BOX from (e.g. Terminal) in Accessibility AND "
                      "Input Monitoring, then restart BOX BOX.",
                      "" if facts.accessibility else "panes:accessibility,input", "Open Settings"),
            SetupItem("screen_permission", "Screen Recording", facts.screen_recording,
                      "Allowed" if facts.screen_recording else
                      "Allow the app you start BOX BOX from in Screen Recording, then restart BOX BOX.",
                      "" if facts.screen_recording else "panes:screen", "Open Settings"),
            SetupItem("mic_permission", "Microphone", None,
                      "macOS asks the first time you hold Space to talk.", "panes:microphone", "Open Settings"),
        ]
    return items


def setup_complete(items: list[SetupItem]) -> bool:
    """True when nothing is marked as a problem (unknowns don't block)."""
    return all(item.ok is not False for item in items)


def pull_model(client: Any, model: str, progress: Callable[[int], None],
               should_stop: Callable[[], bool]) -> str:
    """`ollama pull` with percent progress (largest layer). Returns a status line."""
    for part in client.pull(model, stream=True):
        if should_stop():
            raise InterruptedError("Download cancelled")
        total, done = getattr(part, "total", None), getattr(part, "completed", None)
        if total and done is not None:
            progress(int(done * 100 / total))
    log.info("Pulled model %s", model)
    return f"{model} installed"


def gather_facts(settings: Settings, client_factory: Callable[[], OllamaLister] | None = None) -> SetupFacts:
    """Collect the checklist facts (blocking: run in a worker)."""
    import sys

    client_factory = client_factory or default_client_factory
    from tools.translate import language_name, resolve_language
    from voice_input import whisper_model_present

    try:
        installed = tuple(installed_model_names(client_factory().list()))
        ollama_ok = True
    except Exception:  # noqa: BLE001 - any failure = Ollama not usable
        installed, ollama_ok = (), False
    target = resolve_language(settings.target_language) or "en"
    is_mac = sys.platform == "darwin"
    accessibility = screen = None
    if is_mac:
        from capture import has_screen_capture_permission
        from hotkey import accessibility_trusted

        accessibility, screen = accessibility_trusted(), has_screen_capture_permission()
    from tools.read_text import script_model_present

    return SetupFacts(ollama_ok, installed, settings.agent_model, settings.vision_model, target,
                      language_name(target), frozenset(default_pairs_provider()), whisper_model_present(),
                      is_mac, accessibility, screen, settings.ocr_script,
                      script_model_present(settings.ocr_script))


# ---------- OCR script models ----------

def ocr_script_problem(script: str, present: bool) -> SetupProblem | None:
    if present or script == "default":
        return None
    from tools.read_text import SCRIPT_LABELS

    return SetupProblem(f"Text model for {SCRIPT_LABELS.get(script, script)} not downloaded",
                        "Open Setup… and press Download (about 8 MB, one time).")


def download_ocr_script(script: str, progress: Callable[[int], None], should_stop: Callable[[], bool]) -> str:
    """Download and checksum-verify a script's recognition model."""
    import hashlib

    from tools.read_text import SCRIPT_LABELS, script_model_path, script_model_source

    url, sha256 = script_model_source(script)
    dest = script_model_path(script)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    download_file(url, part, progress, should_stop)
    digest = hashlib.sha256(part.read_bytes()).hexdigest()
    if digest != sha256:
        part.unlink(missing_ok=True)
        raise ValueError("The downloaded text model failed its checksum; please try again.")
    part.replace(dest)
    log.info("OCR model for %s downloaded (%d KB)", script, dest.stat().st_size // 1024)
    return f"{SCRIPT_LABELS.get(script, script)} text model ready"


def format_report(report: SetupReport) -> str:
    """Human-readable message for a tray notification."""
    if report.ok:
        return "Ollama is running and all models are installed."
    return "\n".join(f"{p.title}. {p.fix}" for p in report.problems)


def default_client_factory() -> OllamaLister:
    """Create a real Ollama client with a short timeout."""
    import ollama

    return ollama.Client(timeout=OLLAMA_TIMEOUT_S)


def default_pairs_provider() -> set[tuple[str, str]]:
    """Installed Argos pairs (reads package metadata only)."""
    from tools.translate import argos_packages_dir, installed_pairs_on_disk

    return installed_pairs_on_disk(argos_packages_dir())


class SetupCheckWorker(QThread):
    """Runs the checks in a background thread and emits the report."""

    finished_check = Signal(object)  # SetupReport

    def __init__(
        self,
        models: list[str],
        client_factory: Callable[[], OllamaLister] = default_client_factory,
        parent: Any = None,
        target_language: str | None = None,
        pairs_provider: Callable[[], set[tuple[str, str]]] = default_pairs_provider,
        speech_model_present: Callable[[], bool] | None = None,
        ocr_script: str = "default",
    ) -> None:
        super().__init__(parent)
        self._models = models
        self._client_factory = client_factory
        self._target = target_language
        self._pairs_provider = pairs_provider
        self._speech_present = speech_model_present
        self._ocr_script = ocr_script

    def run(self) -> None:
        """Thread body: build the client, check, emit."""
        try:
            report = check_setup(self._client_factory(), self._models)
            if self._target:
                problem = language_pack_problem(self._target, self._pairs_provider())
                if problem:
                    report = SetupReport(report.problems + (problem,))
            if self._ocr_script != "default":
                from tools.read_text import script_model_present

                problem = ocr_script_problem(self._ocr_script, script_model_present(self._ocr_script))
                if problem:
                    report = SetupReport(report.problems + (problem,))
            if self._speech_present is not None:
                problem = speech_model_problem(self._speech_present())
                if problem:
                    report = SetupReport(report.problems + (problem,))
        except Exception as exc:  # noqa: BLE001 - never crash the app from the checker
            log.exception("Setup check crashed")
            report = SetupReport((SetupProblem("Setup check failed", str(exc)),))
        if not self.isInterruptionRequested():
            self.finished_check.emit(report)
