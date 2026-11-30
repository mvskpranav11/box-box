import threading
import time

import pytest

from agent import (
    MAX_TOOL_STEPS,
    Agent,
    agent_definition,
    copy_payload,
    guard,
    names_language,
    normalize_args,
    wants_copy,
    wants_translation,
)
import tools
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
    # The model still writes long text into the args sometimes: it is dropped / mapped.
    turns = [ToolCall("translate", {"text": "El tren sale a las", "target_language": "es"}),
             ToolCall("copy_to_clipboard", {"text": "whatever the model wrote"}),
             "this final call must not happen"]
    result, provider, io, s = run("translate this and copy it", turns)
    assert result.tools_used == ["translate", "copy_to_clipboard"]
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]
    assert io.steps[-1] == "Copied" and "Translating…" in io.steps
    assert result.text.startswith("Copied the translation (1 line)")
    assert len(provider.calls) == 2  # ends after the copy: no echoing final answer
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
    turns = [[ChatChunk("", [ToolCall("translate", {}), ToolCall("copy_to_clipboard", {"what": "text"})])],
             ToolCall("copy_to_clipboard", {"what": "text"})]
    result, provider, _, s = run("translate this and copy it", turns)
    assert result.tools_used == ["translate", "copy_to_clipboard"]
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]  # never the Spanish


def test_unrequested_copy_is_blocked(run):
    turns = [ToolCall("copy_to_clipboard", {"what": "text"}), "It is about a train."]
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


def test_agent_schemas_have_no_long_text_fields():
    tr = agent_definition(tools.TRANSLATE)["function"]["parameters"]
    cp = agent_definition(tools.COPY_TO_CLIPBOARD)["function"]["parameters"]
    assert set(tr["properties"]) == {"what", "target_language"} and tr["required"] == ["what"]
    assert tr["properties"]["what"]["enum"] == ["text", "answer"]
    assert set(cp["properties"]) == {"what"} and cp["properties"]["what"]["enum"] == ["translation", "text", "answer"]
    assert agent_definition(tools.DESCRIBE_IMAGE) == tools.DESCRIBE_IMAGE.definition()


def test_normalize_args():
    assert normalize_args("translate", {"text": "long…", "target_language": "fr"}, False) == {
        "what": "text", "target_language": "fr"}
    assert normalize_args("translate", {"what": "answer"}, False) == {"what": "answer"}
    assert normalize_args("copy_to_clipboard", {"text": "x"}, True) == {"what": "translation"}
    assert normalize_args("copy_to_clipboard", {}, False) == {"what": "text"}
    assert normalize_args("copy_to_clipboard", {"what": "Answer"}, False) == {"what": "answer"}


def test_copy_payload():
    assert copy_payload("text", "OCR", "", "", False) == ("OCR", "text")
    assert copy_payload("text", "OCR", "TR", "", True) == ("TR", "translation")
    assert copy_payload("text", "OCR", "TR", "", False) == ("OCR", "text")
    assert copy_payload("translation", "OCR", "", "", False)[0] is None
    assert copy_payload("answer", "OCR", "", "ANS", False) == ("ANS", "answer")


def test_intents():
    assert wants_copy("translate this and copy it") and wants_copy("put it on my clipboard")
    assert not wants_copy("what does this say?")
    assert wants_translation("translate this") and wants_translation("say it in German")
    assert not wants_translation("summarize this")
    assert names_language("in Spanish please") and not names_language("what is this")


def test_guard():
    args, refusal = guard(ToolCall("describe_image", {"question": "x"}), "what is this")
    assert args == {"question": "x"} and refusal is None
    args, _ = guard(ToolCall("translate", {"what": "text", "target_language": "es"}), "translate this")
    assert args == {"what": "text"}  # no language named -> settings target
    args, _ = guard(ToolCall("translate", {"what": "text", "target_language": "fr"}), "translate to French")
    assert args == {"what": "text", "target_language": "fr"}


def test_invalid_call_retried_once_then_succeeds(run):
    turns = [ToolCall("translate", None), ToolCall("translate", {}), "Here it is."]
    result, provider, _, _ = run("translate this", turns)
    assert result.tools_used == ["translate"]
    assert "invalid" in provider.calls[1]["messages"][-1]["content"]


def test_two_invalid_calls_answer_without_tools(run):
    turns = [ToolCall("nope", {}), ToolCall("describe_image", {"question": 5}), "Plain answer."]
    result, provider, _, _ = run("what is this picture", turns)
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
    assert not t.is_alive() and errors == ["cancelled"] and time.perf_counter() - start < 0.5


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


def test_copy_translation_before_translating_asks_model_to_translate_first(run):
    turns = [ToolCall("copy_to_clipboard", {"what": "translation"}), ToolCall("translate", {}),
             ToolCall("copy_to_clipboard", {"what": "translation"})]
    result, provider, _, s = run("translate this and copy it", turns)
    assert "no translation yet" in provider.calls[1]["messages"][-1]["content"].lower()
    assert s.copied == ["The train leaves at eight. Please buy your ticket."]


def test_plain_copy_keeps_original(run):
    result, _, _, s = run("copy the text", [ToolCall("copy_to_clipboard", {"what": "text"})])
    assert s.copied == [SPANISH] and result.text.startswith("Copied the text (1 line)")


def test_copy_previous_answer(run):
    _, _, _, s = run("summarize this", ["A train leaves at eight."])
    run("copy your answer", [ToolCall("copy_to_clipboard", {"what": "answer"})], session=s)
    assert s.copied == ["A train leaves at eight."]


def test_loading_status_and_is_loaded():
    from types import SimpleNamespace

    from llm import OllamaProvider, is_loaded

    class Client:
        def __init__(self, loaded):
            self.loaded = loaded

        def ps(self):
            return SimpleNamespace(models=[SimpleNamespace(model=m) for m in self.loaded])

        def generate(self, model, keep_alive):
            pass

        def chat(self, **kw):
            yield SimpleNamespace(message=SimpleNamespace(content="Hi", tool_calls=None))

    notes = []
    p = OllamaProvider("qwen2.5:3b", client_factory=lambda: Client([]))
    assert [c.content for c in p.chat_stream([], None, lambda: False, notes.append)] == ["Hi"]
    assert notes == ["Loading the model…"]
    notes.clear()
    p = OllamaProvider("qwen2.5:3b", client_factory=lambda: Client(["qwen2.5:3b"]))
    list(p.chat_stream([], None, lambda: False, notes.append))
    assert notes == [] and is_loaded(Client(["qwen2.5:3b"]), "qwen2.5:3b")




def test_translate_previous_answer(run):
    _, _, _, s = run("summarize this", ["Un tren sale a las ocho."])
    tr = s.engines.translator
    run("translate your answer", [ToolCall("translate", {"what": "answer"}), "Done."], session=s)
    assert ("es", "en") in tr.calls  # translated the answer, not the OCR text


def test_ollama_dies_mid_stream_gives_clear_message():
    import httpx
    from types import SimpleNamespace

    from llm import OLLAMA_STOPPED, OllamaProvider

    class Client:
        def ps(self):
            return SimpleNamespace(models=[SimpleNamespace(model="qwen2.5:3b")])

        def chat(self, **kw):
            yield SimpleNamespace(message=SimpleNamespace(content="The ", tool_calls=None))
            raise httpx.RemoteProtocolError("peer closed connection")

    p = OllamaProvider("qwen2.5:3b", client_factory=Client)
    try:
        list(p.chat_stream([], None, lambda: False))
        message = ""
    except RuntimeError as exc:
        message = str(exc)
    assert message == OLLAMA_STOPPED


def test_ollama_down_at_start_gives_clear_message():
    from types import SimpleNamespace

    from llm import OllamaProvider

    class Client:
        def ps(self):
            raise ConnectionError("refused")

        def chat(self, **kw):
            raise ConnectionError("refused")

    try:
        list(OllamaProvider("qwen2.5:3b", client_factory=Client).chat_stream([], None, lambda: False))
        message = ""
    except RuntimeError as exc:
        message = str(exc)
    assert message.startswith("Ollama is not running")


# ---------- ablation switches (benchmark) ----------

from agent import AgentOptions  # noqa: E402


def test_long_schemas_offer_text_fields_and_pass_model_text(make_session):
    s = make_session(ocr=ocr_with(SPANISH))
    provider = ScriptedProvider([ToolCall("copy_to_clipboard", {"text": "model wrote this"})])
    Agent(provider, s, options=AgentOptions(short_schemas=False)).run("copy the text", RecordingIO())
    assert "text" in provider.calls[0]["schemas"]["copy_to_clipboard"]["properties"]
    assert s.copied == ["model wrote this"]  # no payload substitution


def test_guards_off_lets_unrequested_copy_through(make_session):
    s = make_session(ocr=ocr_with(SPANISH))
    turns = [ToolCall("copy_to_clipboard", {"what": "text"})]
    Agent(ScriptedProvider(turns), s, options=AgentOptions(guards=False)).run("what does this say?", RecordingIO())
    assert s.copied == [SPANISH]


def test_offer_read_text_switch(make_session):
    s = make_session(ocr=ocr_with(SPANISH))
    provider = ScriptedProvider(["It is Spanish."])
    Agent(provider, s, options=AgentOptions(offer_read_text=True)).run("what does this say?", RecordingIO())
    assert "read_text" in provider.calls[0]["tools"]


def test_default_options_unchanged(make_session):
    assert AgentOptions() == AgentOptions(short_schemas=True, guards=True, offer_read_text=False)
