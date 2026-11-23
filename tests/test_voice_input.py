from types import SimpleNamespace

import numpy as np

from voice_input import (
    DIDNT_CATCH,
    MIC_BLOCKED,
    Recorder,
    Transcriber,
    clean_transcript,
    is_all_zero,
    judge_audio,
    resample,
    whisper_model_present,
)


def speech(seconds=1.0, rate=16_000):
    t = np.arange(int(seconds * rate)) / rate
    return (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_resample_length_and_identity():
    a = speech(2.0, 44_100)
    out = resample(a, 44_100)
    assert out.dtype == np.float32 and abs(out.size - 32_000) <= 1
    b = speech(1.0)
    assert resample(b, 16_000) is not None and resample(b, 16_000).size == b.size
    assert resample(np.zeros(0, np.float32), 44_100).size == 0


def test_judge_audio():
    assert judge_audio(np.zeros(16_000, np.float32)) == MIC_BLOCKED  # exact zeros: permission denied
    assert judge_audio(np.full(16_000, 1e-4, np.float32)) == DIDNT_CATCH  # silent room
    assert judge_audio(speech(0.1)) == DIDNT_CATCH  # too short
    assert judge_audio(speech(1.0)) == ""
    assert not is_all_zero(np.zeros(0, np.float32))


def test_clean_transcript():
    assert clean_transcript([" Translate this ", " and copy it. "]) == "Translate this and copy it."
    assert clean_transcript(["  ", "..."]) == ""
    assert clean_transcript([]) == ""


class FakeStream:
    def __init__(self, samplerate, channels, dtype, callback):
        self.callback, self.started, self.closed = callback, False, False

    def start(self):
        self.started = True

    def stop(self):
        pass

    def close(self):
        self.closed = True


def test_recorder_collects_and_resamples(monkeypatch):
    streams = []

    def factory(**kw):
        streams.append(FakeStream(**kw))
        return streams[-1]

    r = Recorder(stream_factory=factory)
    r.start()
    assert r.recording and streams[0].started
    block = speech(0.5).reshape(-1, 1)
    streams[0].callback(block, len(block), None, None)
    streams[0].callback(block, len(block), None, None)
    audio = r.stop()
    assert not r.recording and streams[0].closed and audio.size == 16_000
    assert r.stop().size == 0  # stop twice is harmless


class FakeWhisper:
    def __init__(self, texts=("Translate this.",)):
        self.texts, self.calls = texts, 0

    def transcribe(self, audio, beam_size, vad_filter):
        self.calls += 1
        return iter([SimpleNamespace(text=t) for t in self.texts]), SimpleNamespace(language="en")


def test_transcriber_text_and_problems():
    model = FakeWhisper()
    t = Transcriber(model_factory=lambda: model)
    assert t.transcribe(speech(1.0)).text == "Translate this."
    assert t.transcribe(np.zeros(16_000, np.float32)).problem == MIC_BLOCKED and model.calls == 1
    assert Transcriber(model_factory=lambda: FakeWhisper(("",))).transcribe(speech(1.0)).problem == DIDNT_CATCH


def test_transcriber_missing_model(tmp_path):
    t = Transcriber(model_dir=tmp_path / "nope")
    try:
        t.load()
        raised = False
    except FileNotFoundError:
        raised = True
    assert raised and not whisper_model_present(tmp_path / "nope")
