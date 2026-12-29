"""Asking the model before the screen has settled must never mean acting on an old picture."""
import json
import threading
import time

import pytest

from flugs import agent as agent_module
from flugs import win32
from flugs.agent import Agent, Stale
from flugs.config import Settings
from flugs.executor import Interrupted, Observation


@pytest.fixture
def agent(monkeypatch):
    a = Agent(Settings(), lambda *_: None)
    monkeypatch.setattr(agent_module.win32, "foreground", lambda: 7)
    monkeypatch.setattr(agent_module.win32, "is_own", lambda hwnd: False)
    a.watcher.version = 3
    return a


def seen(version=3, since=None, hwnd=7):
    window = win32.Window(**{**{f: 0 for f in win32.Window.__dataclass_fields__}, "hwnd": hwnd, "title": "", "cls": "", "process": ""})
    return Observation(window, [], [], (0, 0), (100, 100), None, version, time.monotonic() if since is None else since)


class Brain:
    """Starts to answer at once; `before` runs just ahead of the first action."""

    def __init__(self, before=lambda: None):
        self.before = before

    def stream(self, messages, careful=False):
        self.before()
        yield '{"do":"done","text":"ok"}'


def test_answer_is_dropped_when_the_screen_changes_meanwhile(agent):
    def move():
        agent.watcher.version += 1

    with pytest.raises(Stale):
        agent._step(Brain(move), seen())
    assert not any("ok" in line for line in agent.history)


def test_answer_is_dropped_when_another_window_comes_forward(agent):
    with pytest.raises(Stale):
        agent._step(Brain(), seen(hwnd=8))


def test_first_action_is_held_until_the_screen_has_settled(agent, monkeypatch):
    release = time.monotonic() + 0.3
    monkeypatch.setattr(agent.watcher, "settled", lambda since: time.monotonic() > release)
    assert agent._step(Brain(), seen()) == (True, True)
    assert time.monotonic() >= release


def test_a_screen_that_never_stops_does_not_block_for_ever(agent):
    assert agent._step(Brain(), seen(version=1, since=time.monotonic() - 5), final=True) == (True, True)


def test_watch_ends_on_a_change_and_can_be_stopped(agent):
    def change():
        agent.watcher.version += 1

    threading.Timer(0.3, change).start()
    started = time.monotonic()
    agent._watch({"seconds": 30}, seen(version=agent.watcher.version))
    assert 0.25 < time.monotonic() - started < 2 and "the screen changed" in agent.history[-1]
    agent._stop = True
    with pytest.raises(Interrupted):
        agent._watch({"seconds": 30}, seen(version=agent.watcher.version))


def test_fastest_sends_a_smaller_picture_and_the_model_knows_the_time(agent):
    assert agent._frame_width() == 1680
    agent.settings.model_speed = "fastest"
    assert agent._frame_width() == 1100
    assert "Time now: " in agent.messages(seen())[-1]["content"]


def test_a_rest_between_actions_can_be_interrupted(agent):
    agent._stop = True
    with pytest.raises(Interrupted):
        agent._rest(5)


class Writes:
    """A model that writes one long text, then says it's done."""

    def __init__(self, text, then=lambda: None):
        self.reply, self.then = json.dumps({"do": "type", "text": text}), then

    def stream(self, messages, careful=False):
        for i in range(0, len(self.reply), 9):
            if i > len(self.reply) // 2:
                self.then()
            yield self.reply[i:i + 9]


TEXT = "This is a long message that goes on for a while, so typing can begin before it is all written."


@pytest.fixture
def typing(agent, monkeypatch):
    agent.ran = []
    monkeypatch.setattr(agent.executor, "run", lambda a, obs: agent.ran.append(a["text"]) or "typed")
    monkeypatch.setattr(agent.executor, "can_type_early", lambda obs: True)
    return agent


def some_typed(agent):
    """Called by the model half-way through its reply: waits for typing to have begun."""
    end = time.monotonic() + 2
    while not agent.ran and time.monotonic() < end:
        time.sleep(0.01)
    return bool(agent.ran)


def test_long_text_goes_in_while_it_is_being_written(typing):
    before_the_end = []
    typing._step(Writes(TEXT, lambda: before_the_end.append(some_typed(typing))), seen())
    assert all(before_the_end) and len(typing.ran) > 1 and "".join(typing.ran) == TEXT
    assert sum("OK type" in line for line in typing.history) == 1
    assert f"typed {len(TEXT)} characters" in typing.history[-1]


def test_where_text_could_send_something_it_is_checked_whole(typing, monkeypatch):
    monkeypatch.setattr(typing.executor, "can_type_early", lambda obs: False)
    typing._step(Writes(TEXT), seen())
    assert typing.ran == [TEXT]


def test_an_interruption_reports_what_was_already_typed(typing):
    def stop():
        some_typed(typing)
        typing._stop = True

    with pytest.raises(Interrupted):
        typing._step(Writes(TEXT, stop), seen())
    assert "Already typed" in typing.history[-1]


@pytest.mark.parametrize("process,title,kind,password,early", [
    ("notepad.exe", "Untitled", "document", False, True), ("notepad.exe", "Untitled", "button", False, False),
    ("cmd.exe", "Prompt", "document", False, False), ("chrome.exe", "Inbox - Gmail", "edit", False, False),
    ("ms-teams.exe", "Chat", "edit", False, False), ("chrome.exe", "Sign in", "edit", True, False)])
def test_early_typing_only_in_plain_text_fields(agent, monkeypatch, process, title, kind, password, early):
    from flugs.uia import Element
    monkeypatch.setattr(agent.inspector, "focused", lambda: [Element(1, kind, "x", (0, 0, 9, 9), password=password)])
    obs = seen()
    import dataclasses
    obs = dataclasses.replace(obs, window=dataclasses.replace(obs.window, process=process, title=title, cls=""))
    assert agent.executor.can_type_early(obs) is early


def test_the_server_can_reuse_everything_it_read_ahead(agent):
    agent.history = ["USER: earlier", "YOU (done): ok"]
    import dataclasses
    obs = dataclasses.replace(seen(), image="data:image/jpeg;base64,AAAA")
    ahead = agent.messages(obs, ahead=True)
    agent._note("USER: open the report")
    full = agent.messages(obs, words=1)
    assert full[:2] == ahead[:2] and full[2]["content"][:2] == ahead[2]["content"]
    assert "USER: open the report" in full[2]["content"][2]["text"]
    assert "open the report" not in full[1]["content"]


def test_reading_ahead_can_be_switched_off(agent, monkeypatch):
    monkeypatch.setattr(agent, "warm", lambda prepare=True: None)
    started = []
    monkeypatch.setattr(agent, "_read_ahead", lambda: started.append(1))
    agent.settings.server_url, agent.settings.read_ahead = "http://x", False
    agent.read_ahead()
    time.sleep(0.05)
    assert not started
    agent.settings.read_ahead = True
    agent.read_ahead()
    time.sleep(0.1)
    assert started


def test_a_locked_pc_is_reported_once_and_nothing_is_tried(monkeypatch):
    said, locked = [], [True]
    monkeypatch.setattr(agent_module.win32, "locked", lambda: locked[0])
    a = Agent(Settings(), lambda kind, text="", *_: said.append((kind, text)))
    monkeypatch.setattr(a, "_instant", lambda: pytest.fail("it tried to work on a locked PC"))
    threading.Thread(target=a._worker, daemon=True).start()
    a.submit("open Notepad")
    time.sleep(0.5)
    assert [text for kind, text in said if kind == "error"] == [agent_module.LOCKED] and a.state == agent_module.IDLE
    done = threading.Event()
    monkeypatch.setattr(a, "_instant", lambda: a._take_messages() and (done.set() or True))
    locked[0] = False
    a.submit("open Notepad")
    assert done.wait(2)  # it works again after unlocking


def test_a_pc_that_gets_locked_midway_stops_the_task(monkeypatch):
    a = Agent(Settings(), lambda *_: None)
    monkeypatch.setattr(agent_module.win32, "locked", lambda: True)
    with pytest.raises(agent_module.BrainError, match="locked"):
        a._task(None)

