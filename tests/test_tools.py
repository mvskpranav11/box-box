import pytest

import tools
from tests.fakes import FakeTranslator, FakeVision
from tools.base import Cancelled, ToolResult, run_tool, validate_args
from tools.copy_to_clipboard import copy_summary
from tools.describe_image import DEFAULT_PROMPT, build_prompt, trim_to_sentence
from tools.translate import (
    detect_language,
    installed_pairs_on_disk,
    missing_pairs,
    plan_route,
    resolve_language,
)


# ---------- schemas ----------

@pytest.mark.parametrize("tool", list(tools.ALL_TOOLS.values()), ids=lambda t: t.name)
def test_tool_definitions_are_well_formed(tool):
    d = tool.definition()
    assert d["type"] == "function" and d["function"]["name"] == tool.name
    params = d["function"]["parameters"]
    assert params["type"] == "object" and set(params["required"]) <= set(params["properties"])
    assert tool.description


def test_validate_args():
    schema = tools.TRANSLATE.input_schema
    assert validate_args(schema, {"text": "hola"}) == []
    assert validate_args(schema, {}) == []  # text optional: defaults to the OCR text
    assert validate_args(tools.COPY_TO_CLIPBOARD.input_schema, {}) == ["missing required field 'text'"]
    assert validate_args(schema, {"text": 3}) == ["field 'text' must be string"]
    assert validate_args(schema, {"text": "x", "colour": "red"}) == ["unknown field 'colour'"]
    assert validate_args(schema, "nope") == ["arguments must be a JSON object"]
    enum_schema = {"type": "object", "properties": {"what": {"type": "string", "enum": ["a", "b"]}}}
    assert validate_args(enum_schema, {"what": "c"}) == ["field 'what' must be one of a, b"]


def test_run_tool_rejects_invalid_and_catches_errors(make_session):
    s = make_session()
    assert run_tool(tools.COPY_TO_CLIPBOARD, {}, s).ok is False
    boom = make_session(vision=FakeVision(error=RuntimeError("Ollama is not running")))
    result = run_tool(tools.DESCRIBE_IMAGE, {}, boom)
    assert not result.ok and "Ollama is not running" in result.text


def test_run_tool_propagates_cancel(make_session):
    s = make_session()
    s.cancel()
    with pytest.raises(Cancelled):
        run_tool(tools.READ_TEXT, {}, s)


# ---------- copy ----------

def test_copy_only_payload(make_session):
    s = make_session()
    result = run_tool(tools.COPY_TO_CLIPBOARD, {"text": "  line one\nline two\n"}, s)
    assert s.copied == ["line one\nline two"]
    assert result.text == "Copied (2 lines)\nline one" and result.data["lines"] == 2


def test_copy_summary_truncates():
    count, preview = copy_summary("x" * 100)
    assert count == 1 and len(preview) == 60 and preview.endswith("…")


def test_copy_empty_fails(make_session):
    s = make_session()
    assert not run_tool(tools.COPY_TO_CLIPBOARD, {"text": "  "}, s).ok and s.copied == []


# ---------- translate ----------

def test_resolve_language():
    assert resolve_language("English") == "en"
    assert resolve_language("fr") == "fr"
    assert resolve_language(" spanish ") == "es"
    assert resolve_language("Klingon") is None


def test_plan_route():
    pairs = {("es", "en"), ("en", "fr")}
    assert plan_route("es", "en", pairs) == [("es", "en")]
    assert plan_route("es", "fr", pairs) == [("es", "en"), ("en", "fr")]
    assert plan_route("de", "en", pairs) is None


def test_missing_pairs():
    assert missing_pairs("de", "en", set()) == [("de", "en")]
    assert missing_pairs("es", "fr", {("es", "en")}) == [("en", "fr")]


@pytest.mark.parametrize("text,code", [
    ("Hola, ¿cómo estás? Esto es una prueba de traducción.", "es"),
    ("Bonjour tout le monde, le menu du jour est délicieux.", "fr"),
    ("The quick brown fox jumps over the lazy dog.", "en"),
    ("Guten Morgen, wie geht es Ihnen heute?", "de"),
])
def test_detect_language(text, code):
    assert detect_language(text)[0] == code


def test_detect_language_too_short():
    assert detect_language("12 3") is None


def test_translate_direct(make_session):
    tr = FakeTranslator(pairs=[("es", "en")], table={("Hola amigo, ¿cómo estás hoy?", "es", "en"): "Hello friend"})
    r = run_tool(tools.TRANSLATE, {"text": "Hola amigo, ¿cómo estás hoy?"}, make_session(translator=tr))
    assert r.ok and r.text == "Hello friend" and r.data["source"] == "es" and r.data["target"] == "en"


def test_translate_via_english(make_session):
    tr = FakeTranslator(pairs=[("es", "en"), ("en", "fr")])
    r = run_tool(tools.TRANSLATE, {"text": "Hola amigo, ¿cómo estás hoy?", "target_language": "French"},
                 make_session(translator=tr))
    assert r.ok and tr.calls == [("es", "en"), ("en", "fr")]


def test_translate_same_language(make_session):
    tr = FakeTranslator()
    r = run_tool(tools.TRANSLATE, {"text": "This sentence is already in English."}, make_session(translator=tr))
    assert r.ok and r.data["same_language"] and tr.calls == []


def test_translate_missing_pack(make_session):
    r = run_tool(tools.TRANSLATE, {"text": "Guten Morgen, wie geht es Ihnen heute?"},
                 make_session(translator=FakeTranslator(pairs=[])))
    assert not r.ok and r.data["missing"] == [["de", "en"]] and "German → English" in r.text


def test_translate_unknown_target(make_session):
    r = run_tool(tools.TRANSLATE, {"text": "hola amigo", "target_language": "Klingon"}, make_session())
    assert not r.ok and "Unknown language" in r.text


def test_installed_pairs_on_disk(tmp_path):
    (tmp_path / "translate-es_en").mkdir()
    (tmp_path / "translate-es_en" / "metadata.json").write_text('{"from_code": "es", "to_code": "en"}')
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "metadata.json").write_text("{nope")
    assert installed_pairs_on_disk(tmp_path) == {("es", "en")}
    assert installed_pairs_on_disk(tmp_path / "missing") == set()


# ---------- describe ----------

def test_describe_streams_and_uses_prompt(make_session):
    vision = FakeVision(tokens=("A grey ", "cat on a sofa."))
    tokens = []
    r = run_tool(tools.DESCRIBE_IMAGE, {"question": "What animal?"}, make_session(vision=vision), tokens.append)
    assert r.ok and r.text == "A grey cat on a sofa." and tokens == ["A grey ", "cat on a sofa."]
    assert vision.prompts == ["What animal?"]


def test_build_prompt_per_model():
    assert build_prompt(None) == DEFAULT_PROMPT and build_prompt("  ", "moondream:latest") == DEFAULT_PROMPT
    assert build_prompt(None, "qwen2.5vl:3b") == "Describe this image in two or three sentences."
    assert build_prompt("Which car is this?", "qwen2.5vl:3b") == "Which car is this?"


def test_trim_to_sentence():
    assert trim_to_sentence("A house. It has a red") == "A house."
    assert trim_to_sentence("A house.") == "A house."
    assert trim_to_sentence("no sentence end") == "no sentence end"


def test_describe_falls_back_when_moondream_is_silent(make_session):
    vision = FakeVision(tokens=("A red sports car on a road.",), answers={"Which car model is this?": ""})
    r = run_tool(tools.DESCRIBE_IMAGE, {"question": "Which car model is this?"}, make_session(vision=vision))
    assert vision.prompts == ["Which car model is this?", DEFAULT_PROMPT]
    assert r.ok and r.data["fallback"] and "A red sports car on a road." in r.text
    assert "could not answer the question directly" in r.text


def test_describe_no_fallback_when_answered(make_session):
    vision = FakeVision(tokens=("It is a red house with a roof.",))
    r = run_tool(tools.DESCRIBE_IMAGE, {"question": "What is in this image?"}, make_session(vision=vision))
    assert vision.prompts == ["What is in this image?"] and not r.data.get("fallback")
