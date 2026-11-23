"""Bring-your-own-key handling: OS keychain storage, dev fallback, validation.

The key is never logged, printed, or written to settings.json.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

import anthropic
import keyring
from keyring.errors import KeyringError, PasswordDeleteError

log = logging.getLogger(__name__)

KEYRING_SERVICE = "box_box"
KEYRING_USER = "anthropic_api_key"
ENV_VAR = "ANTHROPIC_API_KEY"
CONSOLE_URL = "https://console.anthropic.com/settings/keys"


class KeySource(Enum):
    """Where the active key came from."""

    KEYCHAIN = "keychain"
    ENV = "env (dev only)"


class KeyStatus(Enum):
    """Outcome of validating a key."""

    VALID = "valid"
    INVALID = "invalid"
    NETWORK_ERROR = "network_error"
    OTHER_ERROR = "other_error"


@dataclass(frozen=True)
class ValidationResult:
    """Validation outcome plus a user-facing message."""

    status: KeyStatus
    message: str

    @property
    def ok(self) -> bool:
        return self.status is KeyStatus.VALID


def load_saved_key() -> str | None:
    """Return the key stored in the OS keychain, or None."""
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER) or None
    except KeyringError as exc:
        log.warning("Keychain read failed: %s", type(exc).__name__)
        return None


def save_key(key: str) -> None:
    """Store the key in the OS keychain."""
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key.strip())
    log.info("API key saved to keychain")


def delete_key() -> None:
    """Remove the key from the OS keychain (no error if absent)."""
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except PasswordDeleteError:
        pass


def env_fallback_key() -> str | None:
    """Return ANTHROPIC_API_KEY from the environment or .env (development only)."""
    try:
        from dotenv import load_dotenv

        load_dotenv(override=False)
    except ImportError:
        pass
    value = os.environ.get(ENV_VAR, "").strip()
    return value or None


def get_api_key() -> tuple[str, KeySource] | None:
    """Return the active key and its source: keychain first, then env fallback."""
    saved = load_saved_key()
    if saved:
        return saved, KeySource.KEYCHAIN
    env_key = env_fallback_key()
    if env_key:
        return env_key, KeySource.ENV
    return None


def validate_key(
    key: str,
    client_factory: Callable[..., Any] = anthropic.Anthropic,
    timeout: float = 15.0,
) -> ValidationResult:
    """Check a key with a minimal authenticated call (list one model; costs no tokens)."""
    key = key.strip()
    if not key:
        return ValidationResult(KeyStatus.INVALID, "Please paste your API key.")
    try:
        client = client_factory(api_key=key, max_retries=1, timeout=timeout)
        client.models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return ValidationResult(KeyStatus.INVALID, "That key was rejected by Anthropic. Check it and try again.")
    except (anthropic.APIConnectionError, anthropic.APITimeoutError):
        return ValidationResult(KeyStatus.NETWORK_ERROR, "Couldn't reach Anthropic. Check your internet connection.")
    except anthropic.APIStatusError as exc:
        return ValidationResult(KeyStatus.OTHER_ERROR, f"Anthropic returned an error (HTTP {exc.status_code}).")
    except Exception as exc:  # noqa: BLE001 - never crash the dialog
        log.exception("Unexpected error validating key")
        return ValidationResult(KeyStatus.OTHER_ERROR, f"Unexpected error: {type(exc).__name__}")
    return ValidationResult(KeyStatus.VALID, "Key is valid.")
