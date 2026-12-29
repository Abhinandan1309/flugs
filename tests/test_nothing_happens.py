"""A page that opens in a tab behind another window, and clicks by picture that never arrive."""
import dataclasses

import numpy as np
import pytest

from flugs import executor as executor_module
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import Observation
from flugs.progress import Progress
from flugs.uia import Element
from flugs.win32 import Window
from tests.clock import own_clock

EDGE = Window(5, "Movies - Edge", "Chrome_WidgetWin_1", 50, "msedge.exe")


def view(grey, title="Movies - Edge"):
    return Observation(dataclasses.replace(EDGE, title=title), [], [Element(1, "document", "Movies", (0, 0, 900, 700))], (0, 0), (1000, 1000), grey=grey)


def click(p, y, grey, **more):
    told = p.worked({"do": "click", "x": 500, "y": y}, view(grey, **more))
    p.worked({"do": "wait", "seconds": 1}, view(grey, **more))
    return told


def blank():
    return np.full((540, 960), 200, np.uint8)


def test_clicks_that_reach_nothing_are_noticed_wherever_they_go():
    p, told = Progress(), []
    for i, y in enumerate((230, 260, 300, 340, 380)):
        page = blank()
        page[60:70, 300:301] = 0 if i % 2 else 200  # the text cursor blinks in the search box
        told.append(click(p, y, page))
    assert told[0] == told[1] == ("", False) and "changed nothing at all" in told[2][0]
    assert click(p, 420, blank())[1]  # and then it stops and asks


def test_small_dots_on_a_picture_are_work():
    p, seen = Progress(), blank()
    for i in range(20):  # as in an annotation tool: each point changes one tiny part
        assert click(p, 200 + 20 * i, seen) == ("", False)
        seen = seen.copy()
        seen[100:102, 50 + 9 * i:52 + 9 * i] = 90


def test_many_dots_in_one_reply_and_new_pages_are_no_circle():
    p, one = Progress(), view(blank())
    assert all(p.worked({"do": "click", "x": 10 * i, "y": 50}, one) == ("", False) for i in range(12))
    p = Progress()
    assert all(click(p, 300, blank(), title=f"Page {i}") == ("", False) for i in range(5))


@pytest.fixture
def ex(monkeypatch):
    ex = Agent(Settings(), lambda *a: None).executor
    ex.approve = lambda why: True
    monkeypatch.setattr(executor_module.win32, "own_windows", set)
    return ex


def test_a_page_that_opens_in_a_tab_behind_is_brought_forward(ex, monkeypatch):
    paint, titles, front, clock = Window(1, "Untitled - Paint", "MSPaintApp", 10, "mspaint.exe"), ["News - Edge"], [1], [0.0]
    edge = lambda: Window(5, titles[-1], "Chrome_WidgetWin_1", 50, "msedge.exe")  # noqa: E731
    for name, does in (("list_windows", lambda *a, **k: [paint, edge()]), ("every_window", lambda: {1, 5}), ("foreground", lambda: front[0]),
                       ("describe", lambda h: paint if h == 1 else edge()), ("is_own", lambda h: False), ("activate", lambda h: front.__setitem__(0, h) or True)):
        monkeypatch.setattr(executor_module.win32, name, does)
    monkeypatch.setattr(executor_module.apps, "open_url", lambda url: titles.append("BookMyShow - Edge"))
    own_clock(monkeypatch, executor_module, monotonic=lambda: clock[0])
    own_clock(monkeypatch, executor_module, sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    said = ex._do_open({"target": "https://in.bookmyshow.com"}, Observation(paint, [paint], [], (0, 0), (1000, 1000)))
    assert said.startswith("opened") and front == [5] and clock[0] < 2
