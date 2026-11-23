import key_dialog
from api_key import KeyStatus, ValidationResult
from key_dialog import ApiKeyDialog


def run_validation(qtbot, monkeypatch, result, text):
    monkeypatch.setattr(key_dialog, "validate_key", lambda k: result)
    dlg = ApiKeyDialog()
    qtbot.addWidget(dlg)
    dlg.key_edit.setText(text)
    dlg._on_validate()
    qtbot.waitUntil(lambda: dlg._thread is None, timeout=3000)
    return dlg


def test_invalid_key_rejected_and_not_saved(qtbot, monkeypatch, fake_keyring):
    bad = ValidationResult(KeyStatus.INVALID, "That key was rejected")
    dlg = run_validation(qtbot, monkeypatch, bad, "sk-ant-bad")
    assert dlg.result() != ApiKeyDialog.DialogCode.Accepted
    assert "rejected" in dlg.status_label.text()
    assert fake_keyring == {}


def test_valid_key_saved_and_accepted(qtbot, monkeypatch, fake_keyring):
    good = ValidationResult(KeyStatus.VALID, "ok")
    dlg = run_validation(qtbot, monkeypatch, good, "sk-ant-good")
    assert dlg.result() == ApiKeyDialog.DialogCode.Accepted
    assert list(fake_keyring.values()) == ["sk-ant-good"]
    assert dlg.key_edit.text() == ""
