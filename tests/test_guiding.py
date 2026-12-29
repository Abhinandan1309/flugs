"""Teaching: the person has the mouse, and the next step comes as soon as they have clicked."""
import threading
import time

import pytest

from flugs import agent as agent_module
from flugs.agent import WORKING, Interrupted
from tests.test_realtime import agent, seen  # noqa: F401


@pytest.fixture
def person(agent, monkeypatch):  # noqa: F811
    class Person:
        down, own = False, False

        def click(self, after=0.0, changes=True):
            def go():
                self.down = True
                time.sleep(0.05)
                self.down = False
                if changes:
                    agent.watcher.version += 1
            threading.Timer(after, go).start()
    p = Person()
    monkeypatch.setattr(agent_module.win32, "mouse_pressed", lambda: p.down)
    monkeypatch.setattr(agent_module.win32, "is_own", lambda h: p.own)
    monkeypatch.setattr(agent.watcher, "settled", lambda since: True)
    agent._pointed, agent.state = True, WORKING
    agent.takeover.last_touch = agent.takeover.last_key = 0.0
    return p


def test_the_next_step_comes_right_after_the_click(agent, person):  # noqa: F811
    person.click(after=0.3)
    began = time.monotonic()
    agent._watch({"seconds": 30}, seen())
    assert 0.3 < time.monotonic() - began < 0.7 and "the user clicked" in agent.history[-1]
    assert agent._guiding and not agent.takeover.active  # their mouse isn't taking anything over


def test_what_lights_up_under_the_mouse_is_no_step(agent, person):  # noqa: F811
    def hover():
        agent.takeover.last_touch = time.monotonic()
        agent.watcher.version += 1
    threading.Timer(0.1, hover).start()
    person.click(after=0.6)
    began = time.monotonic()
    agent._watch({"seconds": 30}, seen())
    assert time.monotonic() - began > 0.55 and "clicked" in agent.history[-1]


def test_a_click_that_changes_nothing_is_looked_at_too(agent, person):  # noqa: F811
    person.click(changes=False)
    began = time.monotonic()
    agent._watch({"seconds": 30}, seen())
    assert time.monotonic() - began < 1.2 and "clicked" in agent.history[-1]


def test_a_click_on_our_own_windows_does_not_count(agent, person):  # noqa: F811
    person.own = True
    person.click()
    agent._watch({"seconds": 1}, seen())
    assert "done nothing yet" in agent.history[-1]


def test_typing_counts_once_they_pause(agent, person):  # noqa: F811
    threading.Timer(0.2, lambda: setattr(agent.takeover, "last_key", time.monotonic())).start()
    began = time.monotonic()
    agent._watch({"seconds": 30}, seen())
    assert 1.1 < time.monotonic() - began < 1.8 and "typed" in agent.history[-1]


def test_it_can_be_stopped_and_taking_over_guards_the_mouse_again(agent, person):  # noqa: F811
    agent._guiding = True
    agent._hands_on()
    assert not agent._guiding and not agent._pointed and agent.takeover.active
    agent._pointed = agent._stop = True
    with pytest.raises(Interrupted):
        agent._watch({"seconds": 30}, seen())
