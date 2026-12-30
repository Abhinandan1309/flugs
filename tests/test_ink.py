"""Drawing in a paint program has to leave ink, not a sketch on top of the screen."""
import re
from dataclasses import replace

import numpy as np
import pytest

from flugs import capture, win32
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation, along, as_ink, share_marked
from flugs.uia import Element
from test_progress import DONE, Brain, run  # noqa: F401

PAINT = win32.Window(7, "Untitled - Paint", "MSPaintApp", 1, "mspaint.exe")
NOTES = win32.Window(7, "Report - Word", "OpusApp", 1, "winword.exe")
LINE = {"do": "draw", "points": [[100, 100], [300, 100], [300, 300]]}


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(win32, "is_browser", lambda hwnd: False)


def test_a_sketch_in_paint_becomes_a_stroke():
    assert as_ink(LINE, PAINT, "draw a house") == {"do": "drag", "points": LINE["points"]}
    assert as_ink({**LINE, "fill": "#ff0000"}, PAINT)["points"][-1] == [100, 100]
    assert as_ink(LINE, NOTES, "draw a house") is None
    assert as_ink(LINE, PAINT, "show me where the fill tool is") is None
    assert as_ink({"do": "drag", "points": LINE["points"]}, PAINT) is None


def test_paint_pages_in_a_browser_count_too(monkeypatch):
    monkeypatch.setattr(win32, "is_browser", lambda hwnd: True)
    page = lambda title: win32.Window(7, title, "Chrome_WidgetWin_1", 1, "msedge.exe")
    assert as_ink(LINE, page("untitled - JS Paint")) and not as_ink(LINE, page("Sales chart"))


def test_the_agent_uses_the_mouse_for_it(run):  # noqa: F811
    from test_progress import screen
    view = screen()
    view.window = PAINT
    a, said = run(Brain([LINE], [DONE]), screens=[view], ask="draw a house")
    assert a.tried[0]["do"] == "drag" and not [v for k, v in said if k == "mark"]


def test_how_much_of_a_line_shows():
    before = np.full((60, 220, 3), 255, np.uint8)
    after = before.copy()
    spots = [(110, 130), (290, 130)]
    assert share_marked(before, after, spots, (100, 100)) == 0
    after[29:32, 10:100] = 0
    assert 0.3 < share_marked(before, after, spots, (100, 100)) < 0.7
    after[29:32, 10:191] = 0
    assert share_marked(before, after, spots, (100, 100)) == 1


@pytest.fixture
def paint(monkeypatch):
    """A canvas that takes the ink on the chosen try, or never."""
    ex = Agent(Settings(), lambda *a: None).executor
    ex.tries, ex.takes = [], 1
    ex.sheet = paper = np.full((1000, 1000, 3), 255, np.uint8)
    monkeypatch.setattr(win32, "window_at", lambda x, y: 7)
    monkeypatch.setattr(win32, "describe", lambda hwnd: PAINT)
    monkeypatch.setattr(win32, "is_browser_at", lambda x, y: False)
    monkeypatch.setattr(win32, "is_own", lambda hwnd: False)
    monkeypatch.setattr(win32, "out_of_reach", lambda hwnd: False)
    monkeypatch.setattr(win32, "notifications", lambda: [])
    monkeypatch.setattr(ex.inspector, "at", lambda x, y: [])
    monkeypatch.setattr(capture, "pixels", lambda box: paper[box[1]:box[3], box[0]:box[2]].copy())

    def ink(spots, rest, slowly=False, a=None):
        ex.tries.append(slowly)
        if len(ex.tries) == ex.takes:
            for x, y in along(spots):
                paper[y - 2:y + 3, x - 12:x + 13] = 0
                paper[y - 12:y + 13, x - 2:x + 3] = 0
    monkeypatch.setattr(ex, "_ink", ink)
    return ex


SCREEN = Observation(PAINT, [], [], (0, 0), (1000, 1000))
STROKE = {"do": "drag", "points": LINE["points"]}


def test_a_stroke_that_shows_is_done_once(paint):
    assert paint.run(STROKE, SCREEN) == "drew a line in #000000" and paint.tries == [False]


def test_a_missed_stroke_is_drawn_again_slowly(paint):
    paint.takes = 2
    assert paint.run(STROKE, SCREEN) == "drew a line in #000000" and paint.tries == [False, True]


def test_no_ink_at_all_is_said_plainly(paint):
    paint.takes = 0
    with pytest.raises(ActionFailed, match="left no mark"):
        paint.run(STROKE, SCREEN)
    assert "nothing on the screen changed" in paint.run(STROKE, SCREEN)  # white on white can be meant


@pytest.mark.parametrize("share", [0.5, 0.15])
def test_a_line_that_broke_off_is_said(paint, monkeypatch, share):
    """A tenth of a line was enough for "drew a line"."""
    def ink(spots, rest, slowly=False, a=None):
        way = along(spots)
        for x, y in way[:max(1, int(share * len(way)))]:
            paint.sheet[y - 2:y + 3, x - 12:x + 13] = paint.sheet[y - 12:y + 13, x - 2:x + 3] = (36, 28, 237)
    monkeypatch.setattr(paint, "_ink", ink)
    said = paint.run(STROKE, SCREEN)
    assert "in #ed1c24" in said and int(re.search(r"only about (\d+)%", said)[1]) <= 100 * share + 15


def test_a_line_that_begins_beside_the_picture_is_not_drawn(paint):
    on = replace(SCREEN, paper=Element(1, "pane", "Canvas", (300, 300, 900, 900)))
    with pytest.raises(ActionFailed, match="begins beside the picture"):
        paint.run({"do": "drag", "points": [[100, 40], [500, 500]]}, on)
    assert not paint.tries
    paint.run({"do": "drag", "points": [[295, 400], [500, 500]]}, on)  # just outside there may be a handle
    assert paint.tries


# -- shapes: a made-up Paint with a pencil and a rectangle tool, which keeps what it drew selected until there is a click elsewhere

TOOL, MOVE = 100, 200  # how its pointer looks on the picture, and over something that is selected
PAGE = (100, 100, 900, 700)


class Easel:
    def __init__(self, tool="rectangle") -> None:
        self.tool, self.at, self.down, self.trail = tool, (0, 0), None, []
        self.selected, self.done, self.misses, self.colour, self.clicks = None, [], 0, 0, 0
        self.lines, self.undone, self.jumps = [], 0, None

    def over(self) -> bool:
        s, (x, y) = self.selected, self.at
        return bool(s) and s[0] - 5 <= x <= s[2] + 5 and s[1] - 5 <= y <= s[3] + 5

    def look(self) -> int:
        x, y = self.at
        if not (PAGE[0] <= x < PAGE[2] and PAGE[1] <= y < PAGE[3]):
            return 1  # the plain arrow
        return MOVE if self.over() else TOOL

    def move(self, x, y) -> None:
        self.at = x, y
        if self.down:
            self.trail.append((x, y))

    def button(self, name, up=False, at=None) -> None:
        if self.jumps:  # The connection puts the pointer elsewhere at the worst moment
            self.at = self.jumps
        if at:
            self.move(*at)
        if not up:
            self.down, self.trail, self.held = self.at, [self.at], self.over()
            return
        (ax, ay), (bx, by), self.down = self.down, self.at, None
        if self.held:
            s, dx, dy = self.selected, bx - ax, by - ay
            self.selected = (s[0] + dx, s[1] + dy, s[2] + dx, s[3] + dy)
            return
        if self.selected:
            if self.tool != "select":
                self.done.append(self.selected)
            self.selected = None
        if (ax, ay) == (bx, by) and self.tool != "pencil":
            self.clicks += len(set(self.trail)) < 2
            return
        if self.misses:
            self.misses -= 1
        elif self.tool == "pencil":
            self.lines.append(self.trail)
        else:
            self.selected = min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)

    def press(self, keys) -> None:
        assert keys == "ctrl+z"
        self.undone += 1
        self.selected = None

    def pixels(self, box) -> np.ndarray:
        p = np.full((1000, 1000, 3), 255, np.uint8)
        for l, t, r, b in [*self.done, *([self.selected] if self.selected and self.tool != "select" else [])]:
            p[t - 2:b + 3, l - 2:l + 3] = p[t - 2:b + 3, r - 2:r + 3] = p[t - 2:t + 3, l - 2:r + 3] = p[b - 2:b + 3, l - 2:r + 3] = self.colour
        for line in self.lines:
            for x, y in along(line):
                p[y - 12:y + 13, x - 12:x + 13] = self.colour
        if self.selected:
            l, t, r, b = self.selected
            for x in range(l, r):  # as in Windows 11, with a handle to turn it above and a bar below
                p[t, x] = p[b, x] = 0 if x // 5 % 2 else 255
                p[t - 1, x] = p[b - 1, x] = 120 if (x + 3) // 9 % 2 else 255
            p[t - 32:t - 8, (l + r) // 2 - 12:(l + r) // 2 + 12] = p[b + 16:b + 40, (l + r) // 2 - 45:(l + r) // 2 + 45] = 60
            for y in range(t, b):
                p[y, l] = p[y, r] = 0 if y // 4 % 2 else 255
        return p[box[1]:box[3], box[0]:box[2]].copy()


@pytest.fixture
def easel(monkeypatch):
    from flugs.uia import Element
    ex, e = Agent(Settings(), lambda *a: None).executor, Easel()
    for name, new in {"window_at": lambda x, y: 7, "describe": lambda hwnd: PAINT, "is_browser_at": lambda x, y: False, "is_own": lambda hwnd: False,
                      "out_of_reach": lambda hwnd: False, "notifications": lambda: [], "move": e.move, "button": e.button, "press": e.press, "pointer": e.look,
                      "is_arrow": lambda look: look == 1, "window_rect": lambda hwnd: (0, 0, 1000, 1000)}.items():
        monkeypatch.setattr(win32, name, new)
    page = Element(1, "other", "Using Rectangle tool on Canvas", PAGE)
    inside = lambda x, y: PAGE[0] <= x < PAGE[2] and PAGE[1] <= y < PAGE[3]
    monkeypatch.setattr(ex.inspector, "at", lambda x, y: [page] if inside(x, y) else [Element(2, "other", "", (0, 0, 1000, 1000))])
    monkeypatch.setattr(ex.inspector, "elements", lambda *a, **k: [Element(3, "button", "Rectangle", (0, 0, 9, 9), state="on"), Element(4, "button", "Pencil", (0, 0, 9, 9), state="off")])
    monkeypatch.setattr(capture, "pixels", e.pixels)
    e.do = lambda action: ex.run({"do": "drag", **action}, SCREEN)
    return e


def shape(x, y, to_x, to_y):
    return {"x": x, "y": y, "to_x": to_x, "to_y": to_y}


def test_a_door_is_drawn_in_the_house_and_does_not_move_it(easel):
    assert easel.do(shape(300, 300, 600, 600)) == "dragged"
    assert easel.do(shape(400, 450, 460, 600)) == "dragged"
    assert easel.done == [(300, 300, 600, 600), (400, 450, 460, 600)] and not easel.selected


def test_what_was_only_selected_stays_selected_and_can_be_moved(easel):
    easel.tool = "select"
    easel.do(shape(300, 300, 600, 600))
    assert easel.selected == (300, 300, 600, 600)
    easel.do(shape(400, 400, 450, 420))
    assert easel.selected == (350, 320, 650, 620)


def test_something_that_moved_is_not_called_nothing(easel):
    """A still selected house, moved by its empty middle, shows nothing new there. That was called nothing, and the undo that followed took the house away."""
    easel.selected = 200, 200, 800, 650
    easel.look = lambda: TOOL  # and the pointer doesn't tell
    said = easel.do(shape(450, 400, 480, 430))
    assert "elsewhere" in said and "nothing" not in said and easel.selected == (230, 230, 830, 680)


def test_a_closed_line_with_a_shape_tool_becomes_that_shape(easel):
    said = easel.do({"points": [[300, 300], [500, 300], [500, 450], [300, 450], [300, 300]]})
    assert "drew it from corner to corner" in said and easel.done == [(300, 300, 500, 450)] and not easel.undone


def test_a_shape_that_was_not_meant_is_taken_away_again(easel):
    with pytest.raises(ActionFailed, match="left no mark.*chosen now: Rectangle.*nothing to undo"):
        easel.do({"points": [[300, 500], [400, 300], [500, 480], [600, 320], [700, 500], [500, 600], [300, 500]]})
    assert not easel.done and not easel.selected and easel.undone == 1


def test_an_open_line_with_a_shape_tool_is_not_called_nothing(easel):
    with pytest.raises(ActionFailed, match="drawn there, but it doesn't follow your line.*Rectangle.*ctrl\\+z once"):
        easel.do({"points": [[300, 500], [320, 300], [500, 640], [680, 300], [700, 600]]})


def test_a_missed_shape_is_drawn_again_slowly(easel):
    easel.misses = 1
    assert easel.do(shape(300, 300, 600, 600)) == "dragged" and easel.done == [(300, 300, 600, 600)]


def test_what_was_seen_is_said_when_nothing_shows(easel):
    easel.misses = 9
    said = easel.do(shape(300, 300, 600, 600))
    assert "nothing new shows" in said and "from 100,100 to 900,700" in said and "#ffffff" in said and "Rectangle" in said and "nothing to undo" in said
    assert not easel.undone and "Pencil" not in said


def test_a_press_beside_the_picture_is_named(easel):
    easel.misses = 9
    said = easel.do(shape(950, 300, 980, 600))
    assert "At 950,300 the pointer is a plain arrow" in said


def test_a_pencil_line_is_left_alone(easel):
    easel.tool = "pencil"
    assert easel.do({"points": [[300, 500], [400, 300], [500, 500], [300, 500]]}) == "drew a line in #000000" and not easel.clicks and not easel.undone


def test_the_model_is_told_where_the_picture_is_in_its_own_numbers():
    from dataclasses import replace
    from flugs.uia import Element
    agent = Agent(Settings(), lambda *a: None)
    seen = replace(SCREEN, paper=Element(0, "other", "Using Pencil tool on Canvas", PAGE))
    told = lambda: agent.messages(seen)[-1]["content"] if isinstance(agent.messages(seen)[-1]["content"], str) else agent.messages(seen)[-1]["content"][0]["text"]
    assert "goes from 100,100 to 900,700 (“Using Pencil tool on Canvas”)" in told()
    assert "picture to draw on" not in agent.messages(SCREEN)[-1]["content"]


def test_only_a_paint_program_is_searched_for_its_picture(monkeypatch):
    from flugs.uia import Element
    ex = Agent(Settings(), lambda *a: None).executor
    page = Element(1, "other", "Using Brushes tool on Canvas", (5, 147, 505, 447))
    monkeypatch.setattr(win32, "window_rect", lambda hwnd: (0, 0, 1920, 1040))
    monkeypatch.setattr(ex.inspector, "at", lambda x, y: [page] if x < 505 and 147 <= y < 447 else [])
    assert ex.paper_in(PAINT) is page and ex.paper_in(NOTES) is None  # a small picture in the corner


@pytest.mark.parametrize("jump", [(300, 300), (640, 700), (5, 5)])
def test_a_shape_comes_out_right_though_the_pointer_was_put_elsewhere(easel, jump):
    easel.jumps = jump
    easel.do(shape(300, 300, 600, 500))
    whole = [*easel.done, *([easel.selected] if easel.selected else [])]
    assert len(whole) == 1 and all(abs(a - b) <= 2 for a, b in zip(whole[0], (300, 300, 600, 500))), whole
