"""Something was asked for wrongly: it is corrected on the way, or taken back afterwards."""
import pytest

from flugs import executor as x
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import Observation
from flugs.fits import Fit
from flugs.plan import TAKE_BACK
from flugs.uia import Element
from flugs.win32 import Window
from tests.test_progress import DONE, LOOK, Brain, run  # noqa: F401


@pytest.mark.parametrize("said,yes", [
    ("undo that", True), ("Undo everything you just did", True), ("put it back", True), ("please change it back", True), ("revert the last change", True),
    ("sorry, I told you the wrong number, put it back", True), ("I said it wrong", True), ("take that back", True), ("make it how it was before", True),
    ("I didn't mean that", True), ("I gave you the wrong name", True), ("put everything back the way it was", True),
    ("turn it back on", False), ("give it back to me", False), ("don't undo it", False), ("write back to Priya", False), ("go back", False), ("send it back to him", False),
    ("switch it back off", False), ("email Asha about lunch", False), ("what is wrong with this file", False), ("find the wrong total", False)])
def test_wanting_it_undone_is_recognised(said, yes):
    assert bool(TAKE_BACK.search(said)) is yes


def test_the_model_sees_how_to_take_it_back(run):  # noqa: F811
    a, _ = run(Brain([{"do": "type", "text": "new"}, LOOK], [DONE]), ask="change the title")
    a._asked, a._inbox = False, ["undo that"]
    seen = []

    class Watching(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]) + str(messages[1]["content"]))
            return super().stream(messages, careful)
    a._task(Watching([LOOK], [DONE]))
    assert "USER: undo that" in seen[0].split("So far")[0] and "TAKE BACK (from the app)" in seen[0] and "OK type text='new'" in seen[0]
    assert a.history[a._job] == "USER: change the title"  # the job it is about stays in view
    a._asked, a._inbox = False, ["open Excel"]
    a._task(Brain([DONE]))
    assert sum(h.startswith("TAKE BACK") for h in a.history) == 1


def test_with_nothing_done_there_is_nothing_to_explain(run):  # noqa: F811
    a, _ = run(Brain([DONE]), ask="undo that")
    assert not any(h.startswith("TAKE BACK") for h in a.history)


def test_the_old_value_is_kept(monkeypatch):
    a = Agent(Settings(), lambda *_: None)
    e, win = a.executor, Window(7, "My profile", "x", 1, "odd.exe")
    box = [Element(1, "edit", "Phone", (0, 0, 50, 20), value="98450 11223")]
    monkeypatch.setattr(e, "_front", lambda obs: win)
    monkeypatch.setattr(e.inspector, "focused", lambda: box)
    for name, value in (("foreground", lambda: 7), ("is_browser", lambda h: False), ("text_box", lambda: 0), ("held_keys", lambda: []),
                        ("type_chunk", lambda t: None), ("press", lambda k: None), ("is_own", lambda h: False)):
        monkeypatch.setattr(x.win32, name, value)
    obs = Observation(win, [], box, (0, 0), (1000, 1000), None, 1, 0.0)
    say = lambda t: e.run({"do": "type", "text": t}, obs)  # noqa: E731
    e.run({"do": "key", "keys": "ctrl+a"}, obs)
    say("77777 ")
    box[0] = Element(1, "edit", "Phone", (0, 0, 50, 20), value="77777 ")
    say("00000")  # the rest of the same text
    assert a._before({"do": "type"}) == " (it held '98450 11223' before)" and a._before({"do": "click"}) == ""
    box[0] = Element(1, "edit", "Phone", (0, 0, 50, 20), value="")
    e.run({"do": "key", "keys": "tab"}, obs)
    say("x")
    assert a._before({"do": "type"}) == ""
    e.run({"do": "key", "keys": "tab"}, obs)
    box[0] = Element(1, "edit", "Note", (0, 0, 50, 20), value="w" * 300)
    say("x")
    assert a._before({"do": "type"}) == ""  # a long text has ctrl+z


def test_deleting_what_was_made_by_mistake_was_asked_for():
    f = Fit()
    f.heard("make a folder called Contracts")
    f.heard("undo that")
    assert f.doubt("delete", "Permanently delete “Contracts”", "Files", []) == "" and "Contracts" in f.request
    f.heard("open the news page please and read it to me")
    assert f.doubt("delete", "Permanently delete “Contracts”", "Files", [])
