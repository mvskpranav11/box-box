import pytest

from tts import (
    Pyttsx3Backend,
    pick_voice,
    SentenceSplitter,
    Speaker,
    clean_for_speech,
    copy_phrase,
    split_sentences,
)


# ---------- splitter ----------

def test_streamed_sentences_come_out_as_soon_as_complete():
    s = SentenceSplitter()
    out = []
    for token in ["The train ", "leaves at eight.", " Please buy", " your ticket", ". Thanks"]:
        out.append(s.feed(token))
    assert out == [[], [], ["The train leaves at eight."], [], ["Please buy your ticket."]]
    assert s.flush() == ["Thanks"] and s.flush() == []


@pytest.mark.parametrize("text,expected", [
    ("It costs 3.5 euros. Cheap!", ["It costs 3.5 euros.", "Cheap!"]),
    ("Use e.g. a pen. Then sign.", ["Use e.g. a pen.", "Then sign."]),
    ("Dr. Smith is here. Hi.", ["Dr. Smith is here.", "Hi."]),
    ("Really?! Yes… maybe.", ["Really?!", "Yes…", "maybe."]),
    ("Line one\nLine two", ["Line one", "Line two"]),
    ('He said "stop." Then left.', ['He said "stop."', "Then left."]),
])
def test_split_sentences(text, expected):
    assert split_sentences(text) == expected


# ---------- cleanup ----------

def test_clean_for_speech():
    assert clean_for_speech("**Bold** and `code`") == "Bold and code"
    assert clean_for_speech("- item one") == "item one"
    assert clean_for_speech("## Heading") == "Heading"
    assert clean_for_speech("See [the docs](https://x.y/z) now") == "See the docs now"
    assert clean_for_speech("Visit https://example.com today") == "Visit a link today"
    assert clean_for_speech("Great 🚗🔥 car") == "Great car"
    assert clean_for_speech("...") == "" and clean_for_speech("  ") == ""


def test_copy_phrase():
    assert copy_phrase("Copied the translation (14 lines)\nOnce when I") == "Copied the translation, 14 lines"
    assert copy_phrase("Copied (1 line)\nx") == "Copied, 1 line"


# ---------- speaker queue (fake backend) ----------

class FakeBackend:
    def __init__(self):
        self.started, self.speaking, self.stops = [], False, 0

    def start(self, sentence):
        self.started.append(sentence)
        self.speaking = True

    def is_speaking(self):
        return self.speaking

    def finish(self):
        self.speaking = False

    def stop(self):
        self.stops += 1
        self.speaking = False


def test_speaker_speaks_in_order_one_at_a_time(qtbot):
    backend = FakeBackend()
    sp = Speaker(lambda: backend)
    sp.say("First sentence.")
    sp.say("**Second** sentence.")
    assert backend.started == ["First sentence."] and sp.busy  # starts at once, second waits
    backend.finish()
    qtbot.waitUntil(lambda: len(backend.started) == 2, timeout=1000)
    assert backend.started[1] == "Second sentence."
    backend.finish()
    qtbot.waitUntil(lambda: not sp.busy, timeout=1000)


def test_stop_clears_queue_and_cuts_current(qtbot):
    backend = FakeBackend()
    sp = Speaker(lambda: backend)
    for s in ("One.", "Two.", "Three."):
        sp.say(s)
    sp.stop()
    assert backend.stops == 1 and not sp.busy
    qtbot.wait(150)
    assert backend.started == ["One."]  # nothing more after stop


def test_no_backend_means_silent_no_crash(qtbot):
    sp = Speaker(lambda: None)
    sp.say("Hello.")
    assert not sp.available and not sp.busy


def test_backend_error_does_not_crash(qtbot):
    class Broken(FakeBackend):
        def start(self, sentence):
            raise RuntimeError("audio device gone")

    sp = Speaker(lambda: Broken())
    sp.say("Hello.")
    sp.say("Again.")
    assert not sp.busy


def test_pyttsx3_backend_runs_engine_in_its_own_thread():
    import threading

    calls = []

    class Engine:
        def say(self, s):
            calls.append((s, threading.current_thread().name))

        def runAndWait(self):  # noqa: N802 - pyttsx3 API
            pass

        def stop(self):
            calls.append(("stop", ""))

    b = Pyttsx3Backend(engine_factory=Engine)
    b.start("Hello there.")
    for _ in range(100):
        if calls and not b.is_speaking():
            break
        threading.Event().wait(0.01)
    assert calls[0] == ("Hello there.", "tts") and not b.is_speaking()
    b.stop()
    assert calls[-1] == ("stop", "")


# ---------- voice per language ----------

VOICES = [("com.apple.voice.compact.en-US.Samantha", "en_US"),
          ("com.apple.eloquence.fr-FR.Eddy", "fr_FR"), ("com.apple.voice.compact.fr-CA.Amelie", "fr_CA"),
          ("com.apple.voice.premium.fr-FR.Thomas", "fr_FR"), ("com.apple.eloquence.ko-KR.Flo", "ko_KR"),
          ("com.apple.voice.compact.zh-TW.Meijia", "zh_TW"), ("com.apple.voice.compact.zh-CN.Tingting", "zh_CN")]


def test_pick_voice_prefers_quality_then_home_region():
    assert pick_voice(VOICES, "fr", "en_US") == "com.apple.voice.premium.fr-FR.Thomas"
    no_premium = [v for v in VOICES if "premium" not in v[0]]
    assert pick_voice(no_premium, "fr", "en_US") == "com.apple.voice.compact.fr-CA.Amelie"  # compact beats eloquence
    assert pick_voice(VOICES, "ko", "en_US") == "com.apple.eloquence.ko-KR.Flo"


def test_pick_voice_keeps_default_or_none():
    assert pick_voice(VOICES, "en", "en_US") is None  # already the default's language
    assert pick_voice(VOICES, None, "en_US") is None
    assert pick_voice(VOICES, "ru", "en_US") is None  # no Russian voice installed -> default
    assert pick_voice(VOICES, "zt", "en_US") == "com.apple.voice.compact.zh-TW.Meijia"


def test_speaker_switches_backend_language_once(qtbot):
    class LangBackend(FakeBackend):
        def __init__(self):
            super().__init__()
            self.langs = []

        def set_language(self, lang):
            self.langs.append(lang)

    b = LangBackend()
    sp = Speaker(lambda: b)
    sp.set_language("fr")
    sp.say("Bonjour tout le monde.")
    b.finish()
    sp.say("Encore une phrase.")
    qtbot.waitUntil(lambda: len(b.started) == 2, timeout=1000)
    assert b.langs == ["fr"]  # set once for the answer, not per sentence
    sp.match_language = False
    sp.set_language("ko")
    b.finish()
    sp.say("Hello again.")
    qtbot.waitUntil(lambda: len(b.started) == 3, timeout=1000)
    assert b.langs == ["fr", None]  # matching off -> default voice
