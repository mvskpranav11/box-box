"""Shared fixtures: isolate the app dir for every test."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Point BOX_BOX_HOME at a temp dir so tests never touch ~/.box_box."""
    monkeypatch.setenv("BOX_BOX_HOME", str(tmp_path / "home"))
    return tmp_path / "home"
