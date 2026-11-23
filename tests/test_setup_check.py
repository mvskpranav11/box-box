from types import SimpleNamespace

import pytest

from config import Settings
from setup_check import (
    SetupCheckWorker,
    check_setup,
    format_report,
    installed_model_names,
    missing_models,
    normalize_model_name,
    required_models,
)


class FakeClient:
    """Stand-in for ollama.Client: returns models or raises."""

    def __init__(self, names=(), error=None):
        self._names = names
        self._error = error

    def list(self):
        if self._error:
            raise self._error
        return SimpleNamespace(models=[SimpleNamespace(model=n) for n in self._names])


REQUIRED = ["qwen2.5:3b", "moondream"]


def test_normalize():
    assert normalize_model_name("moondream") == "moondream:latest"
    assert normalize_model_name(" Qwen2.5:3b ") == "qwen2.5:3b"


def test_installed_names_object_and_dict_forms():
    obj = SimpleNamespace(models=[SimpleNamespace(model="a:1")])
    assert installed_model_names(obj) == ["a:1"]
    assert installed_model_names({"models": [{"name": "b:2"}, {"model": "c"}]}) == ["b:2", "c"]
    assert installed_model_names({}) == []


def test_missing_models_tag_matching():
    assert missing_models(REQUIRED, ["moondream:latest", "qwen2.5:3b"]) == []
    assert missing_models(REQUIRED, ["qwen2.5:7b", "moondream:latest"]) == ["qwen2.5:3b"]
    assert missing_models(["moondream:v2"], ["moondream:latest"]) == ["moondream:v2"]


def test_required_models_follow_settings():
    assert required_models(Settings()) == ["qwen2.5:3b", "qwen2.5vl:3b"]
    assert required_models(Settings(vision_model="moondream"))[1] == "moondream"
    assert required_models(Settings(agent_model="llama3.2:3b"))[0] == "llama3.2:3b"


def test_all_ok():
    report = check_setup(FakeClient(["qwen2.5:3b", "moondream:latest"]), REQUIRED)
    assert report.ok
    assert "all models are installed" in format_report(report)


def test_ollama_down():
    report = check_setup(FakeClient(error=ConnectionError("refused")), REQUIRED)
    assert not report.ok
    msg = format_report(report)
    assert "Ollama is not running" in msg and "ollama serve" in msg and "ollama.com" in msg


def test_other_client_error():
    report = check_setup(FakeClient(error=RuntimeError("500")), REQUIRED)
    assert report.problems[0].title == "Could not talk to Ollama"


def test_models_missing_gives_pull_commands():
    report = check_setup(FakeClient(["qwen2.5:7b"]), REQUIRED)
    msg = format_report(report)
    assert "ollama pull qwen2.5:3b" in msg and "ollama pull moondream" in msg
    assert len(report.problems) == 2


def test_worker_emits_report(qtbot):
    worker = SetupCheckWorker(REQUIRED, client_factory=lambda: FakeClient(["qwen2.5:3b"]))
    with qtbot.waitSignal(worker.finished_check, timeout=3000) as blocker:
        worker.start()
    worker.wait()
    report = blocker.args[0]
    assert [p.title for p in report.problems] == ["Model moondream is not installed"]


def test_worker_survives_factory_crash(qtbot):
    def boom():
        raise OSError("no client")

    worker = SetupCheckWorker(REQUIRED, client_factory=boom)
    with qtbot.waitSignal(worker.finished_check, timeout=3000) as blocker:
        worker.start()
    worker.wait()
    assert blocker.args[0].problems[0].title == "Setup check failed"


# ---------- language packs ----------

from setup_check import can_translate_into, find_pack, language_pack_problem  # noqa: E402


def test_can_translate_into():
    assert can_translate_into("en", {("es", "en")})
    assert not can_translate_into("en", set())
    assert can_translate_into("fr", {("en", "fr")})
    assert not can_translate_into("fr", {("es", "en")})


def test_language_pack_problem():
    assert language_pack_problem("en", {("fr", "en")}) is None
    assert "Translate once" in language_pack_problem("en", set()).fix


def test_find_pack_picks_newest():
    index = [{"from_code": "es", "to_code": "en", "package_version": "1.0", "links": ["a"]},
             {"from_code": "es", "to_code": "en", "package_version": "1.9", "links": ["b"]},
             {"from_code": "es", "to_code": "en", "package_version": "1.10", "links": ["d"]},
             {"from_code": "fr", "to_code": "en", "package_version": "1.9", "links": ["c"]}]
    assert find_pack(index, "es", "en")["links"] == ["d"]
    assert find_pack(index, "de", "en") is None


def test_worker_adds_language_problem(qtbot):
    worker = SetupCheckWorker(REQUIRED, client_factory=lambda: FakeClient(["qwen2.5:3b", "moondream"]),
                              target_language="en", pairs_provider=set)
    with qtbot.waitSignal(worker.finished_check, timeout=3000) as blocker:
        worker.start()
    worker.wait()
    assert [p.title for p in blocker.args[0].problems] == ["No translation language packs installed"]


def test_ensure_sentence_model_uses_our_downloader(tmp_path, monkeypatch):
    import argostranslate.sbd  # noqa: F401 - import first: it sets models.cache_dir on import
    import setup_check
    from minisbd import models

    monkeypatch.setattr(models, "cache_dir", str(tmp_path))
    (tmp_path / "de.onnx.lock").write_text("")  # stale lock from a failed MiniSBD attempt
    urls = []

    def fake_download(url, dest, progress, should_stop):
        urls.append(url)
        dest.write_bytes(b"onnx")

    monkeypatch.setattr(setup_check, "download_file", fake_download)
    path = setup_check.ensure_sentence_model("de")
    assert path == tmp_path / "de.onnx" and path.read_bytes() == b"onnx"
    assert urls == [models.REPO_URL + models.MODELS["de"]] and not (tmp_path / "de.onnx.lock").exists()
    setup_check.ensure_sentence_model("de")  # already there: no second download
    assert len(urls) == 1


def test_sentence_model_lang_fallback():
    from setup_check import sentence_model_lang

    assert sentence_model_lang("de", ["de", "en"]) == "de"
    assert sentence_model_lang("zt", ["zh-hant", "en"]) == "zh-hant"
    assert sentence_model_lang("xx", ["en"]) == "en"


# ---------- speech model ----------

def test_speech_model_problem():
    from setup_check import speech_model_problem

    assert speech_model_problem(True) is None
    assert "145 MB" in speech_model_problem(False).fix


def test_download_speech_model_uses_our_downloader(tmp_path, monkeypatch):
    import setup_check

    got = []

    def fake_download(url, dest, progress, should_stop):
        got.append(url.rsplit("/", 1)[1])
        progress(100)
        dest.write_bytes(b"x")

    monkeypatch.setattr(setup_check, "download_file", fake_download)
    (tmp_path / "config.json").write_text("{}")  # already there: skipped
    pct = []
    assert setup_check.download_speech_model(tmp_path, pct.append, lambda: False) == "Speech model ready"
    assert got == ["tokenizer.json", "vocabulary.txt", "model.bin"] and pct == [100]
    assert (tmp_path / "model.bin").is_file() and not list(tmp_path.glob("*.part"))


def test_worker_reports_missing_speech_model(qtbot):
    worker = SetupCheckWorker(REQUIRED, client_factory=lambda: FakeClient(["qwen2.5:3b", "moondream"]),
                              speech_model_present=lambda: False)
    with qtbot.waitSignal(worker.finished_check, timeout=3000) as blocker:
        worker.start()
    worker.wait()
    assert [p.title for p in blocker.args[0].problems] == ["Speech model not downloaded"]
