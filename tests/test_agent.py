import threading
import time

import pytest

from agent import (
    MAX_TOOL_STEPS,
    Agent,
    fix_translate_args,
    guard,
    names_language,
    wants_copy,
    wants_translation,
)
from llm import ChatChunk, ToolCall, same_model, unload_other_models
from prompts import MAX_OCR_CHARS, NO_OCR_TEXT, system_prompt, truncate_ocr
from tests.fakes import FakeOcr, FakeTranslator, FakeVision, RecordingIO, ScriptedProvider
from tools.base import Cancelled, OcrBox

SPANISH = "El tren sale a las ocho de la mañana. Por favor, compre su billete en la estación."


def ocr_with(text):
    return FakeOcr([OcrBox(text, 100, 60, 300, 90)]) if text else FakeOcr([])


@pytest.fixture
def run(make_session):
    def go(question, turns, ocr_text=SPANISH, translator=None, vision=None, session=None, max_steps=MAX_TOOL_STEPS):
        s = session or make_session(ocr=ocr_with(ocr_text), translator=translator or FakeTranslator(
            table={(SPANISH, "es", "en"): "The train leaves at eight. Please buy your ticket."}),
            vision=vision)
        provider = ScriptedProvider(turns)
        io = RecordingIO()
        result = Agent(provider, s, max_steps=max_steps).run(question, io)
        return result, provider, io, s
    return go


# ---------- acceptance behaviours ----------

def test_translate_and_copy_chains_and_copies_translation(run):
    turns = [ToolCall("translate", {"text": "El tren sale a las", "target_language": "es"}),
             ToolCall("copy_to_clipboard", {"text": "The train leaves at eight. Please buy your ticket."}),
             "Translated and copied."]
    result, provider, io, s = run("translate this and copy it", turns)
    assert result.tools_used == ["translate", "copy_to_clipboard"]
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]
    assert io.steps[-1] == "Copied" and "Translating…" in io.steps
    assert result.text == "Translated and copied."
    tool_msgs = [m for m in provider.calls[1]["messages"] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "The train leaves at eight. Please buy your ticket."  # whole text, to English


def test_what_does_this_say_uses_no_tools_and_no_read_text_offered(run):
    result, provider, io, _ = run("what does this say?", ["It says the train leaves at eight."])
    assert result.tools_used == [] and result.steps == 0
    assert "read_text" not in provider.calls[0]["tools"]
    assert SPANISH in provider.calls[0]["messages"][0]["content"]  # OCR text in the system prompt
    assert "".join(io.tokens).strip() == "It says the train leaves at eight."
    assert io.phases[-1] == "ANSWERING"


def test_picture_question_uses_describe_image(run):
    turns = [ToolCall("describe_image", {"question": "What is in this picture?"}), "A red house."]
    result, _, io, _ = run("what is in this picture?", turns, ocr_text="", vision=FakeVision(("A red house.",)))
    assert result.tools_used == ["describe_image"] and "Looking at the image…" in io.steps


def test_read_text_offered_only_without_ocr(run):
    _, provider, _, _ = run("what does this say?", ["Nothing here."], ocr_text="")
    assert "read_text" in provider.calls[0]["tools"]


def test_stops_after_max_steps_then_answers_without_tools(run):
    turns = [ToolCall("describe_image", {})] * MAX_TOOL_STEPS + ["Final answer."]
    result, provider, _, _ = run("what is in this picture?", turns)
    assert result.steps == MAX_TOOL_STEPS and result.text == "Final answer."
    assert len(provider.calls) == MAX_TOOL_STEPS + 1
    assert provider.calls[-1]["tools"] is None  # final call has no tools


def test_only_first_parallel_call_runs(run):
    turns = [[ChatChunk("", [ToolCall("translate", {}), ToolCall("copy_to_clipboard", {"text": SPANISH})])],
             ToolCall("copy_to_clipboard", {"text": "The train leaves at eight. Please buy your ticket."}),
             "Done."]
    result, _, _, s = run("translate this and copy it", turns)
    assert result.tools_used == ["translate", "copy_to_clipboard"]
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]  # never the Spanish


# ---------- guards ----------

def test_unrequested_copy_is_blocked(run):
    turns = [ToolCall("copy_to_clipboard", {"text": SPANISH}), "It is about a train."]
    result, provider, _, s = run("what does this say?", turns)
    assert s.copied == [] and result.tools_used == [] and result.steps == 1
    assert "did not ask to copy" in provider.calls[1]["messages"][-1]["content"]


def test_unrequested_translate_is_blocked(run):
    turns = [ToolCall("translate", {}), "A train timetable notice."]
    result, _, _, _ = run("summarize this", turns)
    assert result.tools_used == []


def test_named_language_keeps_target(run, make_session):
    tr = FakeTranslator(pairs=[("es", "en"), ("en", "fr")])
    turns = [ToolCall("translate", {"text": "El tren sale", "target_language": "fr"}), "Voilà."]
    run("translate this to French", turns, translator=tr)
    assert tr.calls == [("es", "en"), ("en", "fr")]


def test_fix_translate_args():
    ocr = "Line one here.\nLine two here."
    assert fix_translate_args({"text": "line one", "target_language": "es"}, "translate this", ocr) == {}
    assert fix_translate_args({"target_language": "fr"}, "translate to French", ocr) == {"target_language": "fr"}
    assert fix_translate_args({"text": "Your previous answer"}, "translate it", ocr) == {"text": "Your previous answer"}


def test_intents():
    assert wants_copy("translate this and copy it") and wants_copy("put it on my clipboard")
    assert not wants_copy("what does this say?")
    assert wants_translation("translate this") and wants_translation("say it in German")
    assert not wants_translation("summarize this")
    assert names_language("in Spanish please") and not names_language("what is this")


def test_guard_passes_describe():
    args, refusal = guard(ToolCall("describe_image", {"question": "x"}), "what is this", "")
    assert args == {"question": "x"} and refusal is None


# ---------- invalid calls ----------

def test_invalid_call_retried_once_then_succeeds(run):
    turns = [ToolCall("translate", None), ToolCall("translate", {}), "Here it is."]
    result, provider, _, _ = run("translate this", turns)
    assert result.tools_used == ["translate"]
    assert "invalid" in provider.calls[1]["messages"][-1]["content"]


def test_two_invalid_calls_answer_without_tools(run):
    turns = [ToolCall("nope", {}), ToolCall("translate", {"colour": 1}), "Plain answer."]
    result, provider, _, _ = run("translate this", turns)
    assert result.tools_used == [] and result.text == "Plain answer."
    assert provider.calls[-1]["tools"] is None


def test_tool_call_as_text_is_invalid(run):
    turns = ['<tool_call>{"name": "translate"}</tool_call>', "Answer."]
    result, _, io, _ = run("translate this", turns)
    assert result.text == "Answer." and io.clears >= 1


def test_failing_tool_reported_to_model_not_crash(run):
    turns = [ToolCall("describe_image", {}), "Sorry, the image model is unavailable."]
    result, provider, _, _ = run("what is this picture", turns, vision=FakeVision(error=RuntimeError("Ollama is not running")))
    assert "Ollama is not running" in provider.calls[1]["messages"][-1]["content"]
    assert result.text.startswith("Sorry")


# ---------- follow-ups and cancellation ----------

def test_follow_up_reuses_history(run):
    _, _, _, s = run("what does this say?", ["It is about a train."])
    result, provider, _, _ = run("when does it leave?", ["At eight."], session=s)
    roles = [m["role"] for m in provider.calls[0]["messages"]]
    assert roles == ["system", "user", "assistant", "user"] and len(s.history) == 4


def test_cancel_mid_stream_stops_quickly(make_session):
    s = make_session(ocr=ocr_with(SPANISH))
    provider = ScriptedProvider([" ".join(["word"] * 500)], delay=0.01)
    errors = []

    def work():
        try:
            Agent(provider, s).run("what does this say?", RecordingIO())
        except Cancelled:
            errors.append("cancelled")

    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.1)
    start = time.perf_counter()
    s.cancel()
    t.join(2)
    assert not t.is_alive() and errors == ["cancelled"] and time.perf_counter() - start < 0.2


# ---------- prompts / llm helpers ----------

def test_system_prompt_rules_and_ocr():
    p = system_prompt("Hello", "short", "English")
    assert "at most 60 words" in p and "<ocr>\nHello\n</ocr>" in p
    assert "at most 150 words" in system_prompt("x", "detailed")
    assert NO_OCR_TEXT in system_prompt("  ")


def test_truncate_ocr():
    long = "\n".join(["line " * 20] * 100)
    out = truncate_ocr(long)
    assert len(out) <= MAX_OCR_CHARS + 30 and out.endswith("[…text truncated…]")
    assert truncate_ocr("short") == "short"


def test_unload_other_models():
    from types import SimpleNamespace

    class Client:
        def __init__(self):
            self.unloaded = []

        def ps(self):
            return SimpleNamespace(models=[SimpleNamespace(model="moondream:latest"),
                                           SimpleNamespace(model="qwen2.5:3b")])

        def generate(self, model, keep_alive):
            self.unloaded.append((model, keep_alive))

    c = Client()
    assert unload_other_models(c, "qwen2.5:3b") == ["moondream:latest"]
    assert c.unloaded == [("moondream:latest", 0)]
    assert same_model("moondream", "moondream:latest")


def test_copy_after_translate_uses_translation_even_if_model_passes_original(run):
    turns = [ToolCall("translate", {}), ToolCall("copy_to_clipboard", {"text": SPANISH}), "Done."]
    result, _, _, s = run("translate this and copy it", turns)
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]


def test_plain_copy_keeps_original(run):
    turns = [ToolCall("copy_to_clipboard", {"text": SPANISH}), "Copied."]
    _, _, _, s = run("copy the text", turns)
    assert s.copied == [SPANISH]
