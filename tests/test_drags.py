"""Dragging with another mouse button or with a key held, which is how 3D programs turn and shift their view."""
import contextlib
import types

import pytest

from flugs import executor as x
from flugs import forgive, win32
from tests.clock import own_clock


@pytest.fixture
def hand(monkeypatch):
    sent = []
    own_clock(monkeypatch, x, sleep=lambda s: None)
    monkeypatch.setattr(win32, "_send", lambda items: sent.extend(("key", i.ki.wVk, "up" if i.ki.dwFlags & 2 else "down") for i in items))
    monkeypatch.setattr(win32, "button", lambda name, up=False, at=None: sent.append(("button", name, "up" if up else "down")))
    me = types.SimpleNamespace(sent=sent)
    me.grip = lambda a: x.Executor._grip(me, a, 0.03)
    return me


def test_the_key_goes_down_first_and_comes_up_last(hand):
    with hand.grip({"hold": "shift", "button": "middle"}):
        hand.sent.append("moving")
    assert hand.sent == [("key", 0x10, "down"), ("button", "middle", "down"), "moving", ("button", "middle", "up"), ("key", 0x10, "up")]


def test_a_plain_drag_is_what_it_always_was(hand):
    with hand.grip({}):
        hand.sent.append("moving")
    assert hand.sent == [("button", "left", "down"), "moving", ("button", "left", "up")]


def test_letting_go_of_alt_does_not_open_the_menu(hand):
    with hand.grip({"hold": "alt"}):
        pass
    assert hand.sent[-1] == ("key", 0x12, "up") and hand.sent[-2][1] not in (0, 0x12)  # another key in between keeps the menu shut


def test_nothing_stays_held_when_it_is_stopped_halfway(hand):
    with contextlib.suppress(KeyboardInterrupt), hand.grip({"hold": "ctrl+alt", "button": "right"}):
        raise KeyboardInterrupt
    down = [i[:2] for i in hand.sent if i[2] == "down"]
    assert sorted(down, key=str) == sorted((i[:2] for i in hand.sent if i[2] == "up"), key=str)


def test_what_a_drag_may_hold():
    where = {"do": "drag", "x": 1, "y": 2, "to_x": 3, "to_y": 4}
    for more in ({}, {"hold": "alt"}, {"hold": "Ctrl+Shift", "button": "right"}, {"button": "middle"}, {"hold": "", "button": None}):
        x.validate({**where, **more})
    for bad in ({"hold": "win"}, {"hold": "delete"}, {"hold": ["alt"]}, {"button": "fourth"}, {"button": 2}):
        with pytest.raises(x.ActionFailed):
            x.validate({**where, **bad})


def test_other_ways_to_say_it():
    said = forgive.action({"action": "left_click_drag", "x": 1, "y": 2, "to_x": 3, "to_y": 4, "modifiers": ["alt"]})
    assert said["do"] == "drag" and said["hold"] == "alt"


def test_a_slow_simulator_gets_time_to_see_the_press_but_nothing_else_gets_slower():
    me = types.SimpleNamespace(_pulled=None)
    still = lambda under, start: x.Executor._hold_still(me, under, start)  # noqa: E731
    thing = lambda kind, name="": x.Element(1, kind, name, (0, 0, 9, 9))  # noqa: E731
    for known in ("listitem", "text", "button", "slider", "edit"):
        assert still([thing(known, "Card")], (5, 5)) == 0.03
    assert still([thing("image", "Holiday photo")], (5, 5)) == 0.03
    assert still([thing("document", "Robot scene")], (400, 300)) == 0.12  # at 12 pictures a second, one lasts 83 ms
    assert still([], (403, 298)) == 0.35  # the handle is still where it was, so the last pull didn't take
    assert still(None, (600, 300)) == 0.12  # it moved, so all is well
