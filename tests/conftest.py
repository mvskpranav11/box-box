"""Shared fixtures: isolate the app dir and keychain for every test."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Point BOX_BOX_HOME at a temp dir and drop any real API key from the env."""
    monkeypatch.setenv("BOX_BOX_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return tmp_path / "home"


@pytest.fixture
def fake_keyring(monkeypatch):
    """In-memory keyring so tests never touch the real keychain."""
    import keyring
    from keyring.errors import PasswordDeleteError

    store: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get((s, u)))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, p: store.__setitem__((s, u), p))

    def delete(s, u):
        if (s, u) not in store:
            raise PasswordDeleteError("missing")
        del store[(s, u)]

    monkeypatch.setattr(keyring, "delete_password", delete)
    return store
