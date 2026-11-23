import json

from config import DEFAULT_AGENT_MODEL, DEFAULT_TARGET_LANGUAGE, Settings, default_hotkey, load_settings, save_settings, settings_path


def test_default_hotkey_per_os():
    assert default_hotkey("darwin") == "ctrl+option+b"
    assert default_hotkey("win32") == "ctrl+alt+b"
    assert default_hotkey("linux") == "ctrl+alt+b"


def test_defaults_when_missing(tmp_path):
    s = load_settings(tmp_path / "nope.json")
    assert s == Settings()
    assert s.agent_model == DEFAULT_AGENT_MODEL == "qwen2.5:3b"
    assert s.target_language == DEFAULT_TARGET_LANGUAGE == "English"
    assert s.vision_model == "qwen2.5vl:3b"
    assert s.default_mode == "box"
    assert s.voice_reply is False


def test_round_trip(tmp_path):
    path = tmp_path / "s.json"
    s = Settings(voice_reply=True, default_mode="full", hotkey="ctrl+shift+k",
                 agent_model="m", target_language="French", answer_length="detailed")
    save_settings(s, path)
    assert load_settings(path) == s


def test_corrupt_file_gives_defaults(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{not json")
    assert load_settings(path) == Settings()


def test_non_object_gives_defaults(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("[1, 2]")
    assert load_settings(path) == Settings()


def test_bad_values_fixed_unknown_ignored(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"voice_reply": "yes", "default_mode": "circle",
                                "agent_model": "", "model": "old", "answer_length": "detailed", "extra": 1}))
    s = load_settings(path)
    assert s.voice_reply is False
    assert s.default_mode == "box"
    assert s.agent_model == DEFAULT_AGENT_MODEL
    assert s.answer_length == "detailed"


def test_settings_path_uses_app_dir(isolated_home):
    assert settings_path() == isolated_home / "settings.json"
    save_settings(Settings())
    assert settings_path().exists()
