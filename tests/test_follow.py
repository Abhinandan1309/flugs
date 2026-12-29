"""Circles, arrows and labels stay on what they're about."""
import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from flugs import follow, marks, win32
from flugs.follow import Anchor, Finder
from flugs.marks import Marks


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def world(monkeypatch):
    """One window that can be moved, covered and minimised."""
    state = {"at": (100, 100, 700, 700), "over": 7, "small": 0}
    monkeypatch.setattr(win32, "window_rect", lambda h: state["at"])
    monkeypatch.setattr(win32, "window_at", lambda x, y: state["over"])
    monkeypatch.setattr(win32, "is_own", lambda h: h == 1)
    monkeypatch.setattr(win32, "pid_of", lambda h: {7: 70, 8: 80, 71: 70}.get(h, 0))

    class User32:
        IsWindowVisible = staticmethod(lambda h: True)
        IsIconic = staticmethod(lambda h: state["small"])

        def __getattr__(self, name):
            return getattr(real, name)
    real = win32.user32
    monkeypatch.setattr(win32, "user32", User32())
    monkeypatch.setattr(Finder, "watch", lambda self, anchors: None)  # no real app to ask
    return state


def circle(m, text="", **more):
    m.note(text, (200, 200, 280, 230), shape="circle", about=(7, "button", "Save", (200, 200, 280, 230)), **more)


def test_a_circle_moves_with_its_window(app, world):
    m = Marks(lambda t: None)
    circle(m, "This saves it", name="save")
    was, card = m.canvas.shapes[0][1], m.notes[0][0].pos()
    world["at"] = (150, 130, 750, 730)
    m.track()
    assert m.canvas.shapes[0][1] == was.translated(50, 30) and m.notes[0][0].pos() - card == was.translated(50, 30).topLeft() - was.topLeft()
    assert m.named["save"][1] is m.canvas.shapes[0] is m.notes[0][1]
    m.remove("save")
    assert not m.canvas.shapes and not m.notes and not m.anchors


def test_it_hides_while_covered_and_comes_back(app, world):
    m = Marks(lambda t: None)
    circle(m, "This saves it")
    for key, away, back in (("over", 8, 7), ("small", 1, 0)):
        world[key] = away
        m.track()
        assert not m.canvas.shapes and not m.notes[0][0].isVisible()
        world[key] = back
        m.track()
        assert len(m.canvas.shapes) == 1 and m.notes[0][0].isVisible()
    for ours in (1, 71):  # our own card, or a menu of the same app
        world["over"] = ours
        m.track()
        assert m.canvas.shapes
    world["over"] = 8
    m.track()
    m.notes[0][0].x.click()  # closed while put away
    world["over"] = 7
    m.track()
    assert not m.canvas.shapes and not m.anchors
    m.clear()


def test_it_follows_scrolling_and_goes_when_the_control_does(app, world):
    m = Marks(lambda t: None)
    circle(m)
    a, finder = m.anchors[0], Finder()
    answer = [((200, 120, 280, 150), True)]

    class Asked:
        def _call(self, *args, **more):
            return answer[0]
    finder.look(a, Asked())
    m.track()
    assert a.now() == (200, 120, 280, 150) and m.canvas.shapes[0][1].top() == QRect(200, 120, 80, 30).top()
    answer[0] = (200, 20, 280, 50), False  # scrolled out of view
    finder.look(a, Asked())
    m.track()
    assert not m.canvas.shapes
    answer[0] = None  # an app that doesn't answer says nothing
    finder.look(a, Asked())
    assert a.seen is False
    answer[0] = (200, 220, 280, 250), True
    finder.look(a, Asked())
    m.track()
    assert m.canvas.shapes
    m.clear()


def test_a_control_that_was_never_found_stays_with_the_window(app, world):
    a = Anchor(7, "button", "Save", (200, 200, 280, 230))

    class Asked:
        def _call(self, *args, **more):
            return None, False
    Finder().look(a, Asked())
    assert a.now() == (200, 200, 280, 230)


def test_a_label_keeps_its_line(app, world):
    m = Marks(lambda t: None)
    m.note("Save", (200, 200, 280, 230), about=(7, "button", "Save", (200, 200, 280, 230)))
    assert m.canvas.shapes[0][-1] == "thin"
    world["at"] = (100, 180, 700, 780)
    m.track()
    line, target = m.canvas.shapes[0], QRect(200, 280, 81, 31)
    assert target.adjusted(-2, -2, 2, 2).contains(QRect(*line[2][1], 1, 1).topLeft())
    m.clear()


def test_a_growing_reply_keeps_the_same_card(app):
    m = Marks(lambda t: None)
    m.note("79: DeepSeek", name="reply")
    card, tall = m.notes[0][0], m.notes[0][0].height()
    m.note("79: DeepSeek\n80: Kimi\n81: idle", name="reply")
    assert m.notes[0][0] is card and card.height() > tall and card.text.endswith("81: idle")
    m.clear()


def test_a_click_shows_where_it_lands(app):
    m = Marks(lambda t: None)
    m.tap(300, 200)
    assert m._tap.isVisible() and m._tap.geometry().center() == QRect(268, 168, 64, 64).center()
    m._tap._begun -= 1
    m._tap._tick()
    assert not m._tap.isVisible()


def test_a_new_mark_is_never_taken_for_an_older_one():
    """Python gives the address of something that is gone to the next thing, so that can't tell two marks apart."""
    keys = set()
    for _ in range(200):
        a = Anchor(7, "button", "Save", (0, 0, 9, 9))
        keys.add(a.key)
        del a
    assert len(keys) == 200


def test_a_circle_by_position_fits_the_button_it_falls_on():
    from flugs.agent import Agent
    from flugs.config import Settings
    from flugs.executor import Observation
    from flugs.uia import Element
    from flugs.win32 import Window
    ex = Agent(Settings(), lambda *_: None).executor
    obs = Observation(Window(1, "T", "T", 1, "t.exe"), [], [Element(1, "document", "Page", (0, 0, 1000, 1000)), Element(2, "button", "Save", (100, 960, 190, 990))], (0, 0), (1000, 1000))
    assert tuple(ex.mark({"do": "point", "x": 120, "y": 970}, obs)["rect"]) == (100, 960, 190, 990)
    assert tuple(ex.mark({"do": "point", "x": 500, "y": 500}, obs)["rect"]) == (478, 478, 522, 522)
