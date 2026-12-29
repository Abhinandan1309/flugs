"""What a review of the whole code found on 26 December 2026. Each of these failed in the version before it."""
import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from flugs import fits, forgive, safety, unfinished, win32
from flugs.config import Settings
from flugs.uia import Element
from flugs.win32 import Window
from tests.whole_app import App, Pc, Session, Thing, act, running


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def one(kind, name, process="orders.exe", title="Orders", **k):
    return Pc(App(0x7F000001, title, process, [Thing(kind, name, (300, 300, 460, 340), **k)]))


def kinds(desk):
    return [r["kind"] for r in desk.reviews()]


# ---------------------------------------------------------------- the pause before something final

@pytest.mark.parametrize("name, kind", [("Delete", "delete"), ("Pay now", "pay"), ("Glorp", None)])
def test_the_pause_comes_even_when_windows_is_slow_to_say_what_is_there(start, monkeypatch, name, kind):
    monkeypatch.setattr(Session, "at", lambda self, x, y: time.sleep(1.4) or [])
    desk = start(one("button", name), [act({"do": "click", "id": 1}, {"do": "look"})])
    desk.ask("tidy up the orders, delete the old ones and pay the rest")
    assert kinds(desk) == ([kind] if kind else [])


def test_shutting_down_pauses_also_when_it_was_typed(start, stays_on):
    desk = start(one("button", "Open"))
    desk.ask("shut down my pc")
    assert kinds(desk) == ["power"] and stays_on


@pytest.mark.parametrize("keys", ["\n", "\r", "\r\n", "enter", "return"])
def test_enter_is_enter_however_it_is_written(keys):
    chat = Window(1, "Priya | Microsoft Teams", "x", 1, "ms-teams.exe")
    box = [Element(1, "edit", "Type a message", (0, 0, 90, 30))]
    assert safety.normalise(keys) == "enter" and win32.parse_combo(keys) == [0x0D]
    assert safety.check_key(keys, chat, box).kind == "send"


def test_a_line_break_of_another_kind_sends_too():
    assert safety.check_type("hello\r", Window(1, "Priya | Microsoft Teams", "x", 1, "ms-teams.exe"), None).kind == "send"


def test_a_character_that_needs_shift_gets_it():
    three = win32.parse_combo("3")
    for sign in "#?*:":
        codes = win32.parse_combo(sign)
        assert codes != three and (len(codes) > 1 or codes[0] > 0x5A or codes[0] in range(0x60, 0x70)), sign
    assert win32.parse_combo("ctrl+c") == [0x11, 0x43] and win32.parse_combo("a") == [0x41]


@pytest.mark.parametrize("process, title, box, harsh", [
    ("code.exe", "app.py - Visual Studio Code", "Terminal 1, bash", True), ("putty.exe", "root@srv - PuTTY", "", True),
    ("mobaxterm.exe", "srv", "", True), ("wezterm-gui.exe", "x", "", True), ("windowsterminal.exe", "x", "", True),
    ("code.exe", "clean.sh - Visual Studio Code", "Editor content", False), ("notepad.exe", "notes - Notepad", "Text editor", False),
    ("winword.exe", "How-to - Word", "", False), ("chrome.exe", "Search", "Search", False)])
def test_a_command_that_loses_something_pauses_wherever_it_runs(process, title, box, harsh):
    ask = safety.check_key("enter", Window(1, title, "x", 1, process), [Element(1, "edit", box, (0, 0, 90, 30))], "rm -rf /data")
    assert bool(ask and ask.kind == "run") is harsh
    plain = safety.check_key("enter", Window(1, title, "x", 1, process), [Element(1, "edit", box, (0, 0, 90, 30))], "ls -la")
    assert not (plain and plain.kind == "run")


@pytest.mark.parametrize("words", ["Plant shutdown report", "Del Monte receipt 24/25", "Format C: see the annex", "Restart meeting - Monday", "rm for the Pune library"])
def test_an_ordinary_sentence_isn_t_taken_for_a_command(words):
    for process, title in (("orders.exe", "Orders"), ("mstsc.exe", "server4 - Remote Desktop Connection"), ("quillportal.exe", "Knack")):
        ask = safety.check_key("enter", Window(1, title, "x", 1, process), [Element(1, "edit", "Subject", (0, 0, 90, 30))], words)
        assert not (ask and ask.kind == "run"), (process, words)


def test_a_command_in_a_remote_window_still_pauses():
    for command in ("rm -rf /data", "del C:\\data", "shutdown /s /t 0", "sudo rm x", "reboot"):
        ask = safety.check_key("enter", Window(1, "server4 - Remote Desktop Connection", "x", 1, "mstsc.exe"), None, command)
        assert ask and ask.kind == "run", command


def test_the_model_s_own_word_that_a_drag_is_final_counts(start):
    pc = Pc(App(0x7F000001, "Pay", "pay.exe", [Thing("canvas", "Swipe", (300, 200, 460, 240)), Thing("button", "End", (600, 200, 660, 240))]))
    desk = start(pc, [act({"do": "drag", "id": 1, "to_id": 2, "final": "pay"}, {"do": "look"})])
    desk.ask("pay the bill")
    assert kinds(desk) == ["pay"]


def form(*things, title="Claim form - Edge"):
    return Pc(App(0x7F000001, title, "msedge.exe", list(things), cls="Chrome_WidgetWin_1"))


@pytest.mark.parametrize("box, button, asked, pressed, pauses", [
    ("Amount", "Submit claim", "", True, True),
    ("Amount", "Submit claim", " and submit the claim", True, True),
    ("Search orders", "Submit claim", "", True, False), ("Amount", "Next", "", True, False), ("Amount", "Show details", "", True, False)])
def test_enter_in_a_web_form_counts_as_its_button(start, box, button, asked, pressed, pauses):
    desk = start(form(Thing("edit", box, (300, 200, 460, 240)), Thing("button", button, (300, 300, 460, 340))),
                 [act({"do": "type", "id": 1, "text": "500"}, {"do": "key", "keys": "enter"}, {"do": "look"})])
    desk.ask("fill in 500 as the amount" + asked)
    assert (bool(desk.pc.did("key")), bool(kinds(desk))) == (pressed, pauses)


# ---------------------------------------------------------------- half a character

def test_half_an_emoji_in_a_title_stops_nothing(start):
    pc = Pc(App(0x7F000001, "Chat \ud83d", "chat.exe", [Thing("button", "Party \ud83d", (300, 300, 460, 340)), Thing("button", "Open", (300, 400, 460, 440))]))
    desk = start(pc, [act({"do": "click", "id": 2}, {"do": "look"})])
    desk.ask("open it")
    assert desk.pc.did("click") and not desk.told("error") and desk.server.asked


# ---------------------------------------------------------------- what the user ruled out

@pytest.mark.parametrize("said, kind, one_thing", [
    ("Approve all leave requests but don't approve Ben's", "submit", True), ("Send the report to Priya. Don't send the draft.", "send", True),
    ("Buy two notebooks, don't buy the red ones", "pay", True), ("Delete the temp files but don't remove the old logs", "delete", True),
    ("Write an email to Priya but don't send it", "send", False), ("Draft a mail to Priya, don't send the mail", "send", False),
    ("Write a draft to Priya and don't send the draft yet", "send", False), ("Compare laptops but don't buy the red one", "pay", False),
    ("Fill in the form, do not submit anything", "submit", False), ("Fill in the leave form but don't submit", "submit", False)])
def test_a_ban_on_one_thing_isn_t_a_ban_on_all(said, kind, one_thing):
    f = fits.Fit()
    f.heard(said)
    assert f.ruled_out(kind) and bool(f.excepted(kind)) is one_thing


def leave(said, start):
    pc = Pc(App(0x7F000001, "Leave", "leave.exe", [Thing("button", "Approve", (300, 300, 460, 340)), Thing("text", "Priya, 3 days", (10, 300, 200, 340))]))
    n = []

    def model(m):
        n.append(1)
        return act({"do": "click", "id": 1}, {"do": "look"}) if len(n) < 3 else act({"do": "done", "text": "Finished."})
    desk = start(pc, model)
    desk.ask(said)
    return desk


def test_everything_but_one_can_be_approved_after_a_second_look(start):
    desk = leave("Approve all leave requests but don't approve Ben's", start)
    assert len(desk.pc.did("click")) == 1  # the first time it only had to look again
    assert "don't approve Ben" in desk.reviews()[-1]["warning"]


def test_but_don_t_approve_it_stays_final(start):
    desk = leave("Open the leave request, but don't approve it", start)
    assert not desk.pc.did("click") and not desk.reviews()


def test_words_to_be_written_are_no_rule_when_the_model_says_so(start):
    replies = [act({"do": "sort", "as": "once"}, {"do": "done", "text": "Written."})]
    desk = start(one("edit", "Note"), replies)
    desk.ask("Write a letter to the suppliers saying that from now on all receipts go to accounts@x.in")
    assert not desk.agent.rules and "holds for later requests" in "\n".join(desk.agent.history)


def test_the_model_can_make_a_rule_of_other_words(start):
    desk = start(one("edit", "Note"), [act({"do": "sort", "as": "rule"}, {"do": "done", "text": "Will do."})])
    desk.ask("always answer in one short sentence")
    assert desk.agent.rules == ["always answer in one short sentence"]


# ---------------------------------------------------------------- odd replies

@pytest.mark.parametrize("step", [{"do": "sort"}, {"do": "guide"}, {"do": "type"}, {"do": "type", "id": 1, "text": {"a": 1}}, {"do": "note"}, {"do": "open", "target": 5}], ids=str)
def test_a_step_with_something_missing_doesn_t_end_the_job(start, step):
    desk = start(one("edit", "Year"), [act(step)] * 3 + [act({"do": "type", "id": 1, "text": "2027"}, {"do": "look"})])  # three such in a row used to end it
    desk.ask("enter the year 2027")
    assert not desk.told("error") and desk.pc.did("type")


def test_a_number_is_typed_and_null_means_not_given(start):
    desk = start(one("edit", "Year"), [act({"do": "type", "id": 1, "text": 2027}, {"do": "key", "keys": "tab", "repeat": None}, {"do": "look"})])
    desk.ask("enter the year 2027")
    assert not desk.told("error") and desk.pc.did("type") and desk.pc.did("key")


def test_an_answer_that_is_a_number_is_said(start):
    desk = start(one("edit", "Total", value="42"), [act({"do": "done", "text": 42})])
    desk.ask("what is the total")
    assert "42" in str(desk.told("done"))
    assert forgive.action({"do": "done", "text": True})["text"] == ""


def test_a_damaged_line_from_the_server_is_like_a_lost_connection(start):
    from flugs import brain
    n, real = [], brain.Brain._once

    def model(m):
        n.append(1)
        return act({"do": "type", "id": 1, "text": f"row {len(n)}"}, {"do": "look"}) if len(n) < 6 else act({"do": "done", "text": "Finished."})
    desk = start(one("edit", "Order"), model)

    def once(self, body):
        for piece in real(self, body):
            yield piece
            if len(n) == 4 and body.get("stream"):
                json.loads('{"choices": [{"del')
    brain.Brain._once = once
    try:
        desk.ask("enter the orders")
    finally:
        brain.Brain._once = real
    assert not desk.told("error") and len(n) > 4


# ---------------------------------------------------------------- wrong place, wrong file

def test_a_place_isn_t_clicked_when_another_program_has_come_up_over_it(start):
    a = App(0x7F000001, "Orders", "orders.exe", [Thing("button", "Open", (300, 400, 460, 440)), Thing("canvas", "", (300, 200, 460, 240))])
    b = App(0x7F000002, "Reminder", "outlook.exe", [Thing("button", "Dismiss All", (280, 180, 480, 260))], rect=(200, 100, 700, 300))
    pc = Pc(a)
    a.things[0].does = lambda: pc.windows.insert(0, b)
    desk = start(pc, [act({"do": "click", "id": 1}, {"do": "click", "x": 380, "y": 275}, {"do": "look"})])
    desk.ask("open the order")
    assert len(pc.did("click")) == 1


# ---------------------------------------------------------------- settings, updates, closing

def test_settings_that_couldn_t_be_read_aren_t_lost(monkeypatch, tmp_path):
    f = tmp_path / "s.json"
    Settings(server_url="http://x/v1", memory=["the printer is on floor 2"]).save(f)
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError()) if self == f else real(self, *a, **k))
    s = Settings.load(f)
    monkeypatch.setattr(Path, "read_text", real)
    s.review_seconds = 5.0
    s.save(f)
    now = Settings.load(f)
    assert (now.server_url, now.memory, now.review_seconds) == ("http://x/v1", ["the printer is on floor 2"], 5.0)


def test_a_damaged_settings_file_is_kept_beside_the_new_one(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('{"server_url": "http://x/v1", "mem', "utf-8")
    Settings.load(f).save(f)
    assert Settings.load(f) == Settings() and any("http://x/v1" in p.read_text("utf-8") for p in tmp_path.glob("s-unreadable-*"))


@pytest.mark.parametrize("close", [True, False])
def test_closing_the_app_isn_t_the_same_as_stop(start, close):
    n = []

    def model(m):
        n.append(1)
        return act({"do": "plan", "steps": ["one", "two", "three"]}, {"do": "type", "id": 1, "text": f"row {len(n)}"}, {"do": "look"})
    desk = start(one("edit", "Order"), model)
    desk.type("enter the forty orders")
    desk.until(lambda: len(n) > 3)
    desk.agent.finish() if close else desk.agent.stop()
    desk.until(lambda: json.loads(unfinished._patiently(unfinished.FILE.read_text, "utf-8"))["stopped"] is not close)  # it may be replaced just then


@pytest.mark.parametrize("fronts, pressed", [([0, 1, 0, 1], 1), ([1, 0, 1], 1), ([2], 0), ([1, 2], 0)])
def test_a_key_counts_only_if_its_window_got_it(monkeypatch, fronts, pressed):
    from flugs import executor as module
    win, other = Window(1, "Orders", "x", 1, "orders.exe"), Window(2, "Reminder", "x", 2, "outlook.exe")
    done, left = [], list(fronts)
    monkeypatch.setattr(module.win32, "foreground", lambda: left.pop(0) if len(left) > 1 else left[0])
    monkeypatch.setattr(module.win32, "activate", lambda hwnd: True)
    monkeypatch.setattr(module.win32, "describe", lambda hwnd: win if hwnd == 1 else other)
    monkeypatch.setattr(module.win32, "press", done.append)
    ex = module.Executor(None, None, None, None, lambda: None)
    monkeypatch.setattr(ex, "_reach", lambda hwnd: None)
    try:
        ex._do_key({"keys": "down"}, module.Observation(win, [win], [], (0, 0), (1000, 1000)))
    except module.ActionFailed as e:
        assert "Reminder" in str(e)
    assert len(done) == pressed


def test_a_save_that_fails_doesn_t_end_the_work(start, monkeypatch):
    desk = start(one("button", "Open"), [act({"do": "click", "id": 1}, {"do": "done", "text": "Opened."})] * 2)
    monkeypatch.setattr(desk.agent.learned, "save", lambda: (_ for _ in ()).throw(OSError("disk full")))
    desk.ask("open the order")
    desk.ask("now open it again please, the same order")
    assert len(desk.told("done")) == 2


# ---------------------------------------------------------------- and what the review overlooked

def test_text_goes_into_the_box_that_the_step_names(start):
    pc = Pc(App(0x7F000001, "Order", "orders.exe", [Thing("edit", "Name", (300, 200, 460, 240)), Thing("edit", "Amount", (300, 300, 460, 340))]))
    pc.focus = pc.windows[0].things[0]
    desk = start(pc, [act({"do": "type", "text": "500", "id": 2}, {"do": "look"})])
    desk.ask("fill in 500 as the amount")
    assert pc.did("click") == ["Amount"] and pc.focus.name == "Amount"


def test_a_button_named_in_a_type_step_isn_t_pressed(start):
    pc = Pc(App(0x7F000001, "Order", "orders.exe", [Thing("edit", "Name", (300, 200, 460, 240)), Thing("button", "Open", (300, 300, 460, 340))]))
    pc.focus = pc.windows[0].things[0]
    desk = start(pc, [act({"do": "type", "text": "Asha", "id": 2}, {"do": "look"})])
    desk.ask("fill in Asha as the name")
    assert not pc.did("click") and pc.did("type")
