"""A notification lying over the work is moved aside, never clicked by accident, and never lost."""
from contextlib import nullcontext

import pytest

from flugs import executor as module
from flugs import win32
from flugs.executor import ActionFailed, Executor, Observation, along
from flugs.uia import Element
from tests.clock import own_clock

NOTE, APP = 50, 7
BOX = (600, 600, 1000, 1000)
ASIDE = Element(1, "button", "Move this notification to Notification Center", (950, 610, 990, 640))
LATER = Element(2, "button", "Later", (620, 900, 780, 950))


class Notice:
    """One notification, which goes away when its button is pressed."""

    def __init__(self, parts=(ASIDE, LATER), waiting=0, sticks=False):
        self.parts, self.waiting, self.sticks, self.up, self.pressed = list(parts), waiting, sticks, True, 0

    def inside(self, hwnd):
        return self.parts

    def press(self, x, y, want):
        assert want is ASIDE
        self.pressed += 1
        if self.waiting:
            self.waiting -= 1
        else:
            self.up = self.sticks
        return True


@pytest.fixture
def way(monkeypatch):
    def go(notice, spots, known=False, **more):
        over = lambda x, y: NOTE if notice.up and BOX[0] <= x < BOX[2] and BOX[1] <= y < BOX[3] else APP
        monkeypatch.setattr(module.win32, "window_at", over)
        monkeypatch.setattr(module.win32, "notifications", lambda: [NOTE] if notice.up else [])
        monkeypatch.setattr(module.win32, "click_through", lambda hwnds: nullcontext())
        ex = Executor(notice, None, None, None, None)
        ex.check, ex._cleared = lambda: None, False
        window = win32.Window(APP, "Paint", "x", 1, "mspaint.exe")
        obs = Observation(window, [], [], (0, 0), (1000, 1000), notices=(NOTE,) if known else ())
        ex._make_way(spots, obs, **more)
        return ex._cleared
    return go


def test_it_moves_aside_for_a_button_underneath(way):
    n = Notice()
    assert way(n, [(700, 700)], known=True, target=Element(9, "button", "Save", (650, 680, 750, 720))) and n.pressed == 1


def test_elsewhere_it_is_left_alone(way):
    n = Notice()
    assert not way(n, [(100, 100)]) and n.up


def test_its_own_buttons_can_be_clicked(way):
    n = Notice()
    assert not way(n, [LATER.center], known=True, target=LATER) and n.up


def test_a_button_of_the_same_name_underneath_is_told_apart(way):
    n = Notice()
    assert way(n, [(700, 700)], known=True, target=Element(9, "button", "Later", (650, 680, 750, 720)))


def test_a_spot_chosen_from_the_picture_may_mean_the_notification(way):
    n = Notice()
    assert not way(n, [(700, 700)], known=True) and n.up


def test_a_notification_that_came_after_the_look_was_not_meant(way):
    assert way(Notice(), [(700, 700)])


def test_a_line_that_only_passes_underneath_counts(way):
    assert way(Notice(), along([(500, 800), (1100, 800)]), known=True, drawn=True)


def test_several_waiting_behind_each_other(way):
    n = Notice(waiting=1)
    assert way(n, [(700, 700)]) and not n.up and n.pressed == 2


def test_one_that_will_not_go_is_reported(way, monkeypatch):
    own_clock(monkeypatch, module, sleep=lambda s: None)
    clock = iter(range(1000))
    own_clock(monkeypatch, module, monotonic=lambda: next(clock))
    with pytest.raises(ActionFailed, match="could not be moved aside"):
        way(Notice(sticks=True), [(700, 700)])


def test_a_call_or_alarm_is_never_moved(way):
    n = Notice(parts=[Element(1, "button", "Answer", (620, 900, 780, 950))])
    with pytest.raises(ActionFailed, match="could not be moved aside"):
        way(n, [(700, 700)])
    assert n.up and not n.pressed
