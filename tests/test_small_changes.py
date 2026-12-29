"""Watching must notice a single letter that appears, and what changed while the model was still thinking."""
import time

import numpy as np

from flugs import agent as agent_module
from flugs import executor as executor_module
from flugs import win32
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import Observation
from flugs.screen import Motion, ScreenWatcher
from flugs.win32 import Window

PAGE = np.full((384, 683), 200, np.uint8)


def with_mark(size=6, y=100, x=200):
    a = PAGE.copy()
    a[y:y + size, x:x + size] = 0
    return a


def watcher(*frames):
    w, m = ScreenWatcher(), Motion()
    for f in frames:
        m.changed(f)
        w.small, w._motion = m.last, m
    return w


def test_a_letter_counts_and_the_clock_does_not():
    assert watcher(PAGE, with_mark()).specks(PAGE) == 36
    assert watcher(PAGE, with_mark(y=370)).specks(PAGE) == 0  # on the taskbar
    assert watcher(PAGE).specks(PAGE) == 0 and watcher(PAGE).specks(None) == 0


def test_a_video_does_not_count():
    frames = [with_mark(30) if i % 2 else PAGE for i in range(40)]
    assert watcher(*frames, with_mark(30)).specks(PAGE) == 0
    both = with_mark(30)
    both[300:306, 600:606] = 0
    assert watcher(*frames, both).specks(PAGE) == 36  # but something new elsewhere does


def agent(monkeypatch, frames):
    a = Agent(Settings(), lambda *x: None)
    a.watcher = w = watcher(PAGE)
    later = iter(frames)

    def wait(_):
        f = next(later, None)
        if f is not None:
            w._motion.changed(f)
            w.small = w._motion.last
        time.sleep(0.02)
    monkeypatch.setattr(w, "wait", wait)
    monkeypatch.setattr(agent_module, "LASTS", 0.1)
    return a


def seen(version=0, grey=PAGE):
    return Observation(Window(1, "a", "b", 2, "c.exe"), [], [], (0, 0), (1366, 768), version=version, since=0.0, grey=grey)


def test_a_small_change_ends_the_watch(monkeypatch):
    a = agent(monkeypatch, [with_mark()])
    a._acted = 0.0
    a._watch({"seconds": 1}, seen())
    assert a.history[-1].endswith("the screen changed")


def test_a_blinking_cursor_does_not(monkeypatch):
    a = agent(monkeypatch, [with_mark(5) if i // 3 % 2 else PAGE for i in range(200)])
    a._acted = 0.0
    a._watch({"seconds": 1}, seen())
    assert a.history[-1].endswith("no change")


def test_what_changed_while_it_was_thinking(monkeypatch):
    a = agent(monkeypatch, [])
    a.watcher.version, a._acted = 5, 0.0
    a._watch({"seconds": 1}, seen(version=4))
    assert "WATCHED 0.0 s: the screen changed" in a.history[-1]
    a._acted = 9.0  # it has done something since, which is what changed the screen
    a._watch({"seconds": 1}, seen(version=4))
    assert a.history[-1].endswith("no change")


def test_our_window_comes_back_after_a_drag(monkeypatch):
    calls = []
    monkeypatch.setattr(win32, "user32", type("U", (), {"IsWindowVisible": staticmethod(lambda h: h != 3), "ShowWindow": staticmethod(lambda h, how: calls.append((h, how)))}))
    try:
        with executor_module.win32.out_of_the_way([1, 3]):
            raise RuntimeError
    except RuntimeError:
        pass
    assert calls == [(1, 0), (1, 8)]
