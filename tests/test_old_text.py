"""Notepad comes back with what the person wrote last time. Something new must not land in the middle of it."""
import pytest

from flugs import kits
from flugs import executor as executor_module
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed
from flugs.opened import wants_old_text
from flugs.uia import Element
from flugs.win32 import Window

PAD = Window(3, "Rent and passwords - Notepad", "x", 30, "notepad.exe")


@pytest.mark.parametrize("said, yes", [
    ("open Notepad and write hello", False), ("write a shopping list in Notepad", False), ("add a shopping list in Notepad", False),
    ("open Notepad and write this down: call Asha", False), ("write an update for the team", False), ("note that the end user called", False),
    ("write a leave letter from 28 December to the end of the month", False), ("write a leave letter for school in Notepad", False),
    ("write a mail saying we continue the project and edit the plan later", None), ("draft a note about my file being late", False),
    ("open Notepad and add milk to my list", True), ("please edit the letter", True), ("add milk to my list", True), ("add a line to the note", True), ("continue the letter", True), ("replace Monday with Friday", True),
    ("put the date at the top of it", True), ("append the total", True), ("rewrite it more politely", True), ("type hello in my notes", True)])
def test_is_it_about_what_is_there(said, yes):
    assert yes is None or wants_old_text(said) is yes  # None: a guess either way, and then the model is asked at worst


@pytest.fixture
def ex(monkeypatch):
    agent = Agent(Settings(), lambda *a: None)
    ex = agent.executor
    ex.agent, ex.box = agent, Element(0, "document", "Text editor", (0, 0, 900, 600), value="rent is due", focused=True)
    monkeypatch.setattr(ex.inspector, "focused", lambda: [ex.box] if ex.box else [])
    monkeypatch.setattr(executor_module.win32, "is_browser", lambda h: h == 7)
    ex.opened.new_task()
    ex.opened.brought(PAD.hwnd)
    return ex


def test_it_is_spared_and_said_once(ex):
    with pytest.raises(ActionFailed, match="ctrl\\+n"):
        ex._spare_old_text(PAD)
    ex._spare_old_text(PAD)  # a new page by now, or the model knows better
    ex.opened.brought(PAD.hwnd)  # coming back to what we wrote in this task
    ex._spare_old_text(PAD)
    ex.opened.new_task()
    ex.opened.brought(PAD.hwnd)
    with pytest.raises(ActionFailed):
        ex._spare_old_text(PAD)


@pytest.mark.parametrize("box", [
    Element(0, "document", "Text editor", (0, 0, 900, 600)), Element(0, "edit", "Message", (0, 0, 900, 200), value="Message"),
    Element(0, "edit", "Search", (0, 0, 300, 30), value="old words"), Element(0, "cell", "B2", (0, 0, 90, 20), value="4")])
def test_empty_pages_and_small_boxes_are_no_trouble(ex, box):
    ex.box = box
    ex._spare_old_text(PAD)


def test_a_full_note_that_was_in_front_already_is_spared_too(ex):
    ex.opened.new_task()  # nothing was opened or switched to: a leave letter once went into the top of a requirements file
    with pytest.raises(ActionFailed, match="where the cursor is"):
        ex._spare_old_text(PAD)
    ex._spare_old_text(PAD)  # they did mean this text


def test_the_request_can_mean_that_text(ex):
    ex.agent._request = "add milk to my list"
    ex._spare_old_text(PAD)


def test_typing_and_pasting_both_ask_first(ex, monkeypatch):
    monkeypatch.setattr(ex, "_front", lambda obs: PAD)
    for act in (lambda: ex._do_type({"text": "hello"}, None), lambda: ex._do_key({"keys": "Ctrl+V"}, None)):
        ex.opened.new_task()
        ex.opened.brought(PAD.hwnd)
        with pytest.raises(ActionFailed, match="nothing was entered"):
            act()


def test_the_same_words_are_not_typed_twice_by_oversight(ex):
    """“rcb” once came out as “rcbrcb”."""
    ex.box = Element(0, "document", "Text editor", (0, 0, 900, 600), value="rcb# requirements", focused=True)
    ex.opened.last_typed = PAD.hwnd, "rcb"
    with pytest.raises(ActionFailed, match="already there"):
        ex._not_twice(PAD, "rcb", [ex.box])
    ex._not_twice(PAD, "rcb", [ex.box])  # said once: they may want it twice


@pytest.mark.parametrize("last, text, value", [
    ((3, "rcb"), "rcb", "requirements"), ((3, "rcb"), "abc", "rcb abc"), ((4, "rcb"), "rcb", "rcb"), ((3, "a"), "a", "a"), ((0, ""), "rcb", "rcb")])
def test_words_that_got_lost_or_belong_elsewhere_are_typed(ex, last, text, value):
    ex.opened.last_typed = last
    ex._not_twice(PAD, text, [Element(0, "document", "Text editor", (0, 0, 900, 600), value=value)])


def test_a_key_or_a_new_request_in_between_makes_it_meant(ex, monkeypatch):
    monkeypatch.setattr(ex, "_front", lambda obs: PAD)
    monkeypatch.setattr(executor_module.win32, "foreground", lambda: PAD.hwnd)
    monkeypatch.setattr(executor_module.win32, "press", lambda *a: None)
    ex.opened.last_typed = PAD.hwnd, "rcb"
    ex._do_key({"keys": "down"}, executor_module.Observation(PAD, [PAD], [], (0, 0), (1000, 1000)))
    assert ex.opened.last_typed == (0, "")
    ex.opened.last_typed = PAD.hwnd, "rcb"
    ex.opened.new_task()
    assert ex.opened.last_typed == (0, "")


def test_the_model_is_told_to_say_which_email_it_means():
    for short in (False, True):
        rules = Agent(Settings(short_actions=short), lambda *a: None)._system()
        assert "sender and subject" in rules and "make sure the open one is it" in rules and "say which you covered" in rules


def test_drawing_needs_no_change_of_tools():
    """A rule to “click another tool” after each shape once made it go back and forth between tools all the time."""
    agent = Agent(Settings(), lambda *a: None)
    agent._kits = kits.wanted("open paint and draw a house")
    rules = agent._system()
    assert "click another tool" not in rules and "one pencil or brush for everything" in rules and "from corner to corner" in rules and "decide where each thing goes" in rules
