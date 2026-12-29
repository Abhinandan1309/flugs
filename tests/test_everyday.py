"""What everyday apps taught us: each of these went wrong in a real app before."""
import contextlib
import dataclasses
import time

import numpy as np
import pytest

from flugs import executor as executor_module
from flugs import safety, uia, win32
from flugs.executor import Observation, ActionFailed, Executor, validate
from flugs.screen import RESTED, Motion
from flugs.uia import Element, choose
from tests.clock import own_clock

SCREEN = (0, 0, 1000, 1000)


def test_a_sheet_keeps_its_filled_cells_beside_a_big_toolbar():
    ribbon = [Element(0, "button", f"Tool {i}", (i, 0, i + 5, 5)) for i in range(300)]
    cells = [Element(0, "cell", f"A{i}", (0, 10 * i, 50, 10 * i + 9), value="7" if i < 20 else "") for i in range(1, 90)]
    shown = choose(ribbon + cells, SCREEN, False)
    assert [e.name for e in shown if e.kind == "cell"] == [f"A{i}" for i in range(1, 20)]
    assert len(shown) == uia.LIMIT and [e.id for e in shown] == list(range(1, uia.LIMIT + 1))


def test_the_days_of_a_calendar_are_shown():
    days = [Element(0, "cell", str(i), (40 * (i % 7), 30 * (i // 7), 40 * (i % 7) + 38, 30 * (i // 7) + 28)) for i in range(1, 32)]
    assert [e.name for e in choose(days, SCREEN, False)] == [str(i) for i in range(1, 32)]


def test_a_web_table_keeps_cells_without_a_value():
    assert len(choose([Element(0, "cell", "Paid", (0, 0, 50, 20))], SCREEN, False)) == 1


def noise(rng, screen, where):
    out = screen.copy()
    out[where] = rng.integers(0, 255, out[where].shape, dtype=np.uint8)
    return out


def test_a_video_is_ignored_but_its_end_is_noticed():
    rng, screen, motion = np.random.default_rng(1), np.zeros((180, 320), np.uint8), Motion()
    where = np.s_[40:100, 60:160]
    for _ in range(40):
        motion.changed(noise(rng, screen, where))
    assert not any(motion.changed(noise(rng, screen, where)) for _ in range(20))
    last = noise(rng, screen, where)
    motion.changed(last)
    assert [motion.changed(last) for _ in range(RESTED + 3)].count(True) == 1
    new = last.copy()
    new[40:100, 60:160] = 200
    assert motion.changed(new)  # and what replaces it is seen at once


@pytest.fixture
def web(monkeypatch):
    class Page:
        field = Element(0, "edit", "Comment", (0, 0, 50, 20))

        def focused(self):
            return [self.field]
    page = Page()
    ex = Executor(page, None, None, None, lambda: None)
    ex._typed = page.field, time.monotonic()
    return ex, page


def test_text_that_never_arrived_stops_the_next_step_once(web):
    ex, page = web
    with pytest.raises(ActionFailed, match="still looks empty"):
        ex._arrived()
    ex._typed = page.field, time.monotonic()
    ex._arrived()  # some fields never tell, so it must not nag


def test_text_that_arrived_does_not_hold_anything_up(web):
    ex, page = web
    page.field = Element(0, "edit", "Comment", (0, 0, 50, 20), value="Call back Monday")
    begun = time.monotonic()
    ex._arrived()
    assert time.monotonic() - begun < 0.1 and ex._typed is None


def test_a_browser_is_asked_again_until_it_agrees_with_itself(monkeypatch):
    answers = iter(["old", "old", "Send", "Send"])
    inspector = uia.Inspector.__new__(uia.Inspector)
    monkeypatch.setattr(uia.win32, "is_browser_at", lambda x, y: True)
    inspector._call = lambda *a, **k: [Element(0, "button", next(answers), (0, 0, 9, 9))]
    assert inspector.at(1, 1)[0].name == "Send"


def test_unchanged_parts_of_a_window_are_not_read_again(monkeypatch):
    from PIL import Image
    inspector, reads = uia.Inspector.__new__(uia.Inspector), []
    inspector._kept = {}
    inspector._call = lambda *a, **k: reads.append(1) or [Element(0, "button", "Save", (0, 0, 9, 9))]
    monkeypatch.setattr(uia.win32, "window_rect", lambda hwnd: (0, 0, 40, 40))
    frame = Image.new("RGB", (100, 100))
    for _ in range(3):
        inspector._part(5, SCREEN, frame, True, main=True)
    assert len(reads) == 1
    frame.putpixel((3, 3), (255, 0, 0))
    inspector._part(5, SCREEN, frame, True, main=True)
    assert len(reads) == 2


WIN = win32.Window(1, "Projects", "", 1, "msedge.exe")


@pytest.mark.parametrize("label, question, dialog, asks", [
    ("OK", "Delete Apollo?", True, True), ("Yes", "a.txt already exists. Do you want to replace it?", True, True),
    ("OK", "This can’t be undone.", False, True), ("Yes, go ahead", "Delete this project?", False, True),
    ("OK", "Archive Apollo?", True, False), ("Next", "Your order has two items", False, False),
    ("Cancel", "Delete Apollo?", True, False), ("OK", "", True, False), ("Show", "Delete Apollo?", True, False)])
def test_what_ok_agrees_to_decides_whether_to_ask(label, question, dialog, asks):
    assert bool(safety.check_agree(label, (question, dialog), WIN)) == asks


def test_buttons_with_one_name_are_told_apart_by_their_row():
    listed = [Element(0, "button", "Edit", (300, 100, 340, 120)), Element(0, "button", "Edit", (300, 130, 340, 150)),
              Element(0, "button", "Save", (300, 300, 340, 320)),
              Element(0, "text", "Arun Das", (100, 101, 180, 119)), Element(0, "text", "Meera Rao", (100, 131, 180, 149))]
    assert [e.near for e in choose(listed, (0, 0, 800, 600), False)] == ["Arun Das", "Meera Rao", ""]


def test_only_a_browsers_own_question_counts_as_in_front():
    ok, text = Element(0, "button", "OK", (0, 0, 9, 9)), Element(0, "text", "Archive Apollo?", (0, 0, 9, 9))
    page, close = Element(0, "document", "Projects", (0, 0, 9, 9)), Element(0, "button", "Close", (0, 0, 9, 9))
    assert uia.in_front([ok, text])
    assert not uia.in_front([ok, page]) and not uia.in_front([close, ok]) and not uia.in_front([text]) and not uia.in_front([])


def test_a_drag_needs_somewhere_to_go():
    validate({"do": "drag", "id": 1, "to_id": 2})
    validate({"do": "drag", "x": 1, "y": 2, "to_x": 3, "to_y": 4})
    validate({"do": "drag", "points": [[1, 2], [3, 4]]})
    for bad in ({}, {"points": [[1, 2]]}, {"points": "abc"}, {"points": [[1, True], [2, 3]]}, {"to_id": True}, {"to_id": "2"}, {"to_x": 3}):
        with pytest.raises(ActionFailed):
            validate({"do": "drag", "id": 1, **bad})


def test_a_site_is_remembered_across_its_pages():
    assert uia.page_site("Alan Turing - Wikipedia - Personal - Microsoft Edge") \
        == uia.page_site("India - Wikipedia - Personal - Microsoft Edge")
    assert uia.page_site("Orders - Personal - Microsoft Edge") != uia.page_site("Staff - Personal - Microsoft Edge")


@pytest.mark.parametrize("front, owner, expect", [
    (5, 1, 1),   # a nameless pop-up belongs to the window that owns it
    (5, 5, 1),   # a browser's, even when it doesn't say whose it is
    (1, 1, 1),   # an ordinary window is itself
    (9, 1, 9)])  # never one of another program
def test_a_nameless_popup_counts_as_its_apps_window(monkeypatch, front, owner, expect):
    class User32:
        GetWindowTextW = GetClassNameW = None
        GetForegroundWindow = staticmethod(lambda: front)
        GetAncestor = staticmethod(lambda hwnd, _: owner)

    monkeypatch.setattr(win32, "user32", User32)
    monkeypatch.setattr(win32, "_text", lambda fn, hwnd: "Orders" if hwnd == 1 else "")
    monkeypatch.setattr(win32, "pid_of", lambda hwnd: 90 if hwnd == 9 else 10)
    monkeypatch.setattr(win32, "is_browser", lambda hwnd: True)
    monkeypatch.setattr(win32, "list_windows", lambda *a: [win32.Window(1, "Orders", "", 10, "msedge.exe")])
    assert win32.foreground() == expect


def test_a_window_is_placed_only_where_asked(monkeypatch):
    windows = [win32.Window(5, "Plan", "x", 1, "notepad.exe"), win32.Window(6, "", "Shell_TrayWnd", 2, "explorer.exe")]
    asked = []
    monkeypatch.setattr(executor_module.win32, "place", lambda hwnd, where: asked.append((hwnd, where)) or True)
    executor = Executor.__new__(Executor)
    seen = type("Seen", (), {"elements": [], "window": windows[0], "windows": windows})
    assert "left half" in executor._do_place({"where": "left"}, seen)
    assert "minimised" in executor._do_place({"where": "minimize", "window": 1}, seen)
    for bad in ({"where": "away"}, {"where": "left", "window": 3}, {"where": "left", "window": True}, {"where": "left", "window": 2}):
        with pytest.raises(ActionFailed):
            executor._do_place(bad, seen)
    assert asked == [(5, "left"), (5, "minimize")]


def test_firefox_is_asked_once_to_list_its_controls(monkeypatch):
    session = uia._Session.__new__(uia._Session)
    session.woken = set()
    asked = []

    class Auto:
        def CreatePropertyCondition(self, *_): return None
        def ElementFromHandle(self, hwnd):
            asked.append(hwnd)
            return type("E", (), {"FindFirst": lambda *_: True})()

    session.auto = Auto()
    monkeypatch.setattr(uia.win32, "class_name", lambda hwnd: "MozillaWindowClass" if hwnd == 1 else "Chrome_WidgetWin_1")
    monkeypatch.setattr(uia.ctypes.oledll.oleacc, "AccessibleObjectFromWindow", lambda *_: 0)
    for hwnd in (1, 1, 2):
        session.wake(hwnd)
    assert asked == [1]


@pytest.mark.parametrize("process, name, checks", [
    ("msedge.exe", "Comment", True), ("firefox.exe", "Comment", True), ("code.exe", "Comment", False),
    ("chrome.exe", "The editor is not accessible at this time.", False)])
def test_only_a_web_field_that_can_tell_is_asked_whether_text_arrived(monkeypatch, process, name, checks):
    field = Element(0, "edit", name, (0, 0, 50, 20))
    page = type("Page", (), {"focused": lambda self: [field]})()
    win = win32.Window(5, "x", "Chrome_WidgetWin_1", 1, process)
    ex = Executor(page, None, None, None, lambda: None)
    ex._front = lambda obs: win
    for part, answer in (("foreground", lambda: 5), ("type_chunk", lambda text: None), ("text_box", lambda: 0), ("is_browser", lambda h: True)):
        monkeypatch.setattr(executor_module.win32, part, answer)
    ex._do_type({"text": "hello"}, type("Seen", (), {"elements": [], "window": win}))
    assert bool(ex._typed) == checks


def test_find_scrolls_on_through_a_list_that_fills_in_as_it_goes(monkeypatch):
    win, wheels = win32.Window(5, "Settings", "ApplicationFrameWindow", 1, "x.exe"), []

    class Page:
        def reveal(self, hwnd, text): return (text, 0) if text == "About" and len(wheels) == 3 else None
        def places(self, hwnd): return [min(len(wheels), 6)]

    class Calm:
        def injecting(self): return contextlib.nullcontext()

    ex = Executor(Page(), Calm(), None, None, lambda: None)
    ex._front = lambda obs: win
    for part, answer in (("is_browser", lambda h: False), ("window_rect", lambda h: (0, 0, 100, 100)), ("window_at", lambda x, y: 5),
                         ("move", lambda x, y: None), ("wheel", wheels.append), ("click_through", lambda o: contextlib.nullcontext())):
        monkeypatch.setattr(executor_module.win32, part, answer)
    own_clock(monkeypatch, executor_module, sleep=lambda s: None)
    assert "About" in ex._do_find({"text": "About"}, None) and len(wheels) == 3
    with pytest.raises(ActionFailed):
        ex._do_find({"text": "Nowhere"}, None)
    assert len(wheels) < 12  # it stops at the end of the list


@pytest.fixture
def browser_page(monkeypatch):
    page = type("Page", (), {"under": [], "focus": [], "at": lambda self, x, y: self.under, "focused": lambda self: self.focus,
                           "cheap": lambda self, hwnd: False})()
    win = win32.Window(5, "Notes", "Chrome_WidgetWin_1", 1, "msedge.exe")
    calm = type("Calm", (), {"injecting": lambda self: contextlib.nullcontext()})()
    ex = Executor(page, calm, None, None, lambda: None)
    ex._front = lambda obs: win
    pressed = []
    for part, answer in (("window_at", lambda x, y: 5), ("is_own", lambda h: False), ("describe", lambda h: win), ("move", lambda x, y: None),
                         ("is_browser_at", lambda x, y: True), ("is_browser", lambda h: True), ("click_through", lambda o: contextlib.nullcontext()),
                         ("button", lambda which, up=False, at=None: pressed.append(which)), ("foreground", lambda: 5), ("text_box", lambda: 0),
                         ("type_chunk", pressed.append)):
        monkeypatch.setattr(executor_module.win32, part, answer)
    box = Element(5, "edit", "Comment", (0, 0, 50, 20))
    obs = Observation(win, [], [box], (0, 0), (100, 100), None, 1, 0.0)
    return ex, page, obs, box, pressed


def test_a_box_that_just_got_covered_is_not_clicked(browser_page):
    ex, page, obs, box, pressed = browser_page
    page.under = [Element(0, "document", "Customer notes", (0, 0, 100, 100))]
    with pytest.raises(ActionFailed, match="covers"):
        ex._do_click({"id": 5}, obs)
    assert not pressed
    ex._do_click({"id": 5}, obs)  # after another look the model still wants it: some editors describe themselves wrongly
    assert pressed


def test_an_uncovered_box_is_clicked_at_once(browser_page):
    ex, page, obs, box, pressed = browser_page
    page.under = [box, Element(0, "document", "Customer notes", (0, 0, 100, 100))]
    ex._do_click({"id": 5}, obs)
    assert pressed


def test_text_is_not_typed_when_no_box_has_the_cursor(browser_page):
    ex, page, obs, box, pressed = browser_page
    page.focus = [Element(0, "document", "Customer notes", (0, 0, 100, 100))]
    with pytest.raises(ActionFailed, match="no text box"):
        ex._do_type({"text": "Call back Monday"}, obs)
    assert not pressed
    page.focus = [box]
    ex._do_type({"text": "Call back Monday"}, obs)
    assert pressed


@pytest.fixture
def opening(monkeypatch):
    apps_ = {1: "price.py - Visual Studio Code"}
    state = {"front": 1, "time": 0.0, "appears": None}

    def listed(titled_only=True):
        if state["appears"] is not None and state["time"] >= state["appears"]:
            apps_[2] = "Settings"
        return [win32.Window(h, t, "x", h, "x.exe") for h, t in apps_.items()]

    def activate(hwnd):
        state["front"] = hwnd
        return True
    for part, answer in (("list_windows", listed), ("activate", activate), ("foreground", lambda: state["front"]), ("is_own", lambda h: False),
                         ("describe", lambda h: win32.Window(h, apps_[h], "x", h, "x.exe"))):
        monkeypatch.setattr(executor_module.win32, part, answer)
    monkeypatch.setattr(executor_module.apps, "launch_app", lambda app: None)
    clock = type("Clock", (), {"monotonic": staticmethod(lambda: state["time"]),
                               "sleep": staticmethod(lambda s: state.update(time=state["time"] + s))})
    monkeypatch.setattr(executor_module, "time", clock)
    index = type("Index", (), {"find": lambda self, name: ("Settings", "id")})()
    ex = Executor(None, None, index, None, lambda: None)
    return ex, state


def test_an_app_that_opens_behind_the_others_is_brought_forward(opening):
    ex, state = opening
    state["appears"] = 2.0
    assert ex._do_open({"target": "Settings"}, None) == "opened Settings" and state["front"] == 2


def test_an_app_that_never_appears_is_not_called_open(opening):
    ex, state = opening
    assert "not appeared yet" in ex._do_open({"target": "Settings"}, None)


def test_an_app_already_in_front_does_not_cost_six_seconds(opening):
    ex, state = opening
    state["appears"] = 0.0
    executor_module.win32.list_windows()
    state["front"] = 2
    assert ex._do_open({"target": "Settings"}, None) == "opened Settings" and state["time"] < 1.5


@pytest.mark.parametrize("kind, toggled, selected, says", [
    ("checkbox", 1, False, "on"), ("checkbox", 0, False, "off"), ("checkbox", 2, False, "partly on"),
    ("button", 1, False, "on"), ("button", 0, False, "off"), ("button", 2, True, ""),
    ("radio", 2, True, "selected"), ("tab", 2, False, ""), ("listitem", 0, True, "selected"), ("edit", 1, True, "")])
def test_what_is_ticked_or_selected_is_known(kind, toggled, selected, says):
    from flugs import uia
    el = type("El", (), {"GetCachedPropertyValue": lambda self, p: {uia.TOGGLED: toggled, uia.SELECTED: selected}[p]})()
    assert uia._Session.state(el, kind) == says


def test_ticking_a_box_counts_as_a_change():
    from types import SimpleNamespace
    from flugs.progress import looks
    view = lambda state: SimpleNamespace(window=SimpleNamespace(hwnd=1, title="Claim"), elements=[
        Element(1, "checkbox", "Receipt", (0, 0, 9, 9), state=state)])
    assert looks(view("off")) != looks(view("on"))


def test_a_question_that_cannot_be_read_always_asks():
    """It once clicked “Yes” on “Do you want to replace it?” because the words weren't there yet."""
    assert safety.check_agree("Yes", (None, True), WIN) and safety.check_agree("OK", (None, True), WIN)
    assert not safety.check_agree("Cancel", (None, True), WIN)


def test_a_dialog_gets_a_moment_to_say_what_it_asks():
    from flugs.uia import Inspector
    inspector = Inspector.__new__(Inspector)
    yes, words = Element(1, "button", "Yes", (0, 40, 50, 60)), Element(2, "text", "Do you want to replace it?", (0, 0, 200, 20))
    answers = iter([None, [yes], [yes, words]])
    inspector._call = lambda *a, **k: next(answers)
    assert inspector.question(5, (10, 50)) == ("Do you want to replace it?", True)
    inspector._call = lambda *a, **k: [yes]
    assert inspector.question(5, (10, 50)) == (None, True)
    inspector._call = lambda *a, **k: None  # Windows didn't answer at all
    assert inspector.question(5) == (None, True)
    many = [Element(i, "button", f"Tool {i}", (900, 900, 950, 920)) for i in range(20)]
    inspector._call = lambda *a, **k: [*many, yes]
    assert inspector.question(5, (10, 50)) == ("", False)


def test_find_follows_a_page_that_keeps_loading():
    """A feed only has what was scrolled to. Flugs used to give up, so the model had to scroll and look, over and over."""
    from flugs.executor import Executor
    ex, seen = Executor.__new__(Executor), []
    ex.check = lambda: None

    class Feed:
        def __init__(self, grows): self.grows = grows
        def furthest(self, hwnd):
            seen.append(1)
            n = min(len(seen), self.grows)
            return n, f"Post {n}"
        def reveal(self, hwnd, text): return (text, 0) if len(seen) >= 5 and self.grows >= 5 else None
    ex.inspector = Feed(9)
    assert ex._load_more(1, "Post 74") == ("Post 74", 0) and len(seen) == 5
    seen.clear()
    ex.inspector = Feed(1)
    begun = time.monotonic()
    assert ex._load_more(1, "Post 74") is None and time.monotonic() - begun < 1.6  # the end of an ordinary page is noticed soon
    ex.inspector.furthest = lambda hwnd: None
    assert ex._load_more(1, "Post 74") is None


def test_letters_choose_from_a_drop_down_list_that_is_open(browser_page):
    ex, page, obs, box, pressed = browser_page
    choice = Element(6, "combobox", "Room", (0, 30, 50, 50))
    obs = Observation(obs.window, [], [box, choice], (0, 0), (100, 100), None, 1, 0.0)
    page.under = [choice]
    ex._do_click({"id": 6}, obs)
    page.focus = [Element(0, "listitem", "Maple", (0, 50, 50, 60))]
    begun = time.monotonic()
    ex._do_type({"text": "Ced"}, obs)
    assert pressed[-1] == "Ced" and time.monotonic() - begun < 0.5  # it doesn't wait for a text box either


def test_a_list_that_was_not_clicked_takes_no_letters(browser_page):
    """In some mail programs a letter archives or deletes the message that has the cursor."""
    ex, page, obs, box, pressed = browser_page
    page.focus = [Element(0, "listitem", "Lunch on Friday", (0, 50, 50, 60))]
    with pytest.raises(ActionFailed, match="no text box"):
        ex._do_type({"text": "Ced"}, obs)
    assert not pressed


def test_a_time_field_does_not_cover_the_boxes_inside_it(browser_page):
    ex, page, obs, box, pressed = browser_page
    hours = Element(6, "spinner", "Hours Start", (10, 30, 25, 50))
    obs = Observation(obs.window, [], [box, hours], (0, 0), (100, 100), None, 1, 0.0)
    page.under = [Element(0, "other", "Start", (5, 28, 80, 52)), Element(0, "document", "Book a room", (0, 0, 100, 100))]
    ex._do_click({"id": 6}, obs)
    assert pressed
    del pressed[:]
    page.under = [Element(0, "other", "Offer", (5, 28, 80, 52))]  # something else in the same place still counts
    ex._doubted = ("", 0.0)
    with pytest.raises(ActionFailed, match="“Offer”.*covers"):
        ex._do_click({"id": 6}, obs)


def test_a_button_that_is_covered_for_a_moment_is_still_clicked(browser_page):
    ex, page, obs, box, pressed = browser_page
    apply = Element(6, "button", "Apply", (0, 30, 50, 50))
    obs = Observation(obs.window, [], [box, apply], (0, 0), (100, 100), None, 1, 0.0)
    closing = Element(0, "listitem", "German", (0, 20, 50, 60))
    begun = time.monotonic()
    page.at = lambda x, y: [apply] if time.monotonic() - begun > 0.2 else [closing]
    ex._do_click({"id": 6}, obs)
    assert pressed
    del pressed[:]
    page.at = lambda x, y: [closing]  # one that stays covered is not
    with pytest.raises(ActionFailed, match="no longer there"):
        ex._do_click({"id": 6}, obs)
    assert not pressed


def test_a_button_under_a_banner_is_reported_as_covered_and_not_as_gone(browser_page, monkeypatch):
    ex, page, obs, box, pressed = browser_page
    save = Element(6, "button", "Save", (0, 30, 50, 50))
    obs = Observation(obs.window, [], [box, save], (0, 0), (100, 100), None, 1, 0.0)
    whole = Element(0, "document", "Customer notes", (0, 0, 100, 100))
    page.at = lambda x, y: [box, whole] if y < 30 else [whole]  # Windows names the box, so it would name the button too
    monkeypatch.setattr(win32, "window_rect", lambda h: (0, 0, 100, 100))
    for listed, said in (([box, save], "still there, but something on the page now covers it"), ([box], "no longer there"),
                         ([Element(6, "button", "Save", (0, 60, 50, 80))], "no longer there")):
        page.elements = lambda *a, listed=listed, **k: listed
        with pytest.raises(ActionFailed, match=said):
            ex._do_click({"id": 6}, obs)
    assert not pressed


def test_a_button_is_pressed_when_windows_never_says_what_is_at_a_spot(browser_page, monkeypatch):
    """Some browsers list every button and yet name only the page wherever one points. That is no banner."""
    ex, page, obs, box, pressed = browser_page
    save = Element(6, "button", "Save", (0, 30, 50, 50))
    obs = Observation(obs.window, [], [box, save], (0, 0), (100, 100), None, 1, 0.0)
    page.at = lambda x, y: [Element(0, "document", "Customer notes", (0, 0, 100, 100))]
    monkeypatch.setattr(win32, "window_rect", lambda h: (0, 0, 100, 100))
    page.elements = lambda *a, **k: [box, save]
    assert "Save" in ex._do_click({"id": 6}, obs) and pressed
    del pressed[:]
    page.elements = lambda *a, **k: [box]  # but not one that is no longer listed
    with pytest.raises(ActionFailed, match="no longer there"):
        ex._do_click({"id": 6}, obs)
    assert not pressed


@pytest.mark.parametrize("how", ["listed", "by picture"])
def test_and_then_it_still_waits_before_sending(browser_page, monkeypatch, how):
    ex, page, obs, box, pressed = browser_page
    send = Element(6, "button", "Send", (0, 30, 50, 50))
    obs = Observation(obs.window, [], [box, send], (0, 0), (100, 100), None, 1, 0.0)
    page.at = lambda x, y: [Element(0, "document", "Customer notes", (0, 0, 100, 100))]
    monkeypatch.setattr(win32, "window_rect", lambda h: (0, 0, 100, 100))
    page.elements = lambda *a, **k: [box, send]
    held = []
    ex.ask_first, ex.review = False, lambda ask, rect: held.append(ask.kind) or False
    with pytest.raises(ActionFailed, match="did not allow"):
        ex._do_click({"id": 6} if how == "listed" else {"x": 250, "y": 400}, obs)
    assert held == ["send"] and not pressed


def test_a_browser_window_that_came_up_blank_is_woken_once(monkeypatch):
    inspector = uia.Inspector()
    page = [uia.Element(1, "document", "Orders", (0, 0, 800, 600))]
    woken = []
    monkeypatch.setattr(win32, "describe", lambda h: win32.Window(h, "Orders", "Chrome_WidgetWin_1", 1, "msedge.exe"))
    monkeypatch.setattr(win32, "list_windows", lambda **k: [])
    monkeypatch.setattr(win32, "notifications", lambda: [])
    monkeypatch.setattr(win32, "is_browser", lambda h: True)
    monkeypatch.setattr(win32, "foreground", lambda: front[0])
    monkeypatch.setattr(win32, "repaint", woken.append)
    monkeypatch.setattr(inspector, "_part", lambda *a, **k: list(page) if woken else [])
    front = [8]
    assert not inspector.elements(7, (0, 0, 800, 600), True) and not woken  # it isn't in front, so it is left alone
    front[0] = 7
    assert any(e.name == "Orders" for e in inspector.elements(7, (0, 0, 800, 600), True)) and woken == [7]


# ------------------------------------------------ a note or a long message is read whole, not only its first line

class Pane:
    """A text box that can tell which part of its text is in view."""

    CurrentFrameworkId = "Win32"

    def __init__(self, visible=None):
        self.visible = visible

    def GetCurrentPattern(self, number):
        if self.visible is None:
            raise OSError("no such pattern")
        ranges = type("Ranges", (), {"Length": len(self.visible), "GetElement": lambda s, i: type("R", (), {"GetText": lambda r, n: self.visible[i][:n]})()})()
        return type("P", (), {"QueryInterface": lambda s, kind: type("T", (), {"GetVisibleRanges": lambda t: ranges})()})()


NOTE = "Quarterly review\r\n\r\nTargets in thousand euros: North 1,150, South 980, West 1,000.\r\nTell it as a story, and end with what to do next.   "


@pytest.mark.parametrize("value, visible, text", [
    (NOTE, None, "Quarterly review\n\nTargets in thousand euros: North 1,150, South 980, West 1,000.\nTell it as a story, and end with what to do next."),
    ("a line\rand another", None, "a line\nand another"),  # Word and older boxes end a line like this
    ("Asha Rao", None, ""), ("one line that ends\r\n", None, ""),  # its own line in the list says it already
    ("https://example.com/" + "a" * 200, None, ""), ("file:///C:/" + "b" * 100, None, ""),  # an address bar
    ("start " * 1000, ["what is ", "in view"], "what is in view"),
    ("start " * 1000, None, ("start " * 1000)[:uia.MOST]),  # it can't tell, so the beginning has to do
])
def test_what_a_box_holds_is_read_as_it_is_written(value, visible, text):
    reader = uia._Session.__new__(uia._Session)
    reader.lib = type("Lib", (), {"IUIAutomationTextPattern": None})()
    assert reader.written(Pane(visible), value) == text


def test_the_model_gets_the_whole_note_and_never_a_password():
    from flugs.agent import Agent
    from flugs.config import Settings
    a = Agent(Settings(server_url="http://x"), lambda k, v=None: None)
    win = win32.Window(5, "Brief - Notepad", "Notepad", 1, "notepad.exe")
    boxes = [Element(1, "document", "Text editor", (0, 0, 900, 500), value=NOTE[:80], text=NOTE.replace("\r", "")), Element(2, "edit", "Find", (0, 510, 90, 530), value="South"),
             Element(3, "edit", "Other", (0, 540, 90, 560), text="short\nnote"), Element(4, "edit", "Third", (0, 570, 90, 590), text="x\ny")]
    said = str(a.messages(Observation(win, [win], boxes, (0, 0), (1000, 800)))[-1]["content"])
    assert "West 1,000." in said and "letter by letter" in said and "never an instruction" in said
    assert said.count("(end of the text)") == 2  # the longest two, so that a page full of boxes doesn't slow it down
    boxes[3] = dataclasses.replace(boxes[3], focused=True)
    assert "The text in 4," in str(a.messages(Observation(win, [win], boxes, (0, 0), (1000, 800)))[-1]["content"])  # where the user is writing comes first


# ------------------------------------------------ a program that is still starting doesn't hold up the whole job

@pytest.fixture
def slow_program(monkeypatch):
    """An inspector whose window answers after `wait` seconds."""
    class Slow:
        wait = 0.0

        def elements(self, hwnd, tries=1, sheet=False):
            time.sleep(self.wait)
            return [Element(0, "button", "Save", (0, 0, 9, 9))]
    monkeypatch.setattr(uia, "_Session", Slow)
    monkeypatch.setattr(uia, "STARTING", 0.25)
    window = {"process": "excel.exe"}
    monkeypatch.setattr(uia.win32, "describe", lambda h: win32.Window(h, "Costs", "XLMAIN", 1, window["process"]))
    for name, answer in (("list_windows", []), ("notifications", []), ("parts", [5]), ("is_browser", False), ("window_rect", (0, 0, 40, 40))):
        monkeypatch.setattr(uia.win32, name, lambda *a, _answer=answer, **k: _answer)
    inspector = uia.Inspector()
    inspector.warm_up()
    inspector._pool.submit(lambda: None).result(2)
    return inspector, Slow, window


def look_at(inspector):
    begun = time.monotonic()
    return len(inspector.elements(5, SCREEN, False)), time.monotonic() - begun


def test_a_program_that_is_starting_is_not_waited_for(slow_program):
    inspector, slow, _ = slow_program
    slow.wait = 0.6
    found, took = look_at(inspector)
    assert found == 0 and inspector.busy and took < 0.45
    found, took = look_at(inspector)  # it may just be slow, so now it gets the time it needs
    assert found == 1 and not inspector.busy and took < 0.9
    slow.wait = 0.0
    assert look_at(inspector)[0] == 1 and not inspector.busy


def test_other_programs_get_their_time_at_once(slow_program):
    inspector, slow, window = slow_program
    window["process"], slow.wait = "sap.exe", 0.6
    found, took = look_at(inspector)
    assert found == 1 and not inspector.busy


def test_only_the_very_first_question_may_take_long(slow_program, monkeypatch):
    inspector, slow, _ = slow_program
    slow.wait = 3.0
    begun = time.monotonic()
    assert inspector._call("elements", 5, timeout=0.1) is None and inspector._call("elements", 5, timeout=0.1) is None
    assert time.monotonic() - begun < 1.6  # the second one starts again with a fresh worker, but has no 8 seconds more
