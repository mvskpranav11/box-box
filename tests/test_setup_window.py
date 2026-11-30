import pytest

from setup_check import SetupFacts, SetupItem, pull_model, setup_complete, setup_items
from setup_window import SetupWindow, source_language_choices


def facts(**kw):
    base = dict(ollama_ok=True, installed_models=("qwen2.5:3b", "qwen2.5vl:3b"), agent_model="qwen2.5:3b",
                vision_model="qwen2.5vl:3b", target="en", target_name="English", pairs=frozenset({("es", "en")}),
                speech_present=True, is_mac=True, accessibility=True, screen_recording=True)
    base.update(kw)
    return SetupFacts(**base)


def by_key(items):
    return {i.key: i for i in items}


def test_all_good():
    items = setup_items(facts())
    assert setup_complete(items)
    assert by_key(items)["mic_permission"].ok is None  # can't know until first use


def test_problems_have_fixes():
    items = by_key(setup_items(facts(installed_models=("qwen2.5:3b",), pairs=frozenset(), speech_present=False,
                                     accessibility=False, screen_recording=False)))
    assert items["vision_model"].action == "pull:qwen2.5vl:3b" and "3.2 GB" in items["vision_model"].detail
    assert items["language"].action == "pack:en"
    assert items["speech"].action == "speech" and "145 MB" in items["speech"].detail
    assert items["hotkey_permission"].action == "panes:accessibility,input"
    assert items["screen_permission"].action == "panes:screen"
    assert not setup_complete(list(items.values()))


def test_ollama_down():
    items = by_key(setup_items(facts(ollama_ok=False, installed_models=())))
    assert items["ollama"].ok is False and items["ollama"].action.startswith("url:https://ollama.com")
    assert items["agent_model"].ok is None and "start Ollama first" in items["agent_model"].detail


def test_windows_has_no_mac_permission_rows():
    keys = by_key(setup_items(facts(is_mac=False)))
    assert "hotkey_permission" not in keys and "screen_permission" not in keys


def test_moondream_size():
    item = by_key(setup_items(facts(vision_model="moondream", installed_models=("qwen2.5:3b",))))["vision_model"]
    assert "1.7 GB" in item.detail


def test_pull_model_progress():
    from types import SimpleNamespace

    class Client:
        def pull(self, model, stream):
            yield SimpleNamespace(status="pulling", total=200, completed=50)
            yield SimpleNamespace(status="pulling", total=200, completed=200)
            yield SimpleNamespace(status="success", total=None, completed=None)

    pct = []
    assert pull_model(Client(), "moondream", pct.append, lambda: False) == "moondream installed"
    assert pct == [25, 100]


def test_source_language_choices_exclude_target():
    names = [n for n, c in source_language_choices("en")]
    assert "English" not in names and "Spanish" in names and names == sorted(names)


def test_window_rows_and_download_flow(qtbot):
    gathered = [setup_items(facts(speech_present=False))]
    calls = []

    def speech(arg, io):
        io.progress(40)
        calls.append(arg)
        gathered.append(setup_items(facts()))
        return "Speech model ready"

    w = SetupWindow(lambda: gathered[-1], {"speech": speech, "pull": None, "pack": None})
    qtbot.addWidget(w)
    w.show_items(gathered[0])
    assert w.rows["speech"]["button"].text() == "Download"
    w.rows["speech"]["button"].click()
    qtbot.waitUntil(lambda: "speech" in w.rows and w.rows["speech"]["button"] is None, timeout=5000)
    w.wait_for_workers()
    assert calls == [""]


def test_window_download_failure_offers_retry(qtbot):
    def fail(arg, io):
        raise OSError("offline")

    w = SetupWindow(lambda: [], {"pull": fail})
    qtbot.addWidget(w)
    w.show_items([SetupItem("agent_model", "Agent model", False, "missing", "pull:qwen2.5:3b", "Download")])
    w.rows["agent_model"]["button"].click()
    qtbot.waitUntil(lambda: "offline" in w.rows["agent_model"]["detail"].text(), timeout=5000)
    assert w.rows["agent_model"]["button"].text() == "Retry"


def test_ocr_script_row_and_download(tmp_path, monkeypatch):
    import hashlib

    import setup_check
    from tools import read_text

    items = {i.key: i for i in setup_items(facts(ocr_script="cyrillic", ocr_script_present=False))}
    assert items["ocr_script"].action == "ocrscript:cyrillic" and not setup_complete(list(items.values()))
    assert "ocr_script" not in {i.key for i in setup_items(facts())}  # default script: no row

    payload = b"fake onnx"
    monkeypatch.setattr(read_text, "script_model_source", lambda s: ("http://x/m.onnx", hashlib.sha256(payload).hexdigest()))
    monkeypatch.setattr(read_text, "script_model_path", lambda s: tmp_path / f"{s}.onnx")
    monkeypatch.setattr(setup_check, "download_file", lambda url, dest, p, stop: dest.write_bytes(payload))
    assert "ready" in setup_check.download_ocr_script("cyrillic", lambda p: None, lambda: False)
    assert (tmp_path / "cyrillic.onnx").read_bytes() == payload

    monkeypatch.setattr(setup_check, "download_file", lambda url, dest, p, stop: dest.write_bytes(b"tampered"))
    with pytest.raises(ValueError, match="checksum"):
        setup_check.download_ocr_script("korean", lambda p: None, lambda: False)
    assert not (tmp_path / "korean.onnx").exists()
