import pytest

from hotkey import Hotkey, HotkeyError, HotkeyMatcher, parse_hotkey


@pytest.mark.parametrize("text", ["ctrl+option+b", "Ctrl + Alt + B", "control+opt+b"])
def test_parse_equivalents(text):
    assert parse_hotkey(text) == Hotkey(frozenset({"ctrl", "alt"}), "b")


@pytest.mark.parametrize("text", ["b", "", "ctrl+", "hyper+b", "ctrl+alt+bb", "ctrl+alt+∫", "ctrl+alt+space"])
def test_parse_rejects(text):
    with pytest.raises(HotkeyError):
        parse_hotkey(text)


def test_display_and_setting_per_os():
    hk = parse_hotkey("ctrl+alt+b")
    assert hk.display("darwin") == "Control+Option+B"
    assert hk.display("win32") == "Ctrl+Alt+B"
    assert hk.to_setting("darwin") == "ctrl+option+b"
    assert hk.to_setting("win32") == "ctrl+alt+b"
    assert parse_hotkey(hk.to_setting("darwin")) == hk


def test_vk_per_os():
    hk = parse_hotkey("ctrl+alt+b")
    assert hk.vk("darwin") == 11
    assert hk.vk("win32") == ord("B")
    assert hk.vk("linux") is None


def press_combo(m, vk, char):
    m.modifier_down("ctrl")
    m.modifier_down("alt")
    return m.key_down(vk, char)


def test_mac_matches_by_vk_even_with_option_char():
    m = HotkeyMatcher(parse_hotkey("ctrl+option+b"), "darwin")
    assert press_combo(m, 11, "∫") is True


def test_windows_matches_by_vk():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "win32")
    assert press_combo(m, 66, None) is True


def test_linux_matches_by_char():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "linux")
    assert press_combo(m, None, "B") is True


def test_wrong_key_or_missing_modifier():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "darwin")
    m.modifier_down("ctrl")
    assert m.key_down(11, "b") is False  # alt missing
    m.key_up(11, "b")
    m.modifier_down("alt")
    assert m.key_down(9, "v") is False  # wrong key


def test_extra_modifier_does_not_match():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "darwin")
    m.modifier_down("shift")
    assert press_combo(m, 11, "b") is False


def test_autorepeat_fires_once_then_again_after_release():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "darwin")
    assert press_combo(m, 11, "b") is True
    assert m.key_down(11, "b") is False  # held / auto-repeat
    m.key_up(11, "b")
    assert m.key_down(11, "b") is True


def test_modifier_release_breaks_combo():
    m = HotkeyMatcher(parse_hotkey("ctrl+alt+b"), "darwin")
    m.modifier_down("ctrl")
    m.modifier_down("alt")
    m.modifier_up("alt")
    assert m.key_down(11, "b") is False
