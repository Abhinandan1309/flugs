"""Two screens: a small main one, and a bigger one to its left that starts higher up, so it has negative coordinates."""
import threading

import numpy as np
import pytest

from flugs import agent as agent_module
from flugs import executor as executor_module
from flugs import instant, screen, win32
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.uia import Element
from flugs.win32 import Monitor, Window
from tests.clock import own_clock

MAIN = Monitor((0, 0, 1366, 768), (0, 0, 1366, 720), True)
LEFT = Monitor((-1920, -176, 0, 904), (-1920, -176, 0, 856), False)
BOTH = (MAIN, LEFT)
APP = Window(7, "Plan - Notepad", "Notepad", 1, "notepad.exe")


@pytest.mark.parametrize("said, act", [
    ("move this to the other screen", {"where": "", "screen": 2}), ("Put it on the left monitor.", {"where": "", "screen": 2}),
    ("move the window over to my second display", {"where": "", "screen": 2}),
    ("move this to the other screen full screen", {"where": "maximize", "screen": 2}),
    ("move it to the main screen", None), ("move this to the right screen", None), ("put this on the big screen", None),
    ("move this to the other screen and close it", None)])
def test_other_screen_said_in_words(said, act):
    a = instant.read(said, APP)
    a = instant.which_screen(a, MAIN, BOTH) if a and isinstance(a.get("screen"), str) else None
    assert a == ({"do": "place", **act} if act else None)


def test_other_screen_is_unclear_with_three_or_one():
    a = {"do": "place", "where": "", "screen": "other"}
    third = Monitor((1366, 0, 3286, 1080), (1366, 0, 3286, 1032), False)
    assert instant.which_screen(a, MAIN, (*BOTH, third)) is None and instant.which_screen(a, MAIN, (MAIN,)) is None
    assert instant.which_screen({**a, "screen": "right"}, MAIN, (*BOTH, third))["screen"] == 3


def look(monitor, monitors=BOTH, elements=()):
    return Observation(APP, [APP, Window(9, "Mail", "x", 2, "mail.exe")], list(elements), monitor.box[:2], monitor.size, monitors=monitors)


def test_points_and_controls_land_on_the_screen_that_was_seen():
    ex = Agent(Settings(), lambda *a: None).executor
    obs = look(LEFT, elements=[Element(3, "button", "Send", (-1000, -100, -900, -60))])
    assert ex._point({"x": 0, "y": 0}, obs) == (-1920, -176)
    assert ex._point({"x": 1000, "y": 1000}, obs) == (-1, 903)
    assert ex._point({"id": 3}, obs) == (-950, -80)


def test_the_model_is_told_which_screen_it_sees(monkeypatch):
    a = Agent(Settings(), lambda *x: None)
    monkeypatch.setattr(agent_module.win32, "monitor_of", lambda h: MAIN if h == 9 else LEFT)
    obs = look(LEFT, elements=[Element(3, "button", "Send", (-960, 364, -960, 364))])
    text = str(a.messages(obs)[-1]["content"])
    assert "You see screen 2" in text and "screen 1 is on the right" in text
    assert "1. Plan - Notepad (screen 2)" in text and "2. Mail (screen 1)" in text and "@500,500" in text
    assert "screens" not in str(a.messages(look(MAIN, (MAIN,)))[-1]["content"])


def test_place_on_a_screen(monkeypatch):
    ex, asked = Agent(Settings(), lambda *a: None).executor, []
    monkeypatch.setattr(executor_module.win32, "place", lambda *a: asked.append(a) or True)
    assert ex._do_place({"where": "left", "screen": 2, "window": 2}, look(MAIN)) == "put “Mail” on the left half of screen 2"
    assert ex._do_place({"where": "", "screen": 2}, look(MAIN)) == "moved “Plan - Notepad” to screen 2"
    assert asked == [(9, "left", LEFT), (7, "", LEFT)]
    for bad in ({"where": "left", "screen": 3}, {"where": "left", "screen": "2"}, {"where": ""}):
        with pytest.raises(ActionFailed):
            ex._do_place(bad, look(MAIN))
    with pytest.raises(ActionFailed, match="only one screen"):
        ex._do_place({"where": "left", "screen": 2}, look(MAIN, (MAIN,)))


class Shot:
    def __init__(self, box):
        self.size = box["width"], box["height"]
        self.raw = self.bgra = np.full(box["width"] * box["height"] * 4, 90, np.uint8).tobytes()


def test_the_picture_follows_the_front_window_and_survives_an_unplugged_screen(monkeypatch):
    front, opened, bad = {"at": MAIN}, [], {"left": 0}

    class Grabber:
        def __enter__(self):
            opened.append(1)
            return self

        def __exit__(self, *a): ...

        def grab(self, box):
            if bad["left"]:
                bad["left"] -= 1
                raise OSError("no such screen")
            return Shot(box)
    monkeypatch.setattr("mss.MSS", Grabber)
    monkeypatch.setattr(screen.win32, "monitor_of", lambda h: front["at"])
    w = screen.ScreenWatcher()
    w.follow = lambda: 7
    w.start()
    try:
        assert w.of(MAIN.box, 2) and w.latest()[0].size == (1366, 768)
        before = w.version
        front["at"] = LEFT
        assert w.of(LEFT.box, 2) and w.latest()[0].size == (1920, 1080) and w.origin == (-1920, -176) and w.version > before
        bad["left"], before = 2, len(opened)
        front["at"] = MAIN
        assert w.of(MAIN.box, 3) and w.latest()[0].size == (1366, 768) and len(opened) == before + 2 and not w.error
    finally:
        w.stop()


def test_a_capture_that_fails_for_a_while_is_waited_for_and_ends_nothing(monkeypatch):
    bad = {"grab": False, "open": False}

    class Grabber:
        def __enter__(self):
            if bad["open"]:
                raise OSError("the display is changing")
            return self

        def __exit__(self, *a): ...

        def grab(self, box):
            if bad["grab"]:
                raise OSError("no picture")
            return Shot(box)
    monkeypatch.setattr("mss.MSS", Grabber)
    monkeypatch.setattr(screen.win32, "monitor_of", lambda h: MAIN)
    w = screen.ScreenWatcher()
    w.follow = lambda: 7
    w.start()
    try:
        w.latest()
        thread = w._thread
        bad.update(grab=True, open=True)
        assert not w._stop.wait(0.3) and w.error
        threading.Timer(0.3, lambda: bad.update(grab=False, open=False)).start()
        assert w.latest()[0].size == (1366, 768) and not w.error and thread.is_alive()
        bad["grab"] = True
        w._stop.wait(0.3)
        with pytest.raises(RuntimeError):
            w.latest(0.1)
    finally:
        w.stop()


def test_a_change_beside_the_front_window_leaves_the_reply_standing(monkeypatch):
    a = Agent(Settings(), lambda *x: None)
    w, m, page = a.watcher, screen.Motion(), np.full((540, 960), 240, np.uint8)
    chat, up = Window(9, "Chat", "x", 2, "chat.exe"), {"windows": [APP, Window(9, "Chat", "x", 2, "chat.exe")], "front": 7, "title": APP.title}
    monkeypatch.setattr(win32, "foreground", lambda: up["front"])
    monkeypatch.setattr(win32, "is_own", lambda h: False)
    monkeypatch.setattr(win32, "describe", lambda h: Window(7, up["title"], "Notepad", 1, "notepad.exe"))
    monkeypatch.setattr(win32, "list_windows", lambda titled_only=True: up["windows"])
    monkeypatch.setattr(win32, "notifications", lambda: [])
    for name in ("frame", "window_rect"):
        monkeypatch.setattr(win32, name, lambda h: {7: (0, 0, 960, 1080), 11: (1000, 300, 1300, 700)}.get(h, (960, 0, 1920, 1080)))

    def capture(box=None):
        if box:
            l, t, r, b = (v // 2 for v in box)
            page[t:b, l:r] = 250 - page[t:b, l:r]
        w._keep(type("Shot", (), {"size": (1920, 1080)})(), (0, 0, 1920, 1080), m.changed(page.copy()), 1.0, m.stirs, m.where)

    def seen(elements=()):
        return Observation(APP, [APP, chat], list(elements), (0, 0), (1920, 1080), version=w.version)
    capture(), capture()
    obs, before = seen(), w.version
    capture((1300, 600, 1700, 700))
    assert w.version > before and a._still_true(obs) and a._still_true(obs)
    capture((300, 600, 700, 700))
    assert not a._still_true(obs)  # in the front window itself
    obs = seen()
    capture((1300, 600, 1700, 700))
    for what in ({"title": "Other - Notepad"}, {"windows": [APP]}, {"windows": [APP, chat, Window(12, "Reminder", "x", 5, "x.exe")]}, {"front": 9}):
        old = dict(up)
        up.update(what)
        a._elsewhere = ()
        assert not a._still_true(obs), what
        up.update(old)
    assert a._still_true(obs)
    menu = Window(11, "", "#32768", 1, "notepad.exe")
    monkeypatch.setattr(win32, "list_windows", lambda titled_only=True: up["windows"] if titled_only else [menu, *up["windows"]])
    obs = seen()
    capture((1020, 320, 1280, 600))
    assert not a._still_true(obs)  # in its menu, which hangs over the other window
    obs = seen()
    for _ in range(120):
        capture((1500, 800, 1700, 900)), capture(), capture()
    assert w.version - obs.version > 100 and not a._still_true(obs)  # too long ago to tell


def test_real_screens_are_listed_main_first():
    all_ = win32.monitors()
    assert all_ and all_[0].main and all_[0].box[:2] == (0, 0) and win32.monitor_of(0) in all_
    assert win32.side(LEFT, MAIN) == "left" and win32.side(MAIN, LEFT) == "right"


def test_a_page_that_has_just_begun_to_load_is_told_from_a_video_and_a_blinking_cursor(monkeypatch):
    from flugs import screen
    clock = [100.0]
    own_clock(monkeypatch, screen, monotonic=lambda: clock[0])
    shot = type("Shot", (), {"size": (320, 180)})()

    def play(watcher, seconds, stirs):
        for i in range(round(seconds / 0.05)):
            clock[0] += 0.05
            watcher._keep(shot, (0, 0, 320, 180), False, clock[0], stirs(i))
    watcher = screen.ScreenWatcher()
    play(watcher, 1, lambda i: True)  # a video was already playing
    clicked = clock[0]
    play(watcher, 1, lambda i: True)
    assert not watcher.loading(clicked)
    watcher = screen.ScreenWatcher()
    play(watcher, 1, lambda i: False)
    play(watcher, 0.3, lambda i: True)  # the button lights up under the pointer, and the spinner follows at once
    clicked = clock[0]
    play(watcher, 0.5, lambda i: True)
    assert watcher.loading(clicked)
    watcher = screen.ScreenWatcher()
    play(watcher, 2, lambda i: i % 11 == 0)  # a cursor
    assert not watcher.loading(clicked)
    play(watcher, 1, lambda i: False)
    clicked = clock[0]
    play(watcher, 0.2, lambda i: True)
    assert not watcher.loading(clicked)  # a button that only lights up
    play(watcher, 0.4, lambda i: True)
    assert watcher.loading(clicked)
    play(watcher, 0.4, lambda i: False)
    assert not watcher.loading(clicked)


def test_a_small_spinner_stirs_and_a_text_cursor_does_not():
    import numpy as np
    from flugs.screen import Motion
    motion, page = Motion(), np.zeros((180, 320), np.uint8)
    motion.changed(page.copy())
    page[50:53, 60:61] = 255
    motion.changed(page.copy())
    assert not motion.stirs
    page[80:86, 100:106] = 200
    motion.changed(page.copy())
    assert motion.stirs
    motion.changed(page.copy())
    assert not motion.stirs
