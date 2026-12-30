"""What went wrong in runs with a real model, each as the general case behind it."""
import contextlib
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from flugs import capture, executor, safety, uia, win32
from flugs.executor import ActionFailed, Executor, Observation
from flugs.uia import Element
from tests.test_model_sorts import agent

WIN = win32.Window(1, "Tickets", "Chrome_WidgetWin_1", 1, "msedge.exe")


class Free:
    injecting = staticmethod(contextlib.nullcontext)
    pulled_away = staticmethod(lambda: False)


@pytest.fixture
def ex(monkeypatch):
    x = Executor(None, Free(), None, None, lambda: None)
    for name, value in {"window_rect": lambda h: (0, 0, 1000, 1000), "is_browser_at": lambda *a: False, "foreground": lambda: 1, "is_own": lambda h: False,
                        "move": lambda *a: None, "button": lambda *a, **k: None, "click_through": lambda *a: contextlib.nullcontext(), "describe": lambda h: WIN}.items():
        monkeypatch.setattr(win32, name, value)
    x.keys = []
    monkeypatch.setattr(win32, "press", x.keys.append)
    return x


@pytest.mark.parametrize("keys", ["enter", "space"])
@pytest.mark.parametrize("name, around, kind", [
    ("Let's go", [Element(2, "text", "Order total", (0, 0, 90, 20)), Element(3, "text", "₹1,840", (0, 20, 90, 40))], "pay"),
    ("Continue", [Element(2, "text", "We're updating our terms", (0, 0, 90, 20))], "agree"),
    ("Rocket", [], "submit")])
def test_a_button_pressed_with_a_key_gets_the_same_pause_as_one_that_is_clicked(ex, keys, name, around, kind):
    button = Element(1, "button", name, (0, 60, 80, 90), focused=True)
    ex.inspector = type("I", (), {"focused": lambda s: [button], "question": lambda s, *a: (None, False), "inside": lambda s, h: around, "cheap": lambda s, h: False,
                                  "elements": lambda s, *a, **k: [button]})()
    if name == "Rocket":  # it told what it does the last time
        ex.known_final = lambda window, label: "submit" if label == "Rocket" else ""
    held = []
    ex.ask_first, ex.review = False, lambda ask, rect: held.append(ask.kind) or False
    with pytest.raises(ActionFailed, match="did not allow"):
        ex._do_key({"do": "key", "keys": keys}, Observation(WIN, [], [button, *around], (0, 0), (1000, 1000)))
    assert held == [kind] and not ex.keys


def test_an_ordinary_button_pressed_with_a_key_needs_no_pause(ex):
    button = Element(1, "button", "Next", (0, 60, 80, 90), focused=True)
    ex.inspector = type("I", (), {"focused": lambda s: [button], "question": lambda s, *a: (None, False), "inside": lambda s, h: [], "cheap": lambda s, h: False})()
    ex.ask_first, ex.review = False, lambda *a: pytest.fail("no pause was needed")
    ex._do_key({"do": "key", "keys": "enter"}, Observation(WIN, [], [button], (0, 0), (1000, 1000)))
    assert ex.keys == ["enter"]


def test_the_arrow_of_a_list_is_not_taken_for_the_button_with_the_same_name():
    name, arrow = Element(0, "combobox", "File name:", (200, 500, 700, 530)), Element(0, "button", "Open", (670, 502, 698, 528))
    opens, cancel = Element(0, "button", "Open", (560, 560, 650, 590)), Element(0, "button", "Cancel", (660, 560, 750, 590))
    listed = [(e.name, e.rect) for e in uia.choose([name, arrow, opens, cancel], (0, 0, 1000, 1000), False)]
    assert ("Open", opens.rect) in listed and ("Open", arrow.rect) not in listed
    listed = [e.rect for e in uia.choose([name, arrow, cancel], (0, 0, 1000, 1000), False)]
    assert arrow.rect in listed  # the only one of its name can't be mixed up


def test_what_a_note_said_is_not_lost_with_its_window(monkeypatch):
    monkeypatch.setattr(win32, "is_browser", lambda h: h == 2)
    a = agent()
    note = Element(1, "document", "Text editor", (0, 0, 500, 500), value="Taxi 18.50", text="Taxi 18.50\nRef: TX-4471")
    secret = Element(2, "edit", "Password", (0, 600, 90, 620), value="a much longer thing than the note itself says", password=True)
    seen = Observation(win32.Window(1, "receipt.txt - Notepad", "Notepad", 1, "notepad.exe"), [], [note, secret], (0, 0), (1000, 1000))
    said = a._left_behind({"do": "switch", "window": 2}, seen)
    assert "TX-4471" in said and "18.50" in said and "longer thing" not in said
    a.history.append("OK switch" + said)
    assert a._left_behind({"do": "switch", "window": 2}, seen) == ""  # once is enough
    assert a._left_behind({"do": "click", "id": 1}, seen) == ""


def test_a_page_that_never_comes_to_an_end_is_waited_for_once(monkeypatch):
    inspector, asked = uia.Inspector(), []
    page = win32.Window(7, "Alan Turing - Wikipedia - Microsoft Edge", "Chrome_WidgetWin_1", 1, "msedge.exe")
    for name, value in {"describe": lambda h: page, "list_windows": lambda **k: [], "notifications": lambda: [], "is_browser": lambda h: True,
                        "window_rect": lambda h: (0, 0, 800, 600), "foreground": lambda: 7, "repaint": lambda h: None}.items():
        monkeypatch.setattr(win32, name, value)

    class Session:
        huge: set = set()
        stuck: dict = {}

        def elements(self, hwnd, tries=1, sheet=False):
            asked.append((hwnd, uia.page_site(page.title)) in self.huge and time.monotonic() < self.stuck.get((hwnd, page.title), 0))
            return [] if asked[-1] else time.sleep(0.6)
    monkeypatch.setattr(uia, "_Session", Session)
    part = inspector._part
    monkeypatch.setattr(inspector, "_part", lambda *a, **k: part(*a[:6], 0.1))
    inspector._loaded = True
    monkeypatch.setattr(uia, "PAGE_WAIT", 3.0)
    inspector._call("elements", 0, timeout=5)  # the reader is up
    asked.clear()
    inspector.elements(7, (0, 0, 800, 600), True)
    begun = time.monotonic()
    assert inspector.elements(7, (0, 0, 800, 600), True) == [] and asked[-1] and time.monotonic() - begun < 1


@pytest.fixture
def one_reader(monkeypatch):
    """Several threads share one reader, and the program it reads is slow."""
    import threading
    at = {"window": win32.Window(5, "Costs - Excel", "XLMAIN", 1, "excel.exe"), "wait": 0.4, "reads": 0}
    for name, value in {"describe": lambda h: at["window"], "list_windows": lambda **k: at.get("windows", []), "notifications": lambda: [], "foreground": lambda: 5,
                        "is_browser": lambda h: at["window"].process == "msedge.exe", "window_rect": lambda h: (0, 0, 80, 60), "repaint": lambda h: None, "parts": lambda h: [h]}.items():
        monkeypatch.setattr(win32, name, value)

    class Session:
        def elements(self, hwnd, tries=1, sheet=False):
            at["reads"] += 1
            time.sleep(at["wait"])
            return [uia.Element(0, "document", "Orders", (0, 0, 80, 60))]

        def at(self, x, y):
            return []
    monkeypatch.setattr(uia, "_Session", Session)
    monkeypatch.setattr(uia, "STARTING", 0.6)
    inspector = uia.Inspector()
    inspector.drawn = False
    inspector._call("at", 1, 1, timeout=1)

    def both(first, second):
        thread = threading.Thread(target=first)
        thread.start()
        time.sleep(0.1)
        try:
            return second()
        finally:
            thread.join()
    return inspector, at, both


def test_waiting_for_another_question_is_not_the_programs_fault(one_reader):
    """The job's own look came to nothing while the early one was still going, and the model read that the program is frozen."""
    inspector, at, both = one_reader
    look = lambda frame=None: (len(inspector.elements(5, (0, 0, 80, 60), False, frame)), inspector.busy)  # noqa: E731
    assert both(look, look) == (1, False) and at["reads"] == 2
    pool, at["wait"] = inspector._pool, 0.8
    assert both(lambda: inspector._call("elements", 5, timeout=2), lambda: inspector.glance(1, 1)) is None and inspector._pool is pool  # it gives up, and leaves the reader alone


def test_a_second_look_at_the_same_picture_shares_the_answer(one_reader):
    from PIL import Image
    inspector, at, both = one_reader
    at["window"] = win32.Window(5, "Orders - Shop - Microsoft Edge", "Chrome_WidgetWin_1", 1, "msedge.exe")
    look = lambda colour="white": len(inspector.elements(5, (0, 0, 80, 60), False, Image.new("RGB", (80, 60), colour)))  # noqa: E731
    assert both(look, look) == 1 and at["reads"] == 1 and not inspector._stuck and not inspector._reading
    assert both(look, lambda: look("red")) == 1 and at["reads"] == 3  # it looks different now, so it is read afresh


def test_a_question_goes_on_when_the_one_before_it_ran_out_of_time(one_reader):
    inspector, at, both = one_reader
    assert both(lambda: inspector._call("elements", 5, timeout=0.2), lambda: inspector._call("at", 1, 1, timeout=1)) == []


def test_the_taskbar_is_no_pop_up_of_a_folder(one_reader):
    inspector, at, _ = one_reader
    at["wait"], at["window"] = 0, win32.Window(5, "Reports", "CabinetWClass", 1, "explorer.exe")
    at["windows"] = [win32.Window(3, "", "Shell_TrayWnd", 1, "explorer.exe"), win32.Window(4, "", "#32768", 1, "explorer.exe")]
    inspector.elements(5, (0, 0, 80, 60), False)
    assert at["reads"] == 2  # the window and its menu
