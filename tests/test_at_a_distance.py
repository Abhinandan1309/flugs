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
    monkeypatch.setattr(takeover.win32, "idle_seconds", lambda: 0.0)  # Windows calls all of it input
    monkeypatch.setattr(takeover.win32, "sent_last", 0.0)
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


@pytest.mark.parametrize("idle, ours, taken", [
    (0.0, 0.0, True),  # Windows knows of input just now: a hand
    (30.0, 0.0, False),  # nobody has touched anything for half a minute, so a program moved the pointer
    (0.1, 0.1, False),  # the last input was our own click, after which the program put the pointer on a button
])
def test_a_program_that_moves_the_pointer_is_not_a_hand(monkeypatch, idle, ours, taken):
    clock, spot, fired = [1000.0], [(500, 400)], []
    monkeypatch.setattr(takeover.win32, "cursor", lambda: spot[0])
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: False)
    monkeypatch.setattr(takeover.win32, "idle_seconds", lambda: idle and idle + clock[0] - 1000)
    monkeypatch.setattr(takeover.win32, "sent_last", 1000 - ours if ours else 0.0)
    watch, left = takeover.Takeover(lambda: fired.append(1), lambda: None, lambda: None), [20]

    def sleep(_):
        clock[0] += 0.02
        left[0] -= 1
        if left[0] == 18:
            spot[0] = 800, 300
        if not left[0]:
            raise KeyboardInterrupt
    own_clock(monkeypatch, takeover, sleep=sleep, monotonic=lambda: clock[0])
    watch.arm(0)
    with pytest.raises(KeyboardInterrupt):
        watch._poll()
    assert bool(fired) == taken and watch.active != taken
    assert taken or any("another program" in x for x in watch.seen)


@pytest.mark.parametrize("reach, free", [(0, True), (1, True), (3, True), (40, False)])
def test_a_trembling_mouse_does_not_keep_it_paused_for_ever(monkeypatch, reach, free):
    """Windows calls every pixel input, so it never went on and seemed to have stopped listening."""
    clock = [1000.0]
    monkeypatch.setattr(takeover.win32, "cursor", lambda: (500, 400))
    monkeypatch.setattr(takeover.win32, "idle_seconds", lambda: 0.01 if reach else clock[0] - 1000)
    own_clock(monkeypatch, takeover, monotonic=lambda: clock[0])
    watch = takeover.Takeover(lambda: None, lambda: None, lambda: None)
    watch._follow((700, 400))  # they took the mouse
    waits = []
    for i in range(300):  # six seconds
        clock[0] += 0.02
        spot = 700 + i % 2 * reach, 400
        watch._follow(spot)
        watch._seen_at = spot
        waits.append(watch.let_go() > 1.5)
    assert any(waits) == free
    watch.last_key = clock[0]  # a key is always a person
    assert not reach or watch.let_go() < 1.5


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


def watched(monkeypatch, seconds, at, idle, sent=lambda t: 0.0, far=False, each=lambda watch, t: None):
    """Lets the watcher look at a made-up mouse for so long. `at`, `idle` and `sent` say how things are at a time."""
    clock, fired = [0.0], []
    monkeypatch.setattr(takeover.win32, "cursor", lambda: at(clock[0]))
    monkeypatch.setattr(takeover.win32, "idle_seconds", lambda: idle(clock[0]))
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: far)
    monkeypatch.setattr(takeover.win32, "sent_last", 0.0)
    monkeypatch.setattr(takeover.win32, "trail", [])

    def sleep(_):
        clock[0] += 0.02
        takeover.win32.sent_last = 1000 + sent(clock[0])
        each(watch, clock[0])
        if clock[0] > seconds:
            raise KeyboardInterrupt
    own_clock(monkeypatch, takeover, sleep=sleep, monotonic=lambda: 1000 + clock[0])
    watch = takeover.Takeover(lambda: fired.append(clock[0]), lambda: None, lambda: None)
    watch.arm(0)
    with pytest.raises(KeyboardInterrupt):
        watch._poll()
    return watch, fired


@pytest.mark.parametrize("wheel, free", [(False, True), (True, False)])
def test_reading_with_the_wheel_keeps_the_mouse_theirs(monkeypatch, wheel, free):
    """The pointer hardly moves then, and only trembles as it would with nobody there."""
    waits = []

    def each(watch, t):
        if wheel and int(t * 50) % 25 == 0:  # twice a second
            watch._used = 1000 + t
        waits.append(t > 1 and watch.let_go() > 1.5)
    watched(monkeypatch, 10, lambda t: (900 + int(t * 50) % 2, 300), lambda t: 0.0, each=each)
    assert any(waits) == free


@pytest.mark.parametrize("flags, used", [(0, False), (0x0001, True), (0x0020, True), (0x0400, True), (0x0800, True)])
def test_a_button_or_the_wheel_is_told_from_a_movement(flags, used):
    report = bytes(4) + bytes([48]) + bytes(takeover.HEADER - 5) + bytes(4) + flags.to_bytes(2, "little") + bytes(6) + (3).to_bytes(4, "little") * 2 + bytes(4)
    assert takeover.pressed_or_turned(report) is used
    assert not takeover.pressed_or_turned(bytes([1]) + report[1:])  # the keyboard's


@pytest.mark.parametrize("at, taken", [
    (lambda t: (500 + int(max(0, t - 0.2) * 600), 400), True),  # a hand goes on
    (lambda t: (900, 300) if t > 0.2 else (500, 400), False),  # a program puts it on a button, in one go
])
def test_a_hand_is_noticed_while_a_long_text_is_typed(monkeypatch, at, taken):
    """All input looks like our own then, because the keys follow each other within milliseconds."""
    _, fired = watched(monkeypatch, 2, at, lambda t: 0.0, sent=lambda t: t)
    assert bool(fired) == taken and (not taken or fired[0] < 0.4)


def test_a_jump_from_long_ago_does_not_make_the_next_one_a_hand(monkeypatch):
    def each(watch, t):
        if abs(t - 1.06) < 0.001:  # our next step moves the pointer, before it was clear what the jump had been
            watch._baseline = (100, 100)
    at = lambda t: (500, 400) if t < 1 else (900, 700) if t < 1.05 else (100, 100) if t < 3 else (1200, 200)  # noqa: E731
    watch, fired = watched(monkeypatch, 4, at, lambda t: 0.0, far=True, each=each)
    assert not fired and any("a single jump" in x for x in watch.seen)


def test_after_our_own_step_a_jump_is_forgotten(monkeypatch):
    monkeypatch.setattr(takeover.win32, "cursor", lambda: (100, 100))
    watch = takeover.Takeover(lambda: None, lambda: None, lambda: None)
    watch._jump = 1.0, 900, 700
    with watch.injecting():
        pass
    assert watch._jump is None


@pytest.mark.parametrize("own", [True, False])
def test_a_key_in_a_window_of_ours_keeps_the_keyboard_there(monkeypatch, own):
    monkeypatch.setattr(takeover.win32, "is_own", lambda hwnd: own)
    said, paused = [], []
    watch = takeover.Takeover(lambda: paused.append(1), lambda: None, lambda: None)
    monkeypatch.setattr(watch, "_later", lambda fn: fn())
    watch.writing, watch.active = said.append, True
    for vk in (0x10, 0x41, 0x0D, 0x42, 0x1B):  # Shift, a letter, Enter, a letter, Esc
        watch._real_key(vk)
    assert (said, paused) == (([True, False, True, False], []) if own else ([], [1]))


def test_a_minimised_window_is_put_back_where_it_really_was(monkeypatch):
    """Windows says that it is far outside every screen, and there it opened again."""
    class Windows:  # one window
        normal, show = (200, 100, 1400, 900), 2

        def GetWindowPlacement(self, hwnd, p):
            p._obj.show, p._obj.normal = self.show, win32.w.RECT(*self.normal)

        def SetWindowPlacement(self, hwnd, p):
            r = p._obj.normal
            self.show, self.normal = p._obj.show, (r.left, r.top, r.right, r.bottom)
            return 1

        def SetWindowPos(self, hwnd, after, x, y, wide, high, flags):
            self.normal = x, y, x + wide, y + high

        def ShowWindowAsync(self, hwnd, how):
            self.show = {9: 1, 6: 2, 3: 3}[how]
        IsWindow = lambda self, hwnd: 1  # noqa: E731
        IsIconic = lambda self, hwnd: self.show == 2  # noqa: E731
        IsZoomed = lambda self, hwnd: self.show == 3  # noqa: E731
    desk = Windows()
    monkeypatch.setattr(win32, "user32", desk)
    monkeypatch.setattr(win32, "window_rect", lambda hwnd: (-32000, -32000, -31840, -31972) if desk.show == 2 else desk.normal)
    spot = win32.spot_of(7)
    desk.normal, desk.show = (0, 0, 960, 1040), 1  # moved to the left half meanwhile
    assert win32.was_small(spot) and win32.put_back(7, spot)
    assert (desk.normal, desk.show) == ((200, 100, 1400, 900), 2)
