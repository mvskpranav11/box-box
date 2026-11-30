"""Settings window (tray → "Settings…"): hotkey, default mode, target language, models, answer
length, voice reply. `apply_form` is the pure, tested part; the window only collects values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from config import OCR_SCRIPTS, VALID_ANSWER_LENGTHS, VALID_MODES, Settings
from hotkey import HotkeyError, parse_hotkey
from tools.read_text import SCRIPT_LABELS
from tools.translate import LANGUAGES, resolve_language

VISION_CHOICES = {
    "qwen2.5vl:3b": "qwen2.5vl:3b — better answers, slower (~20–30 s per image, 3 GB)",
    "moondream": "moondream — fast (~5 s), weak at specific questions (1.2 GB)",
}


def apply_form(current: Settings, form: dict[str, Any]) -> tuple[Settings, list[str]]:
    """New settings from the form values, or the current ones plus a list of problems."""
    errors: list[str] = []
    try:
        hotkey = parse_hotkey(str(form["hotkey"])).to_setting()
    except HotkeyError as exc:
        errors.append(f"Hotkey: {exc}")
        hotkey = current.hotkey
    language = str(form["target_language"]).strip()
    if resolve_language(language) is None:
        errors.append(f"Unknown language: {language}")
    mode = str(form["default_mode"])
    if mode not in VALID_MODES:
        errors.append(f"Unknown mode: {mode}")
    length = str(form["answer_length"])
    if length not in VALID_ANSWER_LENGTHS:
        errors.append(f"Unknown answer length: {length}")
    script = str(form.get("ocr_script", current.ocr_script))
    if script not in OCR_SCRIPTS:
        errors.append(f"Unknown text script: {script}")
    agent, vision = str(form["agent_model"]).strip(), str(form["vision_model"]).strip()
    if not agent or not vision:
        errors.append("Model names can't be empty")
    if errors:
        return current, errors
    return replace(current, hotkey=hotkey, default_mode=mode, target_language=language,
                   agent_model=agent, vision_model=vision, answer_length=length,
                   voice_reply=bool(form["voice_reply"]), ocr_script=script,
                   voice_by_language=bool(form.get("voice_by_language", current.voice_by_language))), []


class SettingsWindow(QDialog):
    """Edit settings; `result_settings` holds the new Settings after Save."""

    def __init__(self, current: Settings, installed_models: Callable[[], list[str]],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("BOX BOX — Settings")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(520)
        self._current = current
        self.result_settings: Settings | None = None
        try:
            models = installed_models()
        except Exception:  # noqa: BLE001 - Ollama down: still editable
            models = []

        self.hotkey = QLineEdit(current.hotkey)
        self.mode = QComboBox()
        self.mode.addItems(list(VALID_MODES))
        self.mode.setCurrentText(current.default_mode)
        self.language = QComboBox()
        self.language.addItems(sorted(n for n in LANGUAGES.values() if "(" not in n))
        self.language.setCurrentText(current.target_language)
        self.agent = QComboBox()
        self.agent.setEditable(True)
        self.agent.addItems(sorted({current.agent_model, *[m for m in models if "vl" not in m and "moondream" not in m]}))
        self.agent.setCurrentText(current.agent_model)
        self.vision = QComboBox()
        self.vision.setEditable(True)
        for name, label in VISION_CHOICES.items():
            self.vision.addItem(label, name)
        if current.vision_model not in VISION_CHOICES:
            self.vision.addItem(current.vision_model, current.vision_model)
        self.vision.setCurrentIndex(max(0, self.vision.findData(current.vision_model)))
        self.length = QComboBox()
        self.length.addItems(list(VALID_ANSWER_LENGTHS))
        self.length.setCurrentText(current.answer_length)
        self.voice = QCheckBox("Speak answers aloud")
        self.voice.setChecked(current.voice_reply)
        self.voice_lang = QCheckBox("Use a voice that matches the answer's language")
        self.voice_lang.setChecked(current.voice_by_language)
        self.script = QComboBox()
        for key in OCR_SCRIPTS:
            self.script.addItem(SCRIPT_LABELS[key], key)
        self.script.setCurrentIndex(max(0, self.script.findData(current.ocr_script)))
        self.script.setToolTip("Other scripts need a one-time download (about 8 MB) from Setup…")
        self.errors = QLabel("")
        self.errors.setStyleSheet("color: rgb(200, 40, 40);")
        self.errors.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Hotkey", self.hotkey)
        form.addRow("Default mode", self.mode)
        form.addRow("Translate into", self.language)
        form.addRow("Text script", self.script)
        form.addRow("Agent model", self.agent)
        form.addRow("Image model", self.vision)
        form.addRow("Answer length", self.length)
        form.addRow("Voice reply", self.voice)
        form.addRow("", self.voice_lang)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.errors)
        layout.addWidget(buttons)

    def form_values(self) -> dict[str, Any]:
        text = self.vision.currentText().strip()
        index = self.vision.findText(text)
        vision = (self.vision.itemData(index) or text) if index >= 0 else text  # typed custom model
        return {"hotkey": self.hotkey.text(), "default_mode": self.mode.currentText(),
                "target_language": self.language.currentText(), "agent_model": self.agent.currentText(),
                "vision_model": vision, "answer_length": self.length.currentText(),
                "voice_reply": self.voice.isChecked(), "ocr_script": self.script.currentData(),
                "voice_by_language": self.voice_lang.isChecked()}

    def save(self) -> None:
        settings, errors = apply_form(self._current, self.form_values())
        if errors:
            self.errors.setText("\n".join(errors))
            return
        self.result_settings = settings
        self.accept()
