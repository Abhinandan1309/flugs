"""New words after a job: do they belong to it, or are they something else? A guess at “the same job” once brought an old
drawing back in the middle of booking tickets."""
import pytest

from flugs import executor as executor_module
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.plan import Requests, is_piece
from flugs.win32 import Window

NEW = ["book tickets on bookmyshow", "bookmyshow tickets for tonight", "tickets for a movie tonight", "youtube", "weather in bangalore", "apply for leave",
       "register for the event", "plan my day", "log in to jira", "screenshot this", "summarize my emails", "go to bookmyshow", "movie tickets", "knack calendar",
       "type rcb", "what is on my calendar", "leave letter for school", "news about isro"]
OLD = ["make it red", "the other one", "no, make it friday", "bigger", "a bit bigger", "in blue please", "on the left", "not that one", "two of them", "with a door",
       "actually Monday", "to Rahul", "the second one", "it should be green", "sorry, 5 pm", "darker", "48213, not 48231", "Rahul, not Priya", "blue not green"]


@pytest.mark.parametrize("said", NEW)
def test_something_new(said):
    r = Requests()
    r.hear("draw a house with mountains in paint")
    r.hear(said)
    assert not is_piece(said) and len(r) == 2


@pytest.mark.parametrize("said", OLD)
def test_a_piece_of_what_was_asked(said):
    r = Requests()
    r.hear("draw a house with mountains in paint")
    r.hear(said)
    assert is_piece(said) and len(r) == 1


def test_web_pages_stay_open_unless_they_ask(monkeypatch):
    page = Window(5, "BookMyShow - Edge", "Chrome_WidgetWin_1", 50, "msedge.exe")
    ex, closed = Agent(Settings(), lambda *a: None).executor, []
    ex.approve = lambda why: False
    for name, stand_in in (("describe", lambda h: page), ("responds", lambda h, *a: True), ("is_own", lambda h: False),
                           ("close", lambda h, check=None: closed.append(h) or "closed")):
        monkeypatch.setattr(executor_module.win32, name, stand_in)
    monkeypatch.setattr(ex, "_reach", lambda h: None)
    ex.opened.new_task()
    ex.opened.expect([])
    ex.opened.arrived([page], 5)  # we opened it ourselves
    obs = Observation(page, [page], [], (0, 0), (1000, 1000))
    with pytest.raises(ActionFailed, match="web pages stay open"):
        ex._do_close({}, obs)
    assert not closed
    ex.may_close = True
    ex._do_close({}, obs)
    assert closed == [5]


def test_the_model_is_told_not_to_slip_back_to_an_old_request():
    rules = Agent(Settings(), lambda *a: None)._system()
    assert "never go back to an older request instead" in rules and "every web page" in rules
