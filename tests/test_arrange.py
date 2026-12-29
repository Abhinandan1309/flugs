"""Moving windows by name, on one or two screens, in many wordings. Everything unclear is left to the model."""
import itertools
import random

import pytest

from flugs import arrange
from flugs.win32 import Monitor, Window

MAIN = Monitor((0, 0, 1366, 768), (0, 0, 1366, 720), True)
LEFT = Monitor((-1920, -176, 0, 904), (-1920, -176, 0, 856), False)
BOTH = (MAIN, LEFT)
XL = Window(1, "Budget.xlsx - Excel", "XLMAIN", 11, "excel.exe")
NOTE = Window(2, "plan.txt - Notepad", "Notepad", 12, "notepad.exe")
EDGE = Window(3, "Holiday plans", "Chrome_WidgetWin_1", 13, "msedge.exe")
CODE = Window(4, "main.py - Visual Studio Code", "Chrome_WidgetWin_1", 14, "code.exe")
CALC = Window(5, "Calculator", "ApplicationFrameWindow", 15, "applicationframehost.exe")
ALL = [XL, NOTE, EDGE, CODE, CALC]
ABOUT = {11: "Microsoft Excel", 12: "Notepad", 13: "Microsoft Edge", 14: "Visual Studio Code", 15: "Application Frame Host"}


@pytest.fixture(autouse=True)
def names(monkeypatch):
    monkeypatch.setattr(arrange.win32, "described", lambda pid: ABOUT.get(pid, ""))


def moves(said, front=NOTE, windows=ALL, screens=BOTH, at=None):
    got = arrange.read(said, front, windows, screens, of=lambda h: (at or {}).get(h, MAIN))
    return got and [(m.window.hwnd, m.where, m.screen) for m in got]


@pytest.mark.parametrize("said, want", [
    ("put excel on screen 2", [(1, "", 2)]), ("Put Excel on the second monitor, please.", [(1, "", 2)]),
    ("can you move the calculator to monitor two", [(5, "", 2)]), ("excel on screen 2", [(1, "", 2)]),
    ("Notepad on the left, Edge on screen 2", [(2, "left", None), (3, "", 2)]),
    ("put notepad on the left and excel on the right", [(2, "left", None), (1, "right", None)]),
    ("put excel on the left half of screen 2", [(1, "left", 2)]), ("put excel on screen 2 on the left", [(1, "left", 2)]),
    ("put excel on screen too, and notepad on the left", [(1, "", 2), (2, "left", None)]), ("move vs code to the other screen", None), ("move visual studio code to the other screen", [(4, "", 2)]),
    ("move the browser to the left screen", [(3, "", 2)]), ("put the browser top right", [(3, "top-right", None)]),
    ("maximise excel on screen 2", [(1, "maximize", 2)]), ("make excel full screen on the other monitor", [(1, "maximize", 2)]),
    ("put excel on screen 2 full screen", [(1, "maximize", 2)]), ("minimize the calculator", [(5, "minimize", None)]),
    ("put excel on screen 2 and maximise it", [(1, "", 2), (1, "maximize", None)]),
    ("put excel and notepad on screen 2", [(1, "", 2), (2, "", 2)]),
    ("put excel and notepad side by side", [(1, "left", 1), (2, "right", 1)]),
    ("excel and edge side by side on screen 2", [(1, "left", 2), (3, "right", 2)]),
    ("move everything to screen 2", [(n, "", 2) for n in range(1, 6)]),
    ("put this on screen 2, left half", [(2, "left", 2)]), ("move this to the other screen", [(2, "", 2)]),
    ("Can you put excel on my second screen and notepad on this one", [(1, "", 2), (2, "", 1)]), ("put excel here", [(1, "", 1)]),
    ("put excel on the left and notepad on the right on screen 2", [(1, "left", 2), (2, "right", 2)]), ("excel left, edge right", [(1, "left", None), (3, "right", None)]),
    ("minimise everything", [(n, "minimize", None) for n in range(1, 6)]), ("minimize everything except excel", [(n, "minimize", None) for n in (2, 3, 4, 5)]),
    ("hide all windows but this one", [(n, "minimize", None) for n in (1, 3, 4, 5)]), ("bring excel to the front", [(1, "front", None)]), ("put excel on top", [(1, "front", None)]),
    ("show me the calculator", [(5, "front", None)]), ("switch to the browser", [(3, "front", None)]), ("put my excel sheet on screen 2", [(1, "", 2)]),
    ("close everything except excel", None), ("minimize everything else", None), ("show me the sales figures", None), ("go to the next page", None), ("switch to dark mode", None),
    ("bring up the budget", None), ("put it on top", None), ("show me how to use excel", None), ("put teams on screen two and mute it", None), ("swap excel and notepad", None),
    # not only about windows, unclear, or not open: for the model
    ("put excel on screen 3", None), ("put word on screen 2", None), ("move the picture to the right", None),
    ("put the title on the left", None), ("put excel on screen 2 and close it", None), ("put excel on screen 2 and add a total", None),
    ("move the second paragraph to the top", None), ("put 5 on the left", None), ("excel", None), ("put excel", None),
    ("what is on screen 2", None), ("read what's on the left screen", None), ("open excel on screen 2", None), ("on screen 2", None),
    ("don't put excel on screen 2", None), ("why is excel on screen 2", None)])
def test_said_in_words(said, want):
    assert moves(said) == want


def test_two_windows_of_one_program_are_for_the_model():
    assert moves("put excel on screen 2", windows=[*ALL, Window(6, "Costs.xlsx - Excel", "XLMAIN", 11, "excel.exe")]) is None


def test_the_second_screen_is_not_the_main_one_wherever_the_window_is():
    assert moves("put excel on the second screen", at={1: LEFT}) == [(1, "", 2)]  # it is there already, and stays
    assert moves("put excel on the other screen", at={1: LEFT}) == [(1, "", 1)]
    assert moves("put excel on the left screen", at={1: LEFT}) == [(1, "", 2)]


def test_ten_thousand_combinations():
    """Every program with every place in every wording, one, two or three at a time."""
    rng = random.Random(7)
    names = {1: ("excel", "Microsoft Excel", "the excel window"), 2: ("notepad", "my notepad"), 3: ("edge", "the browser", "microsoft edge"),
             4: ("visual studio code", "code"), 5: ("calculator", "the calculator app")}
    verbs = ("put", "move", "send", "throw", "bring", "drag", "")
    places = [("on screen 2", ("", 2)), ("on the second screen", ("", 2)), ("to monitor two", ("", 2)), ("over to the other display", ("", 2)), ("onto the left screen", ("", 2)),
              ("on the main screen", ("", 1)), ("on screen one", ("", 1)), ("on the left", ("left", None)), ("to the right half", ("right", None)), ("in the top left corner", ("top-left", None)),
              ("at the bottom", ("bottom", None)), ("on the right side of screen 2", ("right", 2)), ("in the bottom right corner of the other screen", ("bottom-right", 2)), ("on screen 2 maximised", ("maximize", 2))]
    for _ in range(10000):
        chosen = rng.sample(list(names), rng.choice((1, 1, 2, 3)))
        parts, want = [], []
        for n in chosen:
            place, (where, screen) = rng.choice(places)
            parts.append(" ".join(x for x in (rng.choice(verbs), rng.choice(names[n]), place) if x))
            want.append((n, where, screen))
        if len(want) == 2 and {want[0][1], want[1][1]} == {"left", "right"} and not want[0][2] and want[1][2]:
            continue  # the screen may be meant for both
        said = rng.choice(("", "please ", "can you ", "okay now ")) + rng.choice((" and ", ", ", ", and ", " and then ")).join(parts) + rng.choice(("", ".", " please", " for me"))
        assert moves(rng.choice((said, said.capitalize()))) == want, said


def test_words_that_only_look_like_it_are_left_alone():
    things = ("the chart", "my name", "a table", "the logo", "slide 3", "this sentence", "the total", "column B", "his email", "a note")
    ends = ("on the left", "to the right", "at the top", "on the top left", "in the bottom right corner")
    for a, b, c in itertools.product(("put", "move", "add", "write"), things, ends):
        assert moves(f"{a} {b} {c}") is None, (a, b, c)
