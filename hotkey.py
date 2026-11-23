"""Global hotkey: parsing, pure matching logic, and a pynput listener bridged to Qt.

pynput callbacks run on pynput's own thread and ONLY emit Qt signals.
The trigger key is matched by virtual key code, because on macOS Option+B
produces the character "∫" rather than "b".
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

MODIFIER_ALIASES: dict[str, str] = {
    "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt",
    "shift": "shift",
    "cmd": "cmd", "command": "cmd", "win": "cmd", "super": "cmd", "meta": "cmd",
}

# macOS virtual key codes (kVK_ANSI_*) for letters and digits.
MAC_VK: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29,
    "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
}

_MAC_DISPLAY = {"ctrl": "Control", "alt": "Option", "shift": "Shift", "cmd": "Command"}
_OTHER_DISPLAY = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}
_MOD_ORDER = ("ctrl", "alt", "shift", "cmd")


class HotkeyError(ValueError):
    """Raised for an unparseable hotkey string."""


@dataclass(frozen=True)
class Hotkey:
    """A parsed hotkey: a set of modifiers plus one letter/digit key."""

    modifiers: frozenset[str]
    key: str

    def display(self, platform: str | None = None) -> str:
        """Human-readable form using the OS's key names, e.g. 'Control+Option+B'."""
        names = _MAC_DISPLAY if (platform or sys.platform) == "darwin" else _OTHER_DISPLAY
        parts = [names[m] for m in _MOD_ORDER if m in self.modifiers]
        return "+".join(parts + [self.key.upper()])

    def to_setting(self, platform: str | None = None) -> str:
        """Canonical settings string, e.g. 'ctrl+option+b' on macOS, 'ctrl+alt+b' elsewhere."""
        mac = (platform or sys.platform) == "darwin"
        mods = ["option" if (m == "alt" and mac) else m for m in _MOD_ORDER if m in self.modifiers]
        return "+".join(mods + [self.key])

    def vk(self, platform: str | None = None) -> int | None:
        """Virtual key code of the trigger key on this OS (None where unknown)."""
        platform = platform or sys.platform
        if platform == "darwin":
            return MAC_VK.get(self.key)
        if platform.startswith("win"):
            return ord(self.key.upper())
        return None


def parse_hotkey(text: str) -> Hotkey:
    """Parse strings like 'ctrl+option+b' or 'Ctrl + Alt + B'."""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if len(parts) < 2:
        raise HotkeyError("Use at least one modifier plus a key, e.g. ctrl+alt+b")
    *mods, key = parts
    unknown = [m for m in mods if m not in MODIFIER_ALIASES]
    if unknown:
        raise HotkeyError(f"Unknown modifier: {unknown[0]}")
    if len(key) != 1 or not key.isalnum() or not key.isascii():
        raise HotkeyError("The last part must be a single letter or digit")
    return Hotkey(frozenset(MODIFIER_ALIASES[m] for m in mods), key)


class HotkeyMatcher:
    """Pure state machine fed with normalized key events; reports when the hotkey fires."""

    def __init__(self, hotkey: Hotkey, platform: str | None = None) -> None:
        self.hotkey = hotkey
        self._vk = hotkey.vk(platform)
        self._held_mods: set[str] = set()
        self._trigger_down = False

    def _is_trigger(self, vk: int | None, char: str | None) -> bool:
        if self._vk is not None and vk is not None:
            return vk == self._vk
        return char is not None and char.lower() == self.hotkey.key

    def modifier_down(self, name: str) -> None:
        self._held_mods.add(name)

    def modifier_up(self, name: str) -> None:
        self._held_mods.discard(name)

    def key_down(self, vk: int | None, char: str | None) -> bool:
        """Return True exactly once per press when the full combo is held."""
        if not self._is_trigger(vk, char):
            return False
        if self._trigger_down:  # auto-repeat
            return False
        self._trigger_down = True
        return self._held_mods == set(self.hotkey.modifiers)

    def key_up(self, vk: int | None, char: str | None) -> None:
        if self._is_trigger(vk, char):
            self._trigger_down = False


def _modifier_name(key: Any) -> str | None:
    """Map a pynput Key to our modifier name, or None if it isn't a modifier."""
    name = getattr(key, "name", None)
    if not name:
        return None
    base = name.split("_")[0]  # ctrl_l -> ctrl, alt_gr -> alt
    return base if base in ("ctrl", "alt", "shift", "cmd") else None


def accessibility_trusted() -> bool | None:
    """macOS only: whether this process may monitor input. None on other OSes."""
    if sys.platform != "darwin":
        return None
    try:
        from ApplicationServices import AXIsProcessTrusted

        return bool(AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        return None


class HotkeyListener(QObject):
    """Runs a pynput keyboard listener and emits Qt signals."""

    triggered = Signal()
    failed = Signal(str)

    def __init__(self, hotkey: Hotkey, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.hotkey = hotkey
        self._matcher = HotkeyMatcher(hotkey)
        self._listener: Any = None

    def start(self) -> bool:
        """Start listening. Emits `failed` and returns False on any problem."""
        if accessibility_trusted() is False:
            self.failed.emit(
                "BOX BOX needs Accessibility permission to see the hotkey. "
                "Open System Settings > Privacy & Security > Accessibility (and Input Monitoring), "
                "enable the app you launched BOX BOX from, then restart BOX BOX."
            )
            return False
        try:
            from pynput import keyboard

            self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
            self._listener.start()
            self._listener.wait()
        except Exception as exc:  # noqa: BLE001
            log.exception("Hotkey listener failed to start")
            self.failed.emit(f"Couldn't register the hotkey ({type(exc).__name__}).")
            return False
        log.info("Hotkey registered: %s", self.hotkey.display())
        return True

    def stop(self) -> None:
        """Stop the listener if running."""
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def _on_press(self, key: Any) -> None:
        mod = _modifier_name(key)
        if mod:
            self._matcher.modifier_down(mod)
        elif self._matcher.key_down(getattr(key, "vk", None), getattr(key, "char", None)):
            self.triggered.emit()

    def _on_release(self, key: Any) -> None:
        mod = _modifier_name(key)
        if mod:
            self._matcher.modifier_up(mod)
        else:
            self._matcher.key_up(getattr(key, "vk", None), getattr(key, "char", None))
