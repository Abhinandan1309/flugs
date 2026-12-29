"""After a task: our own windows may be closed, politely, and never the person's without asking."""
import subprocess
import sys
import time

import pytest

from flugs import agent as agent_module
from flugs import executor as executor_module
from flugs import instant, win32
from flugs.agent import Agent
from flugs.brain import read_short
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.forgive import OURS
from flugs.opened import EARLIER, NOW, Opened, wants_closing
from flugs.win32 import Window

MINE, CALC, NOTE = Window(1, "Budget", "x", 10, "excel.exe"), Window(2, "Calculator", "x", 20, "calc.exe"), Window(3, "a - Notepad", "x", 30, "notepad.exe")


def test_only_what_we_opened_is_ours():
    o = Opened()
    o.new_task()
    o.expect([MINE])
    o.arrived([CALC, MINE], CALC.hwnd)
    assert (o.whose(CALC), o.whose(MINE)) == (NOW, "")
    o.new_task()
    assert o.whose(CALC) == EARLIER
    assert o.whose(Window(2, "Mail", "x", 99, "mail.exe")) == ""  # the number was given to another program's window


def test_notes_that_come_back_with_notepad_are_the_persons():
    o = Opened()
    o.expect([MINE])
    old = Window(4, "my notes - Notepad", "x", 30, "notepad.exe")
    o.arrived([NOTE, old, MINE], NOTE.hwnd)
    o.follow([NOTE, old, MINE])
    assert (o.whose(NOTE), o.whose(old)) == (NOW, "")


def test_a_chat_app_brought_back_from_the_corner_is_the_persons():
    o, chat = Opened(), Window(8, "Chat", "x", 80, "chat.exe")
    o.expect([MINE], {8})
    o.arrived([chat], 8)
    o.follow([chat, MINE])
    assert o.whose(chat) == ""


def test_splash_screen_makes_way():
    o, splash, real = Opened(), Window(5, "Starting", "x", 50, "word.exe"), Window(6, "Document", "x", 50, "word.exe")
    o.expect([MINE])
    o.arrived([splash, MINE], 5)
    o.follow([real, MINE])
    assert o.whose(real) == NOW
    o.follow([Window(7, "Other", "x", 70, "other.exe"), real, MINE])  # the person started something meanwhile
    assert o.whose(Window(7, "Other", "x", 70, "other.exe")) == ""


@pytest.mark.parametrize("said, yes", [
    ("add this up and close calculator", True), ("Quit Excel", True), ("exit all of them", True), ("add these numbers", False),
    ("don't close anything", False), ("don’t close Excel", False), ("write it down without closing the page", False),
    ("a disclosure form", False)])
def test_did_they_ask_for_it(said, yes):
    assert wants_closing(said) is yes


@pytest.fixture
def ex(monkeypatch):
    ex = Agent(Settings(), lambda *a: None).executor
    ex.asked, ex.closed, ex.how = [], [], "closed"
    ex.approve = lambda why: ex.asked.append(why) or False
    monkeypatch.setattr(executor_module.win32, "describe", lambda h: next(x for x in (MINE, CALC, NOTE) if x.hwnd == h))
    monkeypatch.setattr(executor_module.win32, "responds", lambda h: h != 3)
    monkeypatch.setattr(executor_module.win32, "close", lambda h, check=None: ex.closed.append(h) or ex.how)
    monkeypatch.setattr(executor_module.win32, "list_windows", lambda: [CALC, MINE])
    ex.opened.new_task()
    ex.opened.expect([MINE])
    ex.opened.arrived([CALC, MINE], CALC.hwnd)
    return ex


def look(front=MINE):
    return Observation(front, [MINE, CALC, NOTE], [], (0, 0), (1000, 1000))


def test_ours_closes_without_a_question(ex):
    assert ex._do_close({"window": 2}, look()) == "closed “Calculator”" and ex.closed == [2] and not ex.asked


def test_the_persons_window_needs_a_yes(ex):
    for act in (lambda: ex._do_close({"window": 1}, look()), lambda: ex._do_close({}, look())):
        with pytest.raises(ActionFailed, match="did not allow"):
            act()
    assert not ex.closed and len(ex.asked) == 2
    ex.may_close = True  # they said “close it”
    ex._do_close({"window": 1}, look())
    assert ex.closed == [1] and len(ex.asked) == 2


def test_alt_f4_gets_the_same_care(ex, monkeypatch):
    monkeypatch.setattr(ex, "_front", lambda obs: obs.window)
    with pytest.raises(ActionFailed, match="did not allow"):
        ex._do_key({"keys": "Alt+F4"}, look())
    assert ex._do_key({"keys": "alt+f4"}, look(CALC)) == "closed “Calculator”"


def test_opened_earlier_is_asked_about(ex):
    ex.opened.new_task()  # they may have been working in it since
    with pytest.raises(ActionFailed):
        ex._do_close({"window": 2}, look())


def test_a_question_or_a_frozen_program_is_never_forced(ex):
    ex.how = "asking"
    assert "still open because it is asking" in ex._do_close({"window": 2}, look())
    with pytest.raises(ActionFailed, match="not responding"):
        ex._do_close({"window": 3}, look())
    for bad in (0, 4, "2", True):
        with pytest.raises(ActionFailed):
            ex._do_close({"window": bad}, look())
    assert ex.closed == [2]


def test_close_everything_you_opened(ex):
    assert instant.read("Close everything you opened.", MINE) == {"do": "close", "opened": True}
    assert instant.read("close all the windows", MINE) is None
    ex.opened.new_task()
    assert ex._do_close({"opened": True}, look()) == "closed “Calculator”" and ex.closed == [2] and not ex.asked
    ex.how = "open"
    assert ex._do_close({"opened": True}, look()) == "“Calculator” is still open and may be asking about unsaved work"


def test_the_model_can_say_and_see_it(ex, monkeypatch):
    a = Agent(Settings(), lambda *x: None)
    monkeypatch.setattr(a.executor.opened, "whose", lambda x: NOW if x.hwnd == 2 else "")
    text = str(a.messages(look())[-1]["content"])
    assert "2. Calculator (you opened it for this task)" in text and "1. Budget\\n" in repr(text)
    assert read_short("close 2") == {"do": "close", "window": 2} and "close" in OURS


def test_leaving_in_the_middle_waits_then_lets_go(monkeypatch):
    freed = []
    monkeypatch.setattr(agent_module.win32, "let_go", lambda: freed.append(1))
    a = Agent(Settings(), lambda *x: None)
    a.finish(0.1)
    assert not freed
    a.state = agent_module.WORKING
    a.finish(0.1)
    assert freed and a._stop


ASKS = """import tkinter as t
from tkinter import messagebox as m
w = t.Tk(); w.title("Flugs close check %s"); w.geometry("260x80+40+40")
if %r: w.protocol("WM_DELETE_WINDOW", lambda: m.askyesno("Unsaved", "Save it?"))
w.after(15000, w.quit); w.mainloop()"""


@pytest.mark.parametrize("asks, how", [(False, "closed"), (True, "asking")])
def test_real_windows(asks, how):
    app = subprocess.Popen([sys.executable, "-c", ASKS % (how, asks)])
    try:
        end, hwnd = time.monotonic() + 10, 0
        while not hwnd and time.monotonic() < end:
            hwnd = next((x.hwnd for x in win32.list_windows() if x.title == f"Flugs close check {how}"), 0)
            time.sleep(0.05)
        assert hwnd and win32.close(hwnd) == how
    finally:
        app.kill()
