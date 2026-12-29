"""Matching how DeepSeek and Kimi are used to being run."""
import pytest

from flugs.agent import Agent
from flugs.brain import ActionParser
from flugs.safety import RISKY
from flugs.uia import Element


def read(text):
    p = ActionParser()
    return [*p.feed(text), *p.finish()], p.broken


@pytest.mark.parametrize("line, action", [
    ("pyautogui.click(x=0.52, y=0.31)", {"do": "click", "x": 520, "y": 310}),
    ("pyautogui.click(0.5, 0.25, clicks=2)", {"do": "click", "x": 500, "y": 250, "count": 2}),
    ("pyautogui.rightClick(0.1, 0.2)", {"do": "click", "x": 100, "y": 200, "button": "right"}),
    ("pyautogui.moveTo(0.1, 0.2)  # hover", {"do": "move", "x": 100, "y": 200}),
    ('pyautogui.write("a, (b)", interval=0.02)', {"do": "type", "text": "a, (b)"}),
    ('pyautogui.press("tab", presses=3)', {"do": "key", "keys": "tab", "repeat": 3}),
    ('pyautogui.hotkey("ctrl", "s")', {"do": "key", "keys": "ctrl+s"}),
    ("pyautogui.scroll(-5)", {"do": "scroll", "amount": 5}), ("pyautogui.scroll(300)", {"do": "scroll", "amount": -3}),
    ("time.sleep(1)", {"do": "wait", "seconds": 1})])
def test_kimis_python_is_understood(line, action):
    assert read(line + "\n") == ([action], "")


def test_a_whole_program():
    got, broken = read('```python\nimport pyautogui\npyautogui.click(x=0.5, y=0.5)\npyautogui.write("hi")\n```\n{"do":"look"}\n')
    assert [a["do"] for a in got] == ["click", "type", "look"] and not broken


@pytest.mark.parametrize("line", ["pyautogui.click(x=640, y=400)", "pyautogui.click()", "pyautogui.write(open('x').read())",
                                  "pyautogui.dragTo(0.5, 0.5)", "pyautogui.click(0.5, -0.1)", "time.time()"])
def test_what_is_unclear_stops_there(line):
    got, broken = read(line + '\n{"do":"key","keys":"enter"}\n')
    assert got == [] and broken


def el(*rect):
    return Element(1, "menuitem", "x", rect)


def test_the_picture_is_cut_to_the_window_and_its_menus():
    screen = (-1920, -176, 0, 904)
    around = Agent._around
    assert around([], (-1500, 0, -700, 500), screen) == (-1500, 0, -700, 500)
    assert around([el(-800, 400, -500, 700)], (-1500, 0, -700, 500), screen) == (-1500, 0, -500, 700)  # a menu hangs out of it
    assert around([], (-1500, 0, 300, 500), screen) == (-1500, 0, 0, 500)  # half on the other screen
    assert around([], (-1928, -184, 8, 860), screen) is None and around([], (-900, 0, -800, 60), screen) is None


@pytest.mark.parametrize("name, asks", [("Create account", True), ("Register", True), ("Book now", True), ("Make public", True),
                                        ("Address book", False), ("Registered users", False), ("Accounts", False)])
def test_more_buttons_that_need_a_yes(name, asks):
    assert bool(RISKY.search(name)) is asks
