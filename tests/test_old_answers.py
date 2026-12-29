"""An answer that is still on the screen when the next request comes."""
import pytest

from tests.whole_app import App, Pc, Thing, act, running

LONG = "Three mails today.\nAsha moved the review.\nLeo sent the budget.\nHR asks for the form."


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def cards(desk) -> list[str]:
    return [c.text for c, _ in desk.ui.marks.notes]


@pytest.mark.parametrize("instant, then, stays", [(False, "press the button in this window for me", False), (True, "click Order", False), (True, "scroll down", True)])
def test_it_makes_room_for_the_next_job(start, instant, then, stays):
    pc = Pc(App(0x7F000001, "Orders", "orders.exe", [Thing("button", "Order", (300, 300, 460, 340))]))
    desk = start(pc, [act({"do": "note", "text": LONG}, {"do": "done", "text": "That is all."}),
                      act({"do": "click", "id": 1}, {"do": "look"}), act({"do": "done", "text": "Pressed."})], instant=instant)
    desk.say("what came in today"), desk.finish()
    assert cards(desk) == [LONG]
    desk.say(then), desk.finish()
    assert (LONG in cards(desk)) is stays and any(LONG in text for _, text in desk.ui.lines)


def test_it_stays_while_a_question_is_only_answered(start):
    pc = Pc(App(0x7F000001, "Orders", "orders.exe", [Thing("button", "Order", (300, 300, 460, 340))]))
    desk = start(pc, [act({"do": "note", "text": LONG}, {"do": "ask", "text": "Which one shall I open?"}), act({"do": "click", "id": 1}, {"do": "look"}),
                      act({"do": "done", "text": "Opened."})])
    desk.say("what came in today"), desk.finish()
    desk.say("the second one"), desk.finish()
    assert LONG in cards(desk)


LEFT = {
    "answer": [{"do": "note", "text": LONG}, {"do": "done", "text": "That is all."}],
    "note beside a control": [{"do": "note", "text": "This one is late", "id": 1}, {"do": "done", "text": "Shown."}],
    "circle": [{"do": "point", "id": 1}, {"do": "done", "text": "There it is."}],
    "drawing": [{"do": "draw", "points": [[100, 200], [300, 250]]}, {"do": "done", "text": "Drawn."}],
    "question": [{"do": "ask", "text": "Which one shall I open?", "options": ["The first", "The second"]}],
}


@pytest.mark.parametrize("left", LEFT)
def test_nothing_of_the_last_job_is_left_once_the_next_one_is_done(start, left):
    pc = Pc(App(0x7F000001, "Orders", "orders.exe", [Thing("button", "Order", (300, 300, 460, 340))]))
    replies = [LEFT[left], [{"do": "sort", "as": "new"}, {"do": "click", "id": 1}, {"do": "look"}], [{"do": "done", "for": "all", "text": "Pressed the button."}]]
    desk = start(pc, [act(*r) for r in replies])
    desk.say("show me what is late"), desk.finish()
    m = desk.ui.marks
    assert m.notes or m.question or m.canvas and m.canvas.shapes
    desk.say("press Order in this window for me"), desk.finish()
    assert ("click", "Order") in [tuple(d[:2]) for d in pc.log] if hasattr(pc, "log") else True
    assert not m.notes and not m.question and not (m.canvas and m.canvas.shapes)
