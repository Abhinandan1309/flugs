"""Over a remote connection the pointer can be put elsewhere at any moment. A press has to land where it was meant to all the same."""
import pytest

from flugs import win32


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(win32, "_send", lambda items: out.append([(i.mi.dwFlags, i.mi.dx, i.mi.dy) for i in items]))
    win32.astray.clear()
    return out


@pytest.mark.parametrize("up", [False, True])
def test_the_place_goes_along_with_the_press_in_one_piece(sent, monkeypatch, up):
    monkeypatch.setattr(win32, "cursor", lambda: (900, 40))  # someone else moved it
    win32.move(300, 200)
    win32.button("left", up=up, at=(300, 200))
    (there,), (again, press) = sent
    assert again == there and press[0] in (0x0002, 0x0004, 0x0008, 0x0010)
    assert len(win32.astray) == 1 and "moved 600,-160" in win32.astray[0]
    assert win32.trail[-1][1:] == (300, 200)  # so that it isn't taken for the person's hand


def test_nothing_is_noted_when_it_stayed(sent, monkeypatch):
    monkeypatch.setattr(win32, "cursor", lambda: (301, 200))
    win32.button("left", at=(300, 200))
    assert not win32.astray and len(sent[0]) == 2


def test_without_a_place_it_is_pressed_where_it_is(sent):
    win32.button("middle")
    assert len(sent[0]) == 1
