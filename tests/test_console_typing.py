"""PowerShell in a console silently drops letters that don't come from a key, so there they must."""
import pytest

from flugs import win32

US = win32.user32.GetKeyboardLayout(0)


@pytest.fixture
def sent(monkeypatch):
    items = []
    monkeypatch.setattr(win32, "_send", items.extend)
    monkeypatch.setattr(win32, "foreground", lambda: 5)
    return items


def keys(items):
    return [(i.ki.wVk, i.ki.wScan, i.ki.dwFlags) for i in items]


@pytest.mark.parametrize("cls, real", [("ConsoleWindowClass", True), ("CASCADIA_HOSTING_WINDOW_CLASS", True), ("Chrome_WidgetWin_1", False)])
def test_consoles_get_real_keys_and_other_windows_letters(sent, monkeypatch, cls, real):
    monkeypatch.setattr(win32, "class_name", lambda h: cls)
    win32.type_chunk("dir")
    assert all((vk != 0) == real and bool(flags & 4) != real for vk, _, flags in keys(sent))


def test_caps_lock_does_not_turn_letters_over():
    plain, caps = keys(win32._strokes("a", US, False)), keys(win32._strokes("a", US, True))
    assert [k[0] for k in plain] == [0x41, 0x41] and [k[0] for k in caps] == [0x10, 0x41, 0x41, 0x10]
    assert keys(win32._strokes("1", US, True)) == keys(win32._strokes("1", US, False))


def test_every_key_is_let_go_again():
    for ch in "aZ1!@{}|\\\"~é€₹":
        held = set()
        for vk, _, flags in keys(win32._strokes(ch, US, False) or []):
            (held.discard if flags & 2 else held.add)(vk)
        assert not held, ch


def test_a_letter_no_key_can_write_is_still_sent(sent, monkeypatch):
    monkeypatch.setattr(win32, "class_name", lambda h: "ConsoleWindowClass")
    assert win32._strokes("न", US, False) is None
    win32.type_chunk("न")
    assert [k[1] for k in keys(sent)] == [ord("न")] * 2
