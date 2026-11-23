import json
from pathlib import Path

import scripts.eval as ev

ROOT = Path(__file__).resolve().parent.parent


def test_check_passes_and_fails():
    assert ev.check({"tools": ["translate"], "contains_any": ["train"]}, "The train leaves.", ["translate"],
                    {}, [], 3.0) == []
    fails = ev.check({"tools": [], "clipboard_contains": "train", "max_seconds": 5}, "x", ["describe_image"],
                     {}, ["tren"], 9.0)
    assert len(fails) == 3


def test_check_language_and_no_text():
    assert ev.check({"language": "es"}, "", [], {"source": "fr"}, [], 1) == ["language fr != es"]
    assert ev.check({"no_text": True}, ev.NO_TEXT, [], {}, [], 1) == []


def test_cases_file_is_valid():
    doc = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in doc["cases"]]
    assert len(ids) == len(set(ids)) and len(ids) >= 20
    for c in doc["cases"]:
        assert c["action"] in ("copy", "translate", "describe", "ask")
        assert c.get("optional") or (ROOT / c["image"]).exists(), c["image"]
        if c["action"] == "ask":
            assert c["questions"]
