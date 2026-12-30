"""Instant commands skip the model, so anything unclear must not count as one."""
import pytest

from flugs import agent as agent_module
from flugs import instant, win32
from flugs.agent import Agent
from flugs.apps import AppIndex
from flugs.config import Settings
from flugs.executor import ActionFailed
from flugs.instant import Launch, Press, find, read
from flugs.uia import Element
from tests.test_window import ui  # noqa: F401


def app(process="notepad.exe", title="notes"):
    return win32.Window(7, title, "X", 1, process)


EDGE, EXCEL, FILES, SHELL = app("msedge.exe"), app("excel.exe"), app("explorer.exe"), app("windowsterminal.exe")


@pytest.mark.parametrize("said, win, keys", [
    ("Copy.", app(), "ctrl+c"), ("Please copy this", app(), "ctrl+c"), ("undo", app(), "ctrl+z"),
    ("Can you save it, please?", app(), "ctrl+s"), ("New tab", EDGE, "ctrl+t"), ("zoom in", EDGE, "ctrl+plus"),
    ("bold", EXCEL, "ctrl+b"), ("press escape", app(), "esc"), ("press control shift t", app(), "ctrl+shift+t"),
    ("hit the enter key", app(), "enter"), ("volume up", SHELL, "volumeup"), ("press page down", app(), "pagedown"),
])
def test_everyday_shortcuts(said, win, keys):
    assert read(said, win) == {"do": "key", "keys": keys}


@pytest.mark.parametrize("said, win", [
    ("copy the total into the email", app()), ("save it as a pdf", app()), ("scroll down until you see receipt 90", EDGE),
    ("undo the last three changes", app()), ("write an email to Priya", app()), ("type a reply", app()),
    ("don't save", app()), ("delete it", app()), ("undo", FILES),  # may delete a file that was just copied
    ("copy", SHELL), ("paste", SHELL), ("press control c", SHELL), ("click save", SHELL),
    ("zoom in", EXCEL),  # Ctrl and plus inserts cells there
    ("save", EDGE), ("save", app("ms-teams.exe")), ("underline", EDGE), ("refresh", app()),
    ("find", app("outlook.exe")),  # Ctrl+F forwards a message there
    ("again", app()), ("yes", app()), ("", app()), ("close the window", app()),
])
def test_everything_else_goes_to_the_model(said, win):
    assert read(said, win) is None


@pytest.mark.parametrize("said", ["press delete", "press alt f4", "press windows l"])
def test_harmful_keys_are_never_pressed_at_once(said):
    assert not isinstance(read(said, FILES), dict)  # at most a button of that name, which has its own check


def test_again_repeats_only_what_is_safe_to_repeat():
    scroll = {"do": "scroll", "amount": 5}
    assert read("again", app(), scroll) is scroll
    assert read("a bit more", EDGE, {"do": "key", "keys": "ctrl+plus"})
    assert read("again", app(), {"do": "key", "keys": "ctrl+v"}) is None
    assert read("again", app(), {"do": "click", "id": 3}) is None


def test_names():
    assert read("click save", app()) == Press("save", frozenset(instant.CLICKABLE))
    assert read("Click on the Save button.", app()).kinds == {"button", "splitbutton"}
    assert read("open the File menu", app()) == Press("file", frozenset({"menuitem"}))
    assert read("press home", app()).name == "home"  # as likely a button as a key
    assert read("open Excel", app()) == Launch("excel")


def e(i, kind, name, **more):
    return Element(i, kind, name, (0, 0, 20, 20), **more)


def test_only_one_clear_match_is_pressed():
    save = Press("save", frozenset(instant.CLICKABLE))
    assert find(save, [e(1, "button", "&Save (Ctrl+S)"), e(2, "button", "Save as")]).id == 1
    assert find(save, [e(1, "button", "Save"), e(2, "button", "Save")]) is None
    assert find(save, [e(1, "button", "Save", enabled=False)]) is None
    assert find(save, [e(1, "text", "Save")]) is None
    assert find(Press("send", save.kinds), [e(1, "button", "Send later")]) is None


def test_apps_only_open_when_there_is_no_doubt():
    index = AppIndex()
    index._apps = {"Google Chrome": "a", "Excel": "b", "Excel Viewer": "c", "Team Calendar": "d", "My Calendar": "e"}
    assert index.sure("excel") is None  # still loading, and it must not wait
    index._ready.set()
    assert (index.sure("chrome"), index.sure("excel"), index.sure("notepad")) == ("Google Chrome", "Excel", "notepad")
    assert index.sure("calendar") is None and index.sure("budget") is None


@pytest.fixture
def agent(monkeypatch):
    a = Agent(Settings(), lambda *_: None)
    a.did = []
    monkeypatch.setattr(agent_module.win32, "foreground", lambda: 7)
    monkeypatch.setattr(agent_module.win32, "is_own", lambda hwnd: False)
    monkeypatch.setattr(agent_module.win32, "describe", lambda hwnd: app())
    monkeypatch.setattr(a.executor, "run", lambda action, obs: a.did.append(action) or "done")
    monkeypatch.setattr(a.inspector, "elements", lambda *_, **__: [e(4, "button", "Save"), e(5, "button", "Send")])
    return a


def ask(a, text):
    a._inbox = [text]
    return a._instant()


def test_a_simple_command_never_reaches_the_model(agent):
    assert ask(agent, "click save") and agent.did == [{"do": "click", "id": 4}]
    assert agent.history[0] == "USER: click save" and not agent._inbox


@pytest.mark.parametrize("change", [
    lambda a: setattr(a, "talking", True), lambda a: a.history.append("YOU (ask): Undo or keep?"),
    lambda a: setattr(a.settings, "instant", False)])
def test_when_it_must_wait_for_the_model(agent, change):
    change(agent)
    assert not ask(agent, "undo") and not agent.did and agent._inbox == ["undo"]


def test_an_unknown_name_is_left_for_the_model(agent):
    assert not ask(agent, "click publish") and agent._inbox == ["click publish"] and not agent.did


def test_a_refusal_ends_it_but_a_failure_goes_to_the_model(agent, monkeypatch):
    def fail(message):
        def run(action, obs):
            raise ActionFailed(message)
        return run

    monkeypatch.setattr(agent.executor, "run", fail("the user did not allow this"))
    assert ask(agent, "click send")
    monkeypatch.setattr(agent.executor, "run", fail("“Save” is no longer there"))
    assert not ask(agent, "click save") and agent._inbox == ["click save"] and "no longer there" in agent.history[-1]  # its words are taken in like any others


@pytest.mark.parametrize("said, where", [
    ("minimise this window", "minimize"), ("Minimize.", "minimize"), ("maximise it", "maximize"),
    ("move this to the left", "left"), ("put the window on the right side of the screen", "right"), ("snap this right", "right"),
    ("minimise this and open Excel", None), ("move this file to the left folder", None), ("move Priya to the right", None)])
def test_moving_windows(said, where):
    assert read(said, app()) == ({"do": "place", "where": where} if where else None)


@pytest.mark.parametrize("said, text", [
    ("scroll to the contact form", "contact form"), ("scroll down to Receipt 90.", "receipt 90"), ("jump to pricing", "pricing"),
    ("scroll to the end", None), ("scroll to the next page", None), ("scroll to a", None)])
def test_scrolling_straight_to_something(said, text):
    assert read(said, app()) == ({"do": "find", "text": text} if text else None)


@pytest.mark.parametrize("spoken", [True, False])
def test_a_spoken_send_gets_the_pause_and_a_typed_one_does_not(agent, spoken):
    """Speech can be misheard, or come from somebody else in the room."""
    had = []
    agent.executor.review = agent._review
    agent.executor.run = lambda action, obs: had.append(agent.executor.review) or "pressed “Send”"
    agent.spoken = spoken
    assert ask(agent, "click send")
    assert had == [agent._review if spoken else None]
    assert agent.executor.review == agent._review and agent.executor.vet == agent._vet  # and the next step is looked after as usual


def test_the_window_says_whether_it_was_spoken(ui, monkeypatch):
    seen = []
    monkeypatch.setattr(ui.agent, "submit", lambda text: seen.append((text, ui.agent.spoken)))
    ui._submit("click send", spoken=True)
    ui._submit("click send")
    assert seen == [("click send", True), ("click send", False)]
