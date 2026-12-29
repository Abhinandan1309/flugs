"""The first reply is asked for while the last pause is still running, and used only if it was the end."""
import threading
import time

import pytest

from flugs import agent as agent_module
from flugs import voice
from flugs.agent import Agent, Guess
from flugs.config import Settings
from tests.test_realtime import seen
from tests.test_window import ui  # noqa: F401


class Model:
    """Counts what it is asked, and answers when told to."""

    def __init__(self):
        self.asked, self.go, self.finish = [], threading.Event(), ""

    def stream(self, messages, careful=False):
        self.asked.append(messages)
        self.go.wait(3)
        yield '{"do":"done",'
        yield '"text":"ok"}'
        self.finish = "stop"


@pytest.fixture
def ready(monkeypatch):
    """An agent that has shown the screen to the server while the person was talking."""
    out = []
    a = Agent(Settings(server_url="http://x"), lambda *e: out.append(e))
    monkeypatch.setattr(agent_module.win32, "foreground", lambda: 7)
    monkeypatch.setattr(agent_module.win32, "is_own", lambda hwnd: False)
    monkeypatch.setattr(agent_module.win32, "locked", lambda: False)
    monkeypatch.setattr(a.watcher, "settled", lambda since: True)
    monkeypatch.setattr(a.watcher, "first_look", lambda since, still=0: None)
    a.watcher.version, model = 3, Model()
    monkeypatch.setattr(a, "_get_brain", lambda: model)
    monkeypatch.setattr(a, "_observe", lambda since=0.0, **_: seen(version=a.watcher.version))
    a._ahead = seen(), 0
    a.out = out
    return a, model


def run(a, model, text):
    a._inbox = [text]
    model.go.set()
    a._task(model)


def test_the_same_words_use_the_reply_that_is_on_its_way(ready):
    a, model = ready
    a.guess("open the report")
    time.sleep(0.05)
    assert len(model.asked) == 1 and not a.out and not a.history  # asked, but nothing done
    run(a, model, "open the report")
    assert len(model.asked) == 1 and a.guessed == 1 and ("done", "ok") in a.out and a.history[0] == "USER: open the report"
    assert "USER: open the report" in str(model.asked[0]) and "still talking" not in str(model.asked[0])


@pytest.mark.parametrize("change", ["words", "screen", "window", "rule", "two"])
def test_anything_else_asks_again(ready, monkeypatch, change):
    a, model = ready
    a.guess("open the report")
    guess, text = a._guess, "open the report"
    if change == "words":
        text = "open the report and print it"
    elif change == "screen":
        a.watcher.version = 4
    elif change == "window":
        monkeypatch.setattr(agent_module.win32, "foreground", lambda: 8)
        monkeypatch.setattr(a, "_observe", lambda since=0.0, **_: seen(hwnd=8))
    elif change == "rule":
        a.rules = ["From now on, answer in French"]
    if change == "two":
        a._inbox = [text, "and print it"]
        model.go.set()
        a._task(model)
    else:
        run(a, model, text)
    assert len(model.asked) == 2 and a.guessed == 0 and guess._left and a._guess is None and ("done", "ok") in a.out


def test_carrying_on_talking_drops_it(ready):
    a, model = ready
    a.guess("open the report")
    guess = a._guess
    a.forget_guess()
    model.go.set()
    assert guess._left and list(guess) in ([], ['{"do":"done",'])  # ends, instead of waiting for ever


@pytest.mark.parametrize("why", ["instant", "busy", "off", "nothing seen"])
def test_when_not_to_ask_early(ready, why):
    a, model = ready
    if why == "busy":
        a.state = agent_module.WORKING
    elif why == "off":
        a.settings.read_ahead = False
    elif why == "nothing seen":
        a._ahead = None
    a.guess("scroll down" if why == "instant" else "open the report")
    assert a._guess is None and not model.asked


def test_a_server_error_is_reported_as_usual(ready):
    a, model = ready

    def broken(messages, careful=False):
        raise agent_module.BrainError("busy")
        yield
    model.stream = broken
    a.guess("open the report")
    with pytest.raises(agent_module.BrainError):
        run(a, model, "open the report")


def test_the_window_passes_on_only_real_requests(ui, monkeypatch):  # noqa: F811
    got = []
    monkeypatch.setattr(ui.agent, "guess", got.append)
    monkeypatch.setattr(ui.agent, "read_ahead", lambda: None)
    ui.settings.server_url = "http://x"
    for text in ("Open the report.", "Remember that Leah is my manager.", "From now on, answer in French.", "Move yourself to the left."):
        ui._on_voice("likely", text)
    assert got == ["Open the report."]
    ui.agent._guess = guess = Guess.__new__(Guess)
    ui._on_voice("words", "open the report and")
    assert guess._left and ui.agent._guess is None


def test_the_listener_says_what_is_likely_first(monkeypatch):
    from tests.test_voice import LOUD, QUIET
    import sys
    import types
    events = []

    class Stream:
        def __init__(self, callback, **_):
            self.callback = callback

        def __enter__(self):
            def play():
                for b in [LOUD] * 8 + [QUIET] * 22:
                    self.callback(b[:, None])
                    time.sleep(0.02)
            threading.Thread(target=play, daemon=True).start()

        def __exit__(self, *_): ...
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(InputStream=Stream))
    monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda b: b[0] > 0)
    for said, early in (("Open the report.", True), ("Stop.", False), ("Open the report and", False)):
        events.clear()
        v = voice.Voice(lambda k, t: events.append((k, t)))
        v._transcriber = lambda audio: said
        v.start()
        time.sleep(1.1)
        v.stop()
        time.sleep(0.1)
        kinds = [k for k, _ in events if k in ("likely", "heard")]
        assert kinds == (["likely", "heard"] if early else ["heard"]), (said, events)
