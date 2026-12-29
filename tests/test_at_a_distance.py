"""A PC used from somewhere else: no microphone, and every movement on the screen has to travel."""
from PIL import Image

import pytest

from flugs import theme, uia, win32, takeover
from flugs.uia import Element, Inspector
from tests.clock import own_clock


def test_nothing_moves_over_a_remote_connection(monkeypatch):
    monkeypatch.setattr(win32, "at_a_distance", lambda: True)
    steps = []
    assert not theme.moves() and theme.glide(None, 0, 10, 200, steps.append) is None and steps == [10]


def test_this_can_be_asked_at_any_time():
    assert win32.at_a_distance() in (True, False)


def test_a_slow_window_is_not_read_out_of_curiosity(monkeypatch):
    eye, now = Inspector(), [0.0]
    own_clock(monkeypatch, uia, monotonic=lambda: now[0])
    monkeypatch.setattr(eye, "_call", lambda *a, **k: now.__setitem__(0, now[0] + a[1] / 100) or [])
    assert eye.cheap(20)  # not known yet
    eye.inside(20), eye.inside(1)
    assert not eye.cheap(20) and eye.cheap(1)


def test_a_page_partly_on_another_screen_is_no_trouble(monkeypatch):
    """Once this ended the look at the screen with “Coordinate 'right' is less than 'left'”."""
    eye, frame = Inspector(), Image.new("RGB", (800, 600), "white")
    for rect in ((900, 0, 1700, 600), (-700, -500, 20, 30), (-32000, -32000, -31840, -31972), (700, 0, 1500, 600)):
        monkeypatch.setattr(win32, "window_rect", lambda h, rect=rect: rect)
        page = Element(1, "document", "", rect)
        assert eye._drawn(1, frame, (0, 0, 800, 600), [page], []) == []


@pytest.mark.parametrize("far, path, taken", [
    (True, [(500, 400)], False),  # the hand rests on the mouse, and the pointer jumps back to it
    (True, [(503, 401), (498, 402)], False),
    (True, [(500, 400), (520, 400), (560, 410)], True),  # they really move it
    (True, [(900, 700), (904, 703)], True),  # from anywhere, as soon as it goes on
    (True, [(900, 700)] * 9, False),  # put there in one jump, as when the window of the connection comes to the front
    (True, [(900, 700)] * 9 + [(880, 690), (860, 680)], True),
    (True, [(900, 700)] * 9 + [(901, 701)] * 9, False),
    (False, [(900, 700)], True),
    (False, [(500, 400)], True),  # on the PC itself only a real movement does this
])
def test_a_resting_hand_is_not_taking_over(monkeypatch, far, path, taken):
    spot, fired = [(500, 400)], []
    monkeypatch.setattr(takeover.win32, "cursor", lambda: spot[0])
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: far)
    watch = takeover.Takeover(lambda: fired.append(1), lambda: None, lambda: None)

    class Enough(Exception):
        pass

    def turns(_):
        if not steps:
            raise Enough
        steps.pop(0)()
    # only for this module: the clock is shared with the threads of other tests
    clock = [1000.0]
    own_clock(monkeypatch, takeover, sleep=lambda n: (clock.__setitem__(0, clock[0] + 0.02), turns(n)), monotonic=lambda: clock[0])

    def ours():  # Flugs moves the pointer to a button far away
        spot[0] = watch._baseline = 100, 100
    steps = [lambda: watch.arm(0), ours, *(lambda p=p: spot.__setitem__(0, p) for p in path), lambda: None]
    with pytest.raises(Enough):
        watch._poll()
    assert bool(fired) == taken
    assert taken == any("paused" in x for x in watch.seen) and (watch.seen or not far)  # the next log tells what it was


@pytest.mark.parametrize("pull, stopped", [([0] * 30, False), ([1, 2] * 15, False), ([9, 12, 15], True), ([40], True), ([5, 0] * 9, False)])
def test_a_hand_is_noticed_in_the_middle_of_a_line(monkeypatch, pull, stopped):
    fired = []
    watch = takeover.Takeover(lambda: fired.append(1), lambda: None, lambda: None)
    watch.active = True
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: False)
    monkeypatch.setattr(takeover.win32, "trail", [(0.0, 300, 300)])
    for off in pull:
        monkeypatch.setattr(takeover.win32, "cursor", lambda off=off: (300, 300 + off))
        watch.pulled_away()
    assert bool(fired) == stopped and watch.active != stopped


def test_late_echoes_in_the_middle_of_a_line_are_no_hand(monkeypatch):
    fired, now = [], takeover.time.monotonic()
    watch = takeover.Takeover(lambda: fired.append(1), lambda: None, lambda: None)
    watch.active = True
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: True)
    monkeypatch.setattr(takeover.win32, "trail", [(now, 300 + 14 * i, 300) for i in range(40)])
    for i in range(30):
        monkeypatch.setattr(takeover.win32, "cursor", lambda i=i: (300 + 14 * i, 300))  # where it was some moves ago
        assert not watch.pulled_away()
    assert not fired
