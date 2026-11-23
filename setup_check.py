"""First-run / on-failure checks: is Ollama running, and are the needed models pulled?

The check logic is plain Python with the Ollama client passed in, so tests can use a
fake client. `SetupCheckWorker` runs it off the UI thread.
Language-pack checks (Argos) are added in Phase 3.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from PySide6.QtCore import QThread, Signal

from config import VISION_MODEL, Settings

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
    """Models BOX BOX needs: the agent model and the vision model."""
    return [settings.agent_model, VISION_MODEL]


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


def format_report(report: SetupReport) -> str:
    """Human-readable message for a tray notification."""
    if report.ok:
        return "Ollama is running and all models are installed."
    return "\n".join(f"{p.title}. {p.fix}" for p in report.problems)


def default_client_factory() -> OllamaLister:
    """Create a real Ollama client with a short timeout."""
    import ollama

    return ollama.Client(timeout=OLLAMA_TIMEOUT_S)


class SetupCheckWorker(QThread):
    """Runs `check_setup` in a background thread and emits the report."""

    finished_check = Signal(object)  # SetupReport

    def __init__(
        self,
        models: list[str],
        client_factory: Callable[[], OllamaLister] = default_client_factory,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self._models = models
        self._client_factory = client_factory

    def run(self) -> None:
        """Thread body: build the client, check, emit."""
        try:
            report = check_setup(self._client_factory(), self._models)
        except Exception as exc:  # noqa: BLE001 - never crash the app from the checker
            log.exception("Setup check crashed")
            report = SetupReport((SetupProblem("Setup check failed", str(exc)),))
        if not self.isInterruptionRequested():
            self.finished_check.emit(report)
