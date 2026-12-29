"""A step that failed before anything was pressed can be done again. One that failed after that has to be looked at first."""
import pytest

from flugs import agent, win32
from tests.whole_app import App, Pc, Thing, act, running


def test_only_what_goes_down_counts(monkeypatch):
    monkeypatch.setattr(win32.user32, "SendInput", lambda n, *a: n)
    monkeypatch.setattr(win32, "presses", 0)
    win32._send([win32._mouse(0x0001)])
    assert win32.presses == 0
    win32._send([win32._mouse(0x0002), win32._mouse(0x0004)])
    assert win32.presses == 1
    win32._send([win32._key(65), win32._key(65, up=True)])
    assert win32.presses == 2


def test_what_windows_refused_doesnt_count(monkeypatch):
    monkeypatch.setattr(win32.user32, "SendInput", lambda n, *a: 0)
    monkeypatch.setattr(win32, "presses", 0)
    with pytest.raises(win32.InputBlocked):
        win32._send([win32._key(65)])
    assert win32.presses == 0


@pytest.mark.parametrize("went, words", [(0, "Nothing was pressed"), (1, "look before you do it again")])
def test_the_model_is_told(monkeypatch, tmp_path, went, words):
    with running(monkeypatch, tmp_path) as start:
        pc = Pc(App(1, "Plan", "plan.exe", [Thing("button", "Save", (100, 100, 200, 140))]))
        desk = start(pc, [act({"do": "click", "x": 150, "y": 150}, {"do": "look"}), act({"do": "done", "text": "I looked."})], check_work=False)

        def fails(action, obs):
            win32.presses += went
            raise agent.ActionFailed("the program closed")
        monkeypatch.setattr(desk.agent.executor, "run", fails)
        desk.ask("Set the plan up as we said")
        line = next(h for h in desk.agent.history if h.startswith("FAILED"))
        assert words in line, line
