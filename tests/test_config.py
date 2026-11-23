import json

from config import DEFAULT_MODEL, Settings, default_hotkey, load_settings, save_settings, settings_path


def test_default_hotkey_per_os():
    assert default_hotkey("darwin") == "ctrl+option+b"
    assert default_hotkey("win32") == "ctrl+alt+b"
    assert default_hotkey("linux") == "ctrl+alt+b"


def test_defaults_when_missing(tmp_path):
    s = load_settings(tmp_path / "nope.json")
    assert s == Settings()
    assert s.model == DEFAULT_MODEL
    assert s.default_mode == "box"
    assert s.voice_reply is False


def test_round_trip(tmp_path):
    path = tmp_path / "s.json"
    s = Settings(voice_reply=True, default_mode="full", hotkey="ctrl+shift+k", model="m")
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
                                "model": "", "answer_length": "detailed", "extra": 1}))
    s = load_settings(path)
    assert s.voice_reply is False
    assert s.default_mode == "box"
    assert s.model == DEFAULT_MODEL
    assert s.answer_length == "detailed"


def test_settings_path_uses_app_dir(isolated_home):
    assert settings_path() == isolated_home / "settings.json"
    save_settings(Settings())
    assert settings_path().exists()
