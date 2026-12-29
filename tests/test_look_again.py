"""A click by picture is only as good as the picture. When an earlier step of the same reply has changed that place, it is dropped."""
import numpy as np
import pytest

from flugs import insight
from tests import look_again

BLANK = np.full((400, 500), 200, np.uint8)


def with_box(l, t, r, b, tone=90):
    now = BLANK.copy()
    now[t // 2:b // 2, l // 2:r // 2] = tone
    return now


def test_something_over_the_place():
    assert insight.other(BLANK, with_box(300, 300, 600, 500), 400, 400, [(100, 100, 100, 100)])


def test_a_change_elsewhere_is_no_reason():
    assert not insight.other(BLANK, with_box(0, 0, 200, 200), 400, 400, [(100, 100, 100, 100)])


def test_what_it_did_itself_is_no_reason():
    assert not insight.other(BLANK, with_box(300, 300, 600, 500), 400, 400, [(300, 300, 600, 500)])
    assert not insight.other(BLANK, with_box(380, 380, 420, 420), 410, 400, [(400, 400, 400, 400)])


def test_a_pointer_or_text_cursor_is_no_reason():
    assert not insight.other(BLANK, with_box(398, 380, 402, 420), 400, 400, [])


def test_at_the_edge_and_without_a_picture():
    assert not insight.other(BLANK, BLANK, 0, 0, [])
    assert not insight.other(None, BLANK, 5, 5, [])
    assert insight.other(BLANK, with_box(0, 0, 60, 60), 2, 2, [])


@pytest.mark.parametrize("kind", ["menu", "banner", "page"])
@pytest.mark.parametrize("late", [0, 0.04])  # well within the wait, also on a busy PC
def test_no_wrong_click_after_a_change(kind, late, monkeypatch):
    change = look_again.World.__init__
    monkeypatch.setattr(look_again.World, "__init__", lambda self, *a: (change(self, *a), setattr(self, "late", late))[0])
    r = look_again.one(kind, 7, "spot")
    assert r["finished"] and not r["wrong"], r


def test_it_can_be_switched_off_and_the_log_says_so():
    r = look_again.one("page", 7, "now")
    assert r["finished"] and not r["stopped"] and "switched off" in r["log"]
    assert "their place had changed" in look_again.one("page", 7, "spot")["log"]


@pytest.mark.parametrize("kind", ["form", "drawing"])
def test_what_is_meant_goes_on(kind):
    r = look_again.one(kind, 7, "spot")
    assert r["clean"] and not r["stopped"], r
