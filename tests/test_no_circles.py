"""The same work isn't done over and over, and what is said about it is true: to the model, and to the person."""
import dataclasses
import re

import numpy as np
import pytest

from flugs import telling
from flugs.executor import Observation
from flugs.progress import Progress
from flugs.uia import Element
from flugs.win32 import Window
from tests.whole_app import App, Pc, Thing, act, running, words_of

LETTER = "Dear Sir or Madam, I am asking for three days of leave, from Monday to Wednesday. Yours faithfully"
REWRITE = act({"do": "click", "id": 1}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": LETTER})


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as start:
        yield start


def notepad(text: str = "") -> App:
    return App(5, "Letter - Notepad", "notepad.exe", [Thing("document", "Text editor", (0, 100, 1000, 700), value=text)])


# ------------------------------------------------------------ the letter that was typed six times

def test_what_is_there_already_is_not_typed_again(start):
    pad = notepad("bread and milk")
    desk = start(Pc(pad), [REWRITE] * 6 + [act({"do": "done", "text": "The letter is there."})])
    desk.ask("write a leave letter in Notepad")
    assert pad["Text editor"].value == LETTER
    assert "".join(desk.pc.did("type")) == LETTER  # once
    told = "\n".join(desk.agent.history)
    assert "The box now holds exactly this text" in told and "already holds exactly this text" in told


def test_replacing_a_text_by_the_same_does_not_drop_the_steps_after_it(start):
    """A form was filled in again after a message had covered its button. The text was there already, that counted as a failure, and Save was never pressed."""
    pad = App(5, "Notes", "notes.exe", [Thing("edit", "Comment", (0, 100, 600, 140)), Thing("button", "Save comment", (0, 200, 120, 230))])
    pad["Comment"].value = LETTER
    again = act({"do": "click", "id": 1}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": LETTER}, {"do": "click", "id": 2})
    desk = start(Pc(pad), [again, act({"do": "done", "text": "Saved."})])
    desk.ask("put the comment in and save it")
    told = "\n".join(desk.agent.history)
    assert pad["Comment"].value == LETTER and not desk.pc.did("type") and "nothing had to be typed" in told
    assert "clicked “Save comment”" in told


@pytest.mark.parametrize("wrong", ["Dear team,  the library is open.", "Dear team, the\nlibrary is open.", "Dear team, the library is open"])
def test_a_space_too_many_can_be_put_right(start, wrong):
    """What a break in the middle of typing can leave. Taken for the same text, it could never be mended."""
    right = "Dear team, the library is open."
    pad = notepad()
    write = lambda text: act({"do": "click", "id": 1}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": text})  # noqa: E731
    desk = start(Pc(pad), [write(wrong), write(right), write(right), act({"do": "done", "text": "It is there."})])
    desk.ask("write to the team in Notepad")
    assert pad["Text editor"].value == right
    assert "".join(desk.pc.did("type")) == wrong + right  # and not a third time


@pytest.mark.parametrize("there", ["The library stays open on ", "The library stays open on", "The library stays open on Monday. Please"])
def test_a_text_that_was_broken_off_is_finished(start, there):
    """A long text goes in piece by piece. Cut off just after a piece, the box holds that piece, and it was taken for the whole."""
    text = "The library stays open on Monday. Please bring the signed forms, and ask Priya if anything is unclear."
    pad = notepad(there)
    desk = start(Pc(pad), [act({"do": "click", "id": 1}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": text})] * 3 + [act({"do": "done", "text": "It is there."})])
    desk.agent.executor.opened.whole.clear()
    desk.ask("finish the notice in Notepad")
    assert pad["Text editor"].value == text and "".join(desk.pc.did("type")) == text


def test_a_long_line_of_the_same_signs_is_typed_whole(start):
    line = ("= " * 60).strip()
    pad = notepad()
    desk = start(Pc(pad), [act({"do": "click", "id": 1}, {"do": "type", "text": line}), act({"do": "done", "text": "It is there."})])
    desk.ask("draw a line of equals signs in Notepad")
    assert pad["Text editor"].value == line


def test_a_program_that_changes_line_breaks_does_not_get_it_again_and_again(start, monkeypatch):
    text = "Dear Sir,\n\nPlease grant me leave.\n\nThank you"
    pad = notepad()
    write = act({"do": "click", "id": 1}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": text})
    pc = Pc(pad)
    desk = start(pc, [write] * 4 + [act({"do": "done", "text": "It is there."})])
    focused = desk.agent.inspector.focused

    def tidied(*a, **k):  # it keeps no empty lines, as some editors read them out
        return [dataclasses.replace(e, value=e.value.replace("\n\n", "\n")) if e.value else e for e in focused(*a, **k) or []]
    monkeypatch.setattr(desk.agent.inspector, "focused", tidied)
    desk.ask("write a leave letter in Notepad")
    assert "".join(desk.pc.did("type")) == text  # once
    assert "Only its spaces or line breaks differ" in "\n".join(desk.agent.history)


def test_success_puts_the_earlier_failure_out_of_date(start):
    desk = start(Pc(notepad("bread and milk")), [REWRITE, REWRITE, act({"do": "done", "text": "The letter is there."})])
    desk.ask("write a leave letter in Notepad")
    lines = desk.agent.history
    failed = next(i for i, x in enumerate(lines) if x.startswith("FAILED type"))
    worked = next(x for x in lines[failed:] if x.startswith("OK type"))
    assert "no longer counts" in worked


def test_the_same_words_twice_when_they_are_wanted_twice(start):
    pad = notepad()
    again = act({"do": "type", "text": "hip hip hooray", "again": True})
    desk = start(Pc(pad), [act({"do": "click", "id": 1}, {"do": "type", "text": "hip hip hooray"}), again, act({"do": "done", "text": "Twice."})])
    desk.ask("write hip hip hooray in Notepad, two times")
    assert pad["Text editor"].value == "hip hip hooray" * 2


# ------------------------------------------------------------ going round in circles

WORD = Window(3, "Report - Word", "x", 30, "winword.exe")


def seen(*names: str, value: str = "", window: Window = WORD, shade: int = 0) -> Observation:
    listed = [Element(i, "button", n, (10 * i, 10, 10 * i + 8, 20)) for i, n in enumerate(names, 1)]
    if value:
        listed.append(Element(len(names) + 1, "document", "Page", (0, 50, 900, 700), value=value))
    return Observation(window, [window], listed, (0, 0), (1600, 1000), small=np.full((10, 16), shade, np.uint8), grey=np.full((100, 160), shade, np.uint8))


def go(progress: Progress, steps, rounds: int = 1) -> tuple[list[str], int]:
    """All that is said about these steps, and after how many it is stopped, or 0."""
    said, n = [], 0
    for _ in range(rounds):
        for action, obs in steps:
            n += 1
            advice, stop = progress.worked(dict(action), obs)
            said += [advice] if advice else []
            if stop:
                return said, n
    return said, 0


def picture_in_word(k: int) -> list:
    """Put a picture in, look, take it back: never quite the same twice."""
    size = lambda n: (200 + 7 * k + n, 300)  # noqa: E731
    page = seen("Home", "Insert", "Crop", value=f"India {'x' * (k % 3)}", shade=20 * (k % 10))
    dialog = seen("File name", "Open", "Cancel", value=f"{k % 4} files", window=Window(9, "Insert Picture", "#32770", 30, "winword.exe"))
    steps = [({"do": "click", "id": 2}, page), ({"do": "click", "x": size(1)[0], "y": 300}, page), ({"do": "type", "text": "C:\\Docs\\chart.png"}, dialog),
             ({"do": "key", "keys": "enter"}, dialog), ({"do": "click", "id": 3}, page), ({"do": "key", "keys": "escape"}, page), ({"do": "key", "keys": "ctrl+z"}, page)]
    return steps[:4] + steps[6:] if k % 2 else steps


def test_undoing_its_own_work_again_and_again_is_a_circle():
    progress = Progress()
    said, stopped = go(progress, [s for k in range(16) for s in picture_in_word(k)])
    circle = [x for x in said if "circle" in x]
    assert len(circle) == 2 and "Insert" in circle[0]  # what the circle is made of
    assert "say plainly what is there and what isn't" in circle[1]
    assert 0 < stopped < 60


def test_the_same_old_ground_in_new_order_is_a_circle():
    """Several menus, each with another view, in ever another order. No step is done twice from the same screen in a row."""
    menus = {n: seen("Home", "Insert", "Layout", n + " tools", shade=30 * i) for i, n in enumerate(("Home", "Insert", "Layout", "View"))}
    steps = []
    for k in range(60):
        names = list(menus)
        steps.append(({"do": "click", "id": 1 + (k * k + k // 3) % 3}, menus[names[(k * 5 + k // 4) % 4]]))
    said, stopped = go(Progress(), steps)
    assert said and stopped


def test_scrolling_up_and_down_is_noticed():
    progress = Progress()
    steps = [({"do": "scroll", "amount": a}, seen("Page", f"Part {i}")) for i, a in enumerate((5, 6, -4, 3, -7, 5, -2, 8, -5, 4, -6, 7, -3, 5, -4))]
    said, stopped = go(progress, steps)
    assert "find" in said[0] and "read" in said[0] and stopped


def test_scrolling_down_a_long_page_is_none():
    steps = [({"do": "scroll", "amount": 5}, seen("Page", f"Part {i}")) for i in range(80)]
    assert go(Progress(), steps) == ([], 0)


def test_scrolling_between_other_work_is_none():
    steps = [x for i in range(20) for x in (({"do": "scroll", "amount": 5}, seen("Page", f"Part {i}")), ({"do": "click", "id": 2}, seen("Page", f"Part {i}")),
                                            ({"do": "scroll", "amount": -5}, seen("Page", f"Part {i}", "Ticked")))]
    assert go(Progress(), steps) == ([], 0)


# ------------------------------------------------------------ long jobs that get on

def test_a_long_table_is_no_circle():
    steps = [x for row in range(80) for x in (
        ({"do": "key", "keys": "ctrl+c"}, seen("Copy", window=Window(8, "Orders - Edge", "Chrome_", 8, "msedge.exe"), value=f"order {row}")),
        ({"do": "switch", "window": 2}, seen("Copy", window=Window(8, "Orders - Edge", "Chrome_", 8, "msedge.exe"), value=f"order {row}")),
        ({"do": "key", "keys": "ctrl+v"}, seen("Save", value=f"rows {row}")), ({"do": "key", "keys": "enter"}, seen("Save", value=f"rows {row} and one")),
        ({"do": "switch", "window": 2}, seen("Save", value=f"rows {row} and one")))]
    assert go(Progress(), steps) == ([], 0)


def test_many_files_are_no_circle():
    folder = Window(8, "Receipts - File Explorer", "Cabinet", 8, "explorer.exe")
    names = [f"Receipt {i}.pdf" for i in range(60)]
    steps = [x for i in range(60) for x in (
        ({"do": "click", "id": 1 + i}, seen(*names, window=folder)), ({"do": "key", "keys": "enter"}, seen(*names, window=folder, value=f"{names[i]} selected")),
        ({"do": "key", "keys": "ctrl+s"}, seen("Save", window=Window(20 + i, f"{names[i]} - Reader", "x", 9, "reader.exe"))),
        ({"do": "close"}, seen("Save", window=Window(20 + i, f"{names[i]} - Reader", "x", 9, "reader.exe"))))]
    assert go(Progress(), steps) == ([], 0)


def test_a_few_corrections_in_a_long_text_are_no_circle():
    steps = []
    for i in range(12):
        steps += [({"do": "type", "text": f"paragraph {i}, first part"}, seen("Bold", value=f"text {i}")), ({"do": "type", "text": f"paragraph {i}, last part"}, seen("Bold", value=f"text {i} more")),
                  ({"do": "click", "id": 1}, seen("Bold", value=f"text {i} all")), ({"do": "key", "keys": "ctrl+z"}, seen("Bold", value=f"text {i} bold"))]
    assert go(Progress(), steps) == ([], 0)


def test_the_same_few_buttons_on_forty_slides_are_no_circle():
    """Only the picture tells one slide from the next, and in that only a word."""
    steps = []
    for slide in range(40):
        view = seen(*(f"Tool {i}" for i in range(20)))
        view.grey[8:14, 3 * slide:3 * slide + 20] = 90
        view.small = view.grey.reshape(10, 10, 16, 10).mean((1, 3)).astype(np.uint8)
        steps += [(a, dataclasses.replace(view)) for a in ({"do": "key", "keys": "pagedown"}, {"do": "click", "id": 3}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": "18"}, {"do": "key", "keys": "enter"})]
    said, stopped = go(Progress(), steps)
    assert not stopped and not any("circle" in x for x in said)


def test_pressing_plus_forty_times_is_meant():
    steps = [({"do": "click", "id": 1}, seen("More", value=f"{i} pieces")) for i in range(40)]
    assert go(Progress(), steps) == ([], 0)


def test_a_long_job_through_the_whole_app_is_left_alone(start):
    """Forty records, the same three steps for each, and often the same value."""
    page = App(5, "Records - Stock", "stock.exe", [Thing("button", "Next", (10, 10, 90, 40)), Thing("text", "Record 0", (110, 10, 300, 40)), Thing("edit", "Pieces", (0, 100, 300, 130), value="0")])
    kept = []

    def onward():
        kept.append(page["Pieces"].value)
        page.things[1].name, page["Pieces"].value = f"Record {len(kept)}", "0"
    page["Next"].does = onward
    fill = lambda n: act({"do": "click", "id": 2}, {"do": "key", "keys": "ctrl+a"}, {"do": "type", "text": str(10 + n % 3)}, {"do": "click", "id": 1})  # noqa: E731
    desk = start(Pc(page), lambda messages: fill(len(kept)) if len(kept) < 40 else act({"do": "done", "text": "All forty are in."}))
    desk.type("enter the pieces for all forty records")
    desk.finish(90)
    assert kept == [str(10 + n % 3) for n in range(40)] and desk.told("ask") == [] and "STUCK" not in "\n".join(desk.agent.history)


def test_a_circle_ends_with_what_is_there_and_what_is_not(start):
    """The model never stops by itself here, so the app does, and says so honestly."""
    marks = []
    page = App(5, "Report - Word", "winword.exe", [Thing("button", "Insert", (10, 10, 90, 40)), Thing("button", "Crop", (110, 10, 190, 40)), Thing("document", "Page", (0, 100, 1000, 700), value="India")])
    page["Insert"].does = lambda: setattr(page["Page"], "value", "India [picture]")
    page["Crop"].does = lambda: marks.append(1) or setattr(page["Page"], "value", "India [picture" + "." * (len(marks) % 5) + "]")
    pc = Pc(page)
    press = pc.press
    pc.press = lambda combo: (press(combo), setattr(page["Page"], "value", "India") if combo == "ctrl+z" else None)
    turns = [act({"do": "click", "id": 1}), act({"do": "click", "id": 2}), act({"do": "key", "keys": "ctrl+z"})]
    asked = []
    desk = start(pc, lambda messages: asked.append(words_of(messages)) or turns[(len(asked) - 1) % 3])
    desk.ask("put the picture into the report")
    assert len(asked) < 70
    said = desk.told("ask")[-1]
    assert "went round in circles" in said and "undoing it" in said and "isn't finished" in said


# ------------------------------------------------------------ one answer

def test_a_question_after_a_finished_job_gets_one_answer(start):
    lists = []

    def model(messages):
        words = words_of(messages)
        lists.append(words)
        if "continue" not in words:
            return act({"do": "done", "text": "Created the slides."})
        if "[ ] 1." in words:  # the finished job is shown as still open, so it is reported once more
            return act({"do": "done", "for": 1, "text": "Created the slides."}, {"do": "done", "text": "Yes, it is all there."})
        return act({"do": "done", "text": "Yes, it is all there."})
    desk = start(Pc(notepad()), model)
    desk.ask("make three slides about our plan")
    desk.ask("continue with the notes for it, do you have all the information that you need?")
    assert desk.told("part") == [] and desk.told("done") == ["Created the slides.", "Yes, it is all there."]


def test_the_same_answer_is_not_given_twice(start):
    yes = "Yes. All the information about the plan is gathered: dates, people and costs."
    desk = start(Pc(notepad()), [act({"do": "note", "text": yes}, {"do": "done", "text": "Yes, all the information about the plan is gathered."})])
    desk.ask("do you have all the information about the plan?")
    lines = [text for kind, text in desk.ui.lines if "gathered" in text]
    assert lines == [yes]


# ------------------------------------------------------------ words for the person

@pytest.mark.parametrize("result, told", [
    ("clicked “6. Results and outlook”", "Clicked “6. Results and outlook”"), ("scrolled to “6. Results”; 3 more match", "Scrolled to “6. Results”"),
    ("typed 40 characters. The box now holds exactly this text", "Typed 40 characters"),
    ("clicked the button without a name, right of the box Message (it looks like “Paste”)", "Clicked what looks like “Paste”"),
    ("clicked the button without a name, right of the box Message", "Clicked an icon without a name"),
    ("asked Windows to open https://www.example.com/a?q=1, but its window has not appeared yet. Look again before going on", "Waiting for example.com to open"),
    ("opened https://www.example.com/a?q=1", "Opened example.com"),
    ("switched to “Our plan - Profile 1 - Microsoft\u200b Edge”", "Switched to “Our plan”"), ("closed “Untitled - Notepad”", "Closed “Untitled - Notepad”")])
def test_what_was_done_is_said_in_true_and_whole_words(result, told):
    assert telling.finished(result) == told


@pytest.mark.parametrize("said, problem, told", [
    ("Clicking", "something nobody thought of", "Couldn't click there. Trying another way"),
    ("Clicking “OK”", "something nobody thought of", "Couldn't click “OK”. Trying another way"),
    ("", "something nobody thought of", "One step didn't work. Trying another way"),
    ("Writing in “Text editor”", "nothing was entered, because “Letter” already holds text that isn't yours. If the user", "Left your text in “Letter” alone. Starting a new page instead"),
    ("Writing in “Text editor”", "nothing was typed, because the box already holds exactly this text. Go on", "The text is there already, so it wasn't typed again")])
def test_a_failure_says_what_did_not_work(said, problem, told):
    assert telling.failed(said, problem) == told


def test_only_a_box_is_written_in(start):
    pad = notepad()
    pad.things.append(Thing("button", "Cancel", (10, 10, 90, 40)))
    pc = Pc(pad)
    pc.focus = pad["Text editor"]
    desk = start(pc, [act({"do": "click", "id": 2}, {"do": "type", "text": "hello there"}), act({"do": "done", "text": "Written."})])
    desk.ask("write hello there")
    assert not any("in “Cancel”" in x for x in desk.told("doing", "step")) and "Written." in desk.told("done")


def test_a_long_name_shows_that_it_goes_on(start):
    name = "Everything that has to be ready before the visit of the auditors on the second floor"
    pad = notepad()
    pad.things.append(Thing("button", name, (10, 10, 90, 40)))
    desk = start(Pc(pad), [act({"do": "click", "id": 2}), act({"do": "done", "text": "Clicked."})])
    desk.ask("click the long one")
    did = next(x for x in desk.told("did") if x.startswith("Clicked"))
    assert did.endswith("…”") and len(did) < 80


def test_a_garbled_reply_is_told_in_plain_words(start):
    desk = start(Pc(notepad()), ['{"do":"click","id":1 "x"}\n', act({"do": "done", "text": "All good."})])
    desk.ask("click it")
    assert desk.told("trace") and not any(re.search(r"[{}\"<>]", x) for x in desk.told("trace"))


def test_a_page_in_the_browser_in_front_has_opened(start):
    edge = App(8, "News - Microsoft Edge", "msedge.exe", [Thing("document", "News", (0, 100, 1000, 700))], cls="Chrome_WidgetWin_1")
    pc = Pc(edge)
    pc.open = lambda target: (pc._note("open", target), setattr(edge, "title", "Weather - Microsoft Edge"))
    desk = start(pc, [])
    desk.agent.executor  # built by now
    from flugs import apps
    apps.open_url = pc.open
    desk.server.model = [act({"do": "open", "target": "https://www.example.com/weather"}), act({"do": "done", "text": "It is open."})]
    desk.ask("open the weather page")
    assert "Opened example.com" in desk.told("did")


def test_a_window_without_a_title_is_called_by_its_program(monkeypatch):
    from flugs import executor
    monkeypatch.setattr(executor.win32, "out_of_reach", lambda hwnd: True)
    monkeypatch.setattr(executor.win32, "describe", lambda hwnd: Window(4, "", "x", 5, "Taskmgr.exe"))
    with pytest.raises(executor.NeedsAdmin, match="“Taskmgr” runs as administrator"):
        executor.Executor._reach(4)


def test_a_new_task_forgets_places_written_without_quotes():
    from flugs.agent import OLD_PLACES, _short
    line = f"OK {_short({'do': 'click', 'id': 17, 'x': 5.5, 'to_x': -3, 'on': 'Save'})}: clicked “Save”"
    assert OLD_PLACES.sub("", line) == "OK click on='Save': clicked “Save”"


def test_the_same_words_go_into_the_next_box_although_the_click_was_slow(monkeypatch):
    """From and To can be the same city. The cursor is still in From when the text for To comes, so From must not count."""
    from dataclasses import replace

    from flugs import executor as module
    from flugs.executor import Executor
    from tests.test_ahead import el, view
    first, second = replace(el(1, "edit", "From"), value="Pune"), el(2, "edit", "To")
    at, typed = [first], []

    class Page:
        def focused(self):
            return [at[0]]

        def focus(self, hwnd, want):
            at[0] = second
            return True
    ex = Executor(Page(), None, None, None, lambda: None)
    obs = view(first, second)
    monkeypatch.setattr(module.win32, "is_browser", lambda hwnd: True)
    monkeypatch.setattr(module.win32, "foreground", lambda: obs.window.hwnd)
    monkeypatch.setattr(module.win32, "text_box", lambda: 0)
    monkeypatch.setattr(module.win32, "type_chunk", lambda t: typed.append((at[0].name, t)))
    monkeypatch.setattr(ex, "_front", lambda o: obs.window)
    ex._clicked, ex._aimed = module.time.monotonic(), second
    ex._do_type({"do": "type", "text": "Pune"}, obs)
    assert typed == [("To", "Pune")]
