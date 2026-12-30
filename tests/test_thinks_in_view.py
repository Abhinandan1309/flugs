"""Work placed by eye is thought through once the place is in view, and not only while the program is still to be opened."""
import pytest

from flugs import agent as module
from flugs.executor import Observation
from flugs.uia import Element
from flugs.win32 import Window
from tests.test_waiting_jobs import bench  # noqa: F401

DRAG = {"do": "drag", "points": [[20, 50], [60, 50], [60, 80], [20, 50]]}


def thoughts(bench, monkeypatch, ask, plays, front):  # noqa: F811
    """Which replies were thought through. `front` is the window at the start; every open brings up the next one."""
    at = [front]

    def screen():
        bench.looks += 1
        return Observation(Window(at[0], f"Window {at[0]}", "x", 1, "some.exe"), [], [Element(1, "button", "Pencil", (0, 20, 50, 35)),
                           Element(2, "text", f"look {bench.looks}", (0, 50, 50, 65))], (0, 0), (100, 100), version=3)

    def run(action, obs):
        at[0] += action["do"] == "open"
        return "ok"
    monkeypatch.setattr(module.win32, "foreground", lambda: at[0])
    bench.a._observe = lambda since=0.0, **_: screen()
    bench.a.executor.run = run
    model = bench.job(ask, lambda n: [plays[n - 1]] if n <= len(plays) else [{"do": "done", "text": "It is there."}])
    return model.thought[:len(plays)]


OPEN = {"do": "open", "name": "Paint"}


def test_the_canvas_is_seen_before_it_is_planned(bench, monkeypatch):  # noqa: F811
    assert thoughts(bench, monkeypatch, "open paint and draw a house", [OPEN, DRAG, DRAG], 1) == [True, True, False]


def test_once_is_enough_where_the_canvas_is_there_already(bench, monkeypatch):  # noqa: F811
    assert thoughts(bench, monkeypatch, "draw a house and save it", [DRAG, DRAG], 1) == [True, False]


def test_not_again_once_something_is_drawn_and_not_for_ever(bench, monkeypatch):  # noqa: F811
    assert thoughts(bench, monkeypatch, "draw a house in paint", [DRAG, OPEN, DRAG], 1) == [True, False, False]


def test_a_program_on_the_way_does_not_use_it_up_but_there_is_an_end(bench, monkeypatch):  # noqa: F811
    assert thoughts(bench, monkeypatch, "open paint and draw a house", [OPEN, OPEN, OPEN, DRAG], 1) == [True, True, True, False]


def test_other_jobs_are_as_quick_as_before(bench, monkeypatch):  # noqa: F811
    ask = "open the calendar and tell me what is on this afternoon"
    assert thoughts(bench, monkeypatch, ask, [OPEN, {"do": "click", "id": 1}], 1) == [True, False]


@pytest.mark.parametrize("ask", ["open paint and draw a house", "draw a house and save it"])
def test_the_setting_still_holds(bench, monkeypatch, ask):  # noqa: F811
    bench.a.settings.think_when_stuck = False
    assert not any(thoughts(bench, monkeypatch, ask, [OPEN, DRAG], 1))
