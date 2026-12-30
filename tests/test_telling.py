"""The step on the bar, the examples, the quiet notification, the shorter Settings, and helpers that go away by themselves."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import re
import time

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from flugs import notify, telling, win32
from flugs import ui as app
from flugs.agent import CONFIRM, IDLE, WORKING
from flugs.marks import POINTED_FOR
from flugs.ui import SettingsDialog
from flugs.win32 import Window
from tests.test_window import ui  # noqa: F401


@pytest.mark.parametrize("action,words", [
    ({"do": "click", "id": 3}, "Clicking “Reply”"), ({"do": "click", "id": 3, "button": "right"}, "Opening the menu of “Reply”"),
    ({"do": "key", "keys": "ctrl+s"}, "Saving"), ({"do": "scroll", "amount": -3}, "Scrolling up"),
    ({"do": "open", "target": "https://www.example.com/a?b=secret"}, "Opening example.com"), ({"do": "open", "target": "Paint"}, "Opening Paint"),
    ({"do": "find", "text": "receipt 90"}, "Looking for “receipt 90”"), ({"do": "drag", "points": [[1, 2], [3, 4]]}, "Drawing"),
    ({"do": "wait", "for": "Save As"}, "Waiting for “Save As”"), ({"do": "note", "text": "x"}, ""), ({"do": "done", "text": "x"}, "")])
def test_each_step_in_a_few_words(action, words):
    assert telling.doing(action, "Reply") == words


def test_what_is_typed_is_never_shown():
    said = telling.doing({"do": "type", "text": "my salary is 5000"}, box="Message")
    assert said == "Writing in “Message”" and telling.doing({"do": "type", "text": "dir"}, shell=True) == "Typing a command"


@pytest.mark.parametrize("program,title,cls,first", [
    ("excel.exe", "Book1 - Excel", "XLMAIN", "Add up this column"), ("msedge.exe", "Inbox (3) - Gmail", "Chrome_WidgetWin_1", "Summarise this email"),
    ("chrome.exe", "Some news", "Chrome_WidgetWin_1", "Summarise this page"), ("chrome.exe", "Slack | general", "Chrome_WidgetWin_1", "Summarise this chat"),
    ("explorer.exe", "Downloads", "CabinetWClass", "Find the newest file here"), ("explorer.exe", "Program Manager", "Progman", "Open …"),
    ("windowsterminal.exe", "PowerShell", "X", "Explain this output"), ("mspaint.exe", "Untitled - Paint", "X", "Draw a house with a tree"),
    ("unknown.exe", "Something", "X", "Open …")])
def test_examples_suit_the_app(program, title, cls, first):
    asks = telling.examples(Window(5, title, cls, 1, program))
    assert asks[0] == first and len(asks) == 3 and all(len(a) < 42 for a in asks)
    assert telling.examples(None) == telling.START


def test_an_example_fills_the_box_but_is_not_sent(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(win32, "describe", lambda hwnd: Window(5, "Downloads", "CabinetWClass", 1, "explorer.exe"))
    part = next(a.menu() for a in ui._menu().actions() if a.text() == "Examples")
    part.aboutToShow.emit()
    assert [a.text() for a in part.actions()][1] == "Make a new folder called …" and len(part.actions()) == 3
    part.actions()[1].trigger()
    assert ui.input.text() == "Make a new folder called …" and ui.input.selectedText() == "…" and ui.log_ == []
    part.aboutToShow.emit()
    assert len(part.actions()) == 3  # filled afresh each time


def test_nothing_pops_up_when_the_box_is_opened(ui):  # noqa: F811
    ui._open_box(True)
    ui.input.setFocus()
    assert not hasattr(ui, "tips")


def test_the_bar_keeps_the_name_of_the_job_while_it_works(ui):  # noqa: F811
    ui._submit("reply to Leah")
    ui.agent.state = WORKING
    ui._show_pill()
    for kind, text in (("doing", "Clicking “Reply”"), ("did", "Clicked “Reply”"), ("doing", "Writing in “Reply”"), ("did", "Typed 40 characters")):
        ui._on_event(kind, text)
        assert ui.job.text() and "Reply to leah".startswith(ui.job.text().rstrip("….").lower().capitalize()) and ui.status.isHidden() and not ui.status.text()
    assert "Writing in “Reply”" in ui.job.toolTip() and "reply to Leah" in ui.job.toolTip()  # for whoever points at it
    ui.agent.waiting = time.monotonic() - 2
    ui._watch_connection()
    assert ui.job.text() and not ui.status.text()
    ui._on_event("done", "Sent the reply")
    assert ui.status.text() == "Sent the reply"


def test_spoken_words_come_before_steps(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(ui.voice), "on", property(lambda self: True))
    ui.agent.state = WORKING
    ui._on_voice("words", "and then open")
    ui._on_event("doing", "Clicking “Reply”")
    assert ui.status.text() == "and then open"


@pytest.fixture
def told(ui, monkeypatch):  # noqa: F811
    """What Windows was asked to show, with the bar on the screen."""
    said = []
    monkeypatch.setattr(notify, "show", lambda tray, title, text: said.append((title, text)))
    monkeypatch.setattr(type(ui), "isMinimized", lambda self: False)
    monkeypatch.setattr(type(ui), "isVisible", lambda self: True)
    monkeypatch.setattr(win32, "locked", lambda: False)
    ui.agent._began = ui.agent.takeover.last_touch = time.monotonic() - 300  # whoever talks to it touches nothing
    return said


def test_a_question_that_can_be_seen_is_not_shown_by_windows_too(ui, told):  # noqa: F811
    ui._on_event("question", {"text": "Which file?", "options": ["A", "B"], "rect": None})
    ui._still_waiting(), ui._still_waiting()
    assert told == [] and ui.marks.question


@pytest.mark.parametrize("answer", ["Saved.", "The West sold the most, with 93. " * 6])
@pytest.mark.parametrize("aloud, away, tell", [(False, True, True), (False, False, False), (True, True, False)])
def test_a_result_is_never_there_twice(ui, told, monkeypatch, answer, aloud, away, tell):  # noqa: F811
    """Windows keeps it only for somebody who was away, and only once it has left the screen."""
    monkeypatch.setattr(ui, "_answers_aloud", lambda: aloud)
    ui._on_event("done", answer)
    assert told == []
    if not away:
        ui.agent.takeover.last_touch = time.monotonic()
    ui._say(""), ui._gone_unread()
    if not ui.message.isHidden():
        assert told == []  # the words under the bar stay longer than those in it
        ui._put_message_away()
    ui._gone_unread()
    assert told == ([("Done", answer)] if tell else [])


def test_what_cannot_be_seen_is_shown_by_windows(ui, told, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(ui), "isMinimized", lambda self: True)
    ui._on_event("done", "Saved.")
    assert told == [("Done", "Saved.")]
    monkeypatch.setattr(type(ui), "isMinimized", lambda self: False)
    monkeypatch.setattr(win32, "locked", lambda: True)
    ui._on_event("done", "Sent.")
    assert told[1:] == [("Done", "Sent.")]


def test_a_question_calls_once_and_an_answer_ends_it(ui, monkeypatch):  # noqa: F811
    said, locked = [], [False]
    monkeypatch.setattr(notify, "show", lambda tray, title, text: said.append((title, text)))
    monkeypatch.setattr(type(ui), "isMinimized", lambda self: False)
    monkeypatch.setattr(type(ui), "isVisible", lambda self: True)
    monkeypatch.setattr(win32, "locked", lambda: locked[0])
    ui._on_event("question", {"text": "Which file?", "options": ["A", "B"], "rect": None})
    assert said == [] and ui.call.isActive()  # it can be seen, so the card is enough
    locked[0] = True
    ui._still_waiting(), ui._still_waiting()
    assert said == [("Flugs has a question", "Which file?")] and not ui.call.isActive()
    ui.settings.notify = False
    ui._on_event("question", {"text": "Another?", "options": [], "rect": None})
    ui._still_waiting()
    ui.marks.close_question()
    ui._still_waiting()
    assert len(said) == 1 and not ui.call.isActive()


def test_a_locked_pc_shows_nothing_private(monkeypatch):
    class Tray:
        said = []
        def icon(self): return None
        def showMessage(self, title, text, *rest): self.said.append(text)
    monkeypatch.setattr(win32, "locked", lambda: True)
    monkeypatch.setattr(notify, "_tray_window", lambda: 0)
    notify.show(Tray(), "Done", "Your salary is 5000")
    assert Tray.said == ["Unlock the PC to see it."] and notify.show(None, "Done", "x") is False


def test_settings_start_short(ui):  # noqa: F811
    ui.settings.server_url = "http://10.0.0.5:8000/v1"
    dialog = SettingsDialog(ui.settings)
    form = dialog.form
    assert dialog.at.text() == "10.0.0.5:8000" and dialog.rest.isHidden()
    assert not form.isRowVisible(dialog.url) and not form.isRowVisible(dialog.key) and form.isRowVisible(dialog.server_row)
    shown = [w for w in (dialog.images, dialog.extra, dialog.think, dialog.look_again, dialog.learn, dialog.instant, dialog.direct, dialog.ahead, dialog.check_work) if not dialog.rest.isAncestorOf(w)]
    assert shown == []
    dialog._change_server()
    assert form.isRowVisible(dialog.url) and form.isRowVisible(dialog.key) and not form.isRowVisible(dialog.server_row)
    dialog.notify.setChecked(False)
    assert dialog._read().notify is False


# ---------------------------------------------------------------- helpers that go away by themselves

def later(ui, seconds):  # noqa: F811
    """As if this much time had gone by, with the person back at work."""
    for card, _ in ui.marks.notes:
        card.born -= seconds
    ui.marks._drawn = {k: v - seconds for k, v in ui.marks._drawn.items()}
    now = time.monotonic()
    ui.marks.tidy(now - seconds, now)


def note(ui, text, **more):  # noqa: F811
    ui._mark({"text": text, "rect": None, "shape": "", "name": "", **more})


def test_a_short_reply_closes_and_a_long_one_stays(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr("flugs.marks.QCursor.pos", lambda: QPoint(-500, -500))
    note(ui, "It is 42.", name="reply")
    ui.agent.shown["reply"] = "It is 42."
    ui.marks.tidy(time.monotonic(), time.monotonic())
    assert len(ui.marks.notes) == 1  # not before it can be read
    later(ui, 60)
    assert ui.marks.notes == [] and "reply" not in ui.agent.shown and ("note", "It is 42.") in ui.lines
    note(ui, "Flour 200 g\nSugar 100 g\nThree eggs\nA little salt")
    later(ui, 4000)
    assert len(ui.marks.notes) == 1  # a list may be needed beside the work


def test_nothing_goes_while_someone_is_away_or_has_put_it_somewhere(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr("flugs.marks.QCursor.pos", lambda: QPoint(-500, -500))
    note(ui, "It is 42.")
    card = ui.marks.notes[0][0]
    card.born -= 900
    ui.marks.tidy(0, time.monotonic() - 100)
    assert len(ui.marks.notes) == 1
    card.moved = True
    later(ui, 900)
    assert len(ui.marks.notes) == 1


def test_a_circle_goes_once_its_button_has_been_clicked(ui):  # noqa: F811
    for x in (300, 600):
        note(ui, "", rect=(x, 300, x + 80, 330), shape="circle", name=f"at {x}")
        ui.agent.shown[f"at {x}"] = "a mark"
    ui.marks.used(QPoint(900, 700))
    assert len(ui.marks.canvas.shapes) == 2
    ui.marks.used(ui.marks._logical((300, 300, 380, 330)).center())
    assert [n for n in ui.marks.named] == ["at 600"] and "at 300" not in ui.agent.shown and len(ui.marks.canvas.shapes) == 1
    later(ui, POINTED_FOR - 20)
    assert len(ui.marks.canvas.shapes) == 1
    later(ui, POINTED_FOR + 1)
    assert ui.marks.canvas.shapes == [] and ui.agent.shown == {}


def test_nothing_goes_while_it_works_or_waits_for_an_answer(ui, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(ui.marks, "tidy", lambda *a: calls.append(1))
    ui.agent.state = WORKING
    ui._keep_tidy()
    ui.agent.state, ui.agent._asked = IDLE, True
    ui.marks.ask("Which of these rooms?", ["Blue", "Green"])
    ui._keep_tidy()
    assert calls == [] and ui.marks.question
    ui.marks.close_question()  # answered, or its page has gone
    ui._keep_tidy()
    assert calls == [1]


def test_a_notice_goes_but_an_error_stays(ui):  # noqa: F811
    ui._on_event("info", "Stopped.")
    assert ui.read.isActive() and not ui.message.isHidden()
    ui._put_message_away()
    assert ui.message.isHidden()
    ui._on_event("info", "Stopped.")
    ui._on_event("error", "The model server can't be reached.")
    assert not ui.read.isActive() and not ui.message.isHidden()


# ------------------------------------------------------------ every message, in words that mean something to the person

FOR_THE_MODEL = re.compile(r"\b(?:id|ids|x and y|coordinates|element|elements|deck|action|to_id|points|again if|use find|look again|look at|0 to 1000|None|find needs|"
                           r"ctrl\+|esc\b)|[\"{}\[\]]|\\\\|\bC:", re.I)


def problems():
    """Every failure the app can raise, with its gaps filled in."""
    import ast
    from pathlib import Path
    for name in ("executor", "agent"):
        for node in ast.walk(ast.parse((Path(telling.__file__).parent / f"{name}.py").read_text("utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("ActionFailed", "NeedsAdmin") and node.args:
                parts = [n for n in ast.walk(node.args[0]) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
                if text := " ".join(p.value for p in parts):
                    yield text


def test_no_failure_shows_the_person_what_was_meant_for_the_model():
    seen = set()
    for problem in problems():
        for said in ("Clicking “Save”", "Writing in “Amount”", "Looking for “Total”", "Switching to “Inbox”", "Opening Excel", ""):
            text = telling.failed(said, problem)
            assert not FOR_THE_MODEL.search(text.replace("“Save”", "")), (problem, text)
            assert text[0].isupper() and len(text) < 130, text
            seen.add(text)
    assert len(seen) > 40


@pytest.mark.parametrize("said, problem, told", [
    ("Clicking “Save”", "“Save” is greyed out", "Couldn't click “Save”: it's greyed out. Trying another way"),
    ("Opening Blender", "no installed app is called “Blender”", "Couldn't open Blender: no app with that name is installed. Trying another way"),
    ("Clicking “Send”", "the front window changed to “Inbox”", "Couldn't click “Send”: another window came to the front. Trying another way"),
    ("Clicking", "x and y must be places on the picture", "Couldn't click there: the spot was off the screen. Trying another way"),
    ("Clicking “Send”", "the user did not allow this. Do not try it another way", "Not done, as you asked")])
def test_a_failure_says_what_and_why(said, problem, told):
    assert telling.failed(said, problem) == told


@pytest.mark.parametrize("result, told", [
    ("clicked “Save”", "Clicked “Save”"), ("zoomed in there. Look whether it is in the middle, and drag or zoom again if not", "Zoomed in there"),
    ("wrote slide 3 (cards) “Three things”. It is in the draft, and shows once you use deck", "Wrote slide 3 “Three things”"),
    ("asked Windows to open Excel, but its window has not appeared yet. Look again before going on", "Waiting for Excel to open"),
    ("made a neat copy, C:\\Users\\a b\\Docs\\Plan - neat.pptx, with 6 things lined up on 2 of 2 slides and opened it. The original is unchanged",
     "Made a neat copy, Plan - neat.pptx, with 6 things lined up on 2 of 2 slides and opened it"),
    ("clicked “Send”, and the message has left its box", "Clicked “Send”"), ("asked “Notes” to close, but it is still open, with a question", "Asked “Notes” to close. It's still open"),
    ("scrolled to “Total”; 3 more match", "Scrolled to “Total”")])
def test_a_result_leaves_out_what_only_the_model_needs(result, told):
    assert telling.finished(result) == told


def test_the_step_names_its_window_and_the_question_says_what_is_stuck():
    assert telling.doing({"do": "switch", "window": 2}, window="Inbox - Outlook") == "Switching to “Inbox”"
    assert telling.doing({"do": "close"}) == "Closing a window" and telling.doing({"do": "power", "what": "restart"}) == "Asking Windows to restart"
    assert telling.stuck("Clicking “Submit”", "“Submit” is greyed out", "Claims - Edge") \
        == "I tried several ways, but I can't click “Submit” in “Claims”, because it's greyed out. How should I go on?"


@pytest.mark.parametrize("keys, said", [("ctrl+a", "Selecting all of it"), ("Ctrl + S", "Saving"), ("ctrl+v", "Pasting"), ("enter", "Pressing Enter"), ("alt+f4", "Pressing Alt+F4")])
def test_shortcuts_are_said_in_words(keys, said):
    assert telling.doing({"do": "key", "keys": keys}) == said
    assert not said.startswith("Pressing") or telling.doing({"do": "key", "keys": keys}, shell=True) == said
    assert telling.doing({"do": "key", "keys": "ctrl+c"}, shell=True) == "Pressing Ctrl+C"  # in a terminal it stops what runs


def test_a_step_that_was_not_announced_is_still_told(ui):  # noqa: F811
    ui.agent.state = WORKING
    ui._on_event("doing", "")
    ui._on_event("did", "Moved the window")
    assert ui.job.toolTip().endswith("Moved the window")


def test_a_message_does_not_end_the_calling_for_an_answer(ui, monkeypatch):  # noqa: F811
    from flugs import notify
    calls = []
    monkeypatch.setattr(notify, "show", lambda tray, title, text: calls.append(text))
    monkeypatch.setattr(ui, "isVisible", lambda: True)
    ui.agent.takeover.last_touch = time.monotonic()
    ui._on_event("question", {"text": "Which file?", "options": ["A", "B"], "rect": None})
    ui._on_event("info", "I'm answering aloud, but the sound of this PC is off.")
    assert not calls and not ui._read_by_now()
    monkeypatch.setattr(win32, "locked", lambda: True)  # they have gone away
    ui._still_waiting()
    assert calls == ["Which file?"] and not ui._read_by_now()
    ui.call.stop()
