from config import Settings
from settings_window import SettingsWindow, apply_form


def form(**kw):
    base = {"hotkey": "ctrl+option+b", "default_mode": "box", "target_language": "English",
            "agent_model": "qwen2.5:3b", "vision_model": "qwen2.5vl:3b", "answer_length": "short",
            "voice_reply": False}
    base.update(kw)
    return base


def test_apply_form_valid():
    new, errors = apply_form(Settings(), form(hotkey="ctrl+shift+k", target_language="French",
                                              vision_model="moondream", voice_reply=True, answer_length="detailed"))
    assert errors == []
    assert (new.target_language, new.vision_model, new.voice_reply, new.answer_length) == \
        ("French", "moondream", True, "detailed")
    assert new.hotkey.startswith("ctrl+shift")


def test_apply_form_errors_keep_current():
    current = Settings()
    new, errors = apply_form(current, form(hotkey="b", target_language="Klingon", agent_model=" "))
    assert new is current and len(errors) == 3
    assert any(e.startswith("Hotkey") for e in errors) and any("Klingon" in e for e in errors)


def test_window_saves(qtbot):
    w = SettingsWindow(Settings(), lambda: ["qwen2.5:3b", "qwen2.5:7b", "moondream:latest", "qwen2.5vl:3b"])
    qtbot.addWidget(w)
    assert w.agent.findText("qwen2.5:7b") >= 0 and w.agent.findText("moondream:latest") < 0
    w.language.setCurrentText("Spanish")
    w.vision.setCurrentIndex(w.vision.findData("moondream"))
    w.voice.setChecked(True)
    w.save()
    s = w.result_settings
    assert s.target_language == "Spanish" and s.vision_model == "moondream" and s.voice_reply


def test_window_shows_errors(qtbot):
    w = SettingsWindow(Settings(), lambda: (_ for _ in ()).throw(ConnectionError()))  # Ollama down: still opens
    qtbot.addWidget(w)
    w.hotkey.setText("nonsense")
    w.save()
    assert w.result_settings is None and "Hotkey" in w.errors.text()


def test_script_and_voice_language_settings(qtbot):
    new, errors = apply_form(Settings(), form(ocr_script="cyrillic", voice_by_language=False))
    assert errors == [] and new.ocr_script == "cyrillic" and new.voice_by_language is False
    _, errors = apply_form(Settings(), form(ocr_script="klingon"))
    assert errors == ["Unknown text script: klingon"]
    w = SettingsWindow(Settings(), lambda: [])
    qtbot.addWidget(w)
    w.script.setCurrentIndex(w.script.findData("korean"))
    w.save()
    assert w.result_settings.ocr_script == "korean"
