"""Shared fixtures: isolate the app dir for every test."""

import sys
from pathlib import Path

from datetime import datetime

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Point BOX_BOX_HOME at a temp dir so tests never touch ~/.box_box."""
    monkeypatch.setenv("BOX_BOX_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def make_session():
    """Build a Session over a 400x300 (logical) capture at scale 2 with fake engines."""
    from capture import Capture, Rect
    from config import Settings
    from tools.base import Engines, Session

    from tests.fakes import FakeOcr, FakeTranslator, FakeVision

    def build(rect=Rect(50, 50, 200, 100), ocr=None, translator=None, vision=None, settings=None):
        cap = Capture(Image.new("RGB", (800, 600), "white"), Rect(0, 0, 400, 300), 2.0, datetime(2026, 1, 1))
        copied = []
        session = Session(cap, rect, settings or Settings(), Engines(ocr or FakeOcr(), translator or FakeTranslator(),
                                                                       vision or FakeVision()), copied.append)
        session.copied = copied
        return session

    return build
