import json
from pathlib import Path

import pytest

from scripts.bench_metrics import cer, chrf, levenshtein, mentions_any, normalize, rate, summarize

ROOT = Path(__file__).resolve().parent.parent


def test_levenshtein():
    assert levenshtein("kitten", "sitting") == 3
    assert levenshtein("", "abc") == 3 and levenshtein("same", "same") == 0


def test_cer_ignores_spacing_and_case():
    assert cer("TOTAL 17.75", "TOTAL            17.75") == 0.0
    assert cer("Hello\nworld", "hello world") == 0.0
    assert cer("helo world", "hello world") == pytest.approx(1 / 11)
    assert cer("", "") == 0.0 and cer("x", "") == 1.0


def test_chrf():
    ref = "The train leaves at eight in the morning."
    assert chrf(ref, ref) == pytest.approx(100.0)
    good = chrf("The train departs at eight in the morning.", ref)
    bad = chrf("A cat sleeps on the sofa.", ref)
    assert 60 < good < 100 and bad < 40 and chrf("", ref) == 0.0


def test_helpers():
    assert normalize("  A\n b ") == "a b"
    assert mentions_any("It is RED.", ["red"]) and not mentions_any("blue", ["red"])
    assert rate([True, False, True, True]) == 75.0 and rate([]) == 0.0
    s = summarize([1, 2, 3, 4, 10])
    assert s["median"] == 3 and s["max"] == 10 and s["n"] == 5
    assert summarize([])["n"] == 0


def test_bench_cases_are_consistent():
    doc = json.loads((ROOT / "bench" / "cases.json").read_text(encoding="utf-8"))
    ids = {c["id"] for c in doc["cases"]}
    assert len(ids) == len(doc["cases"]) >= 70
    for c in doc["cases"]:
        assert (ROOT / c["image"]).exists(), c["image"]
        if c["kind"] == "paragraph" and c["lang"] != "en":
            assert c["en_ref"] and c["en_ref"] != c["text"]
    assert all(q["case"] in ids for q in doc["agent"]) and len(doc["agent"]) >= 30
    assert sum(len(c.get("vision", [])) for c in doc["cases"]) >= 30
    assert set(doc["long_paragraphs"]) <= ids


def test_plot_metric_functions_on_fake_results():
    from scripts import plot_benchmark as pb

    agent = {"swap_mb_start": 100, "swap_mb_end": 400, "peak_rss_mb": 900, "rows": [
        {"case": "a", "tools_ok": True, "answer_ok": True, "seconds": 2.0, "ollama": {"qwen2.5:3b": 2.0}},
        {"case": "b", "tools_ok": False, "answer_ok": True, "seconds": 4.0, "ollama": {"qwen2.5:3b": 2.0}},
        {"case": "c", "tools_ok": True, "answer_ok": False, "seconds": 9.0, "quality_only": True, "ollama": {}},
    ]}
    m = pb.agent_metrics(agent)
    assert m["Tool choice %"] == 50 and m["Answer correct %"] == 100 and m["Median s"] == 4.0
    assert m["Model GB"] == 2.0
    guards = {"rows": [{"case": "x", "type": "no_copy_requested", "unrequested_copy": True},
                       {"case": "y", "type": "no_copy_requested", "unrequested_copy": False},
                       {"case": "z", "type": "translate_copy", "right_payload": True}]}
    assert pb.guards_metrics(guards) == {"Unrequested copies %": 50.0, "Right payload copied %": 100.0}
    assert pb.fmt(1160) == "1160" and pb.fmt(3.03) == "3.03" and pb.fmt(79.6) == "79.6"


def test_translation_payload_rule():
    from scripts.benchmark import is_translation_payload

    src, ref = "El vuelo llega con veinte minutos de retraso.", "The flight is arriving twenty minutes late."
    assert is_translation_payload("The flight's 20 minutes late.", ref, src)  # correct, worded differently
    assert not is_translation_payload(src, ref, src)  # copied the original
    assert not is_translation_payload("", ref, src)
    assert not is_translation_payload("Late.", ref, src)  # a fragment is not the payload
