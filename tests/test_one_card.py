"""Replies share one card, and nothing of ours sits on top of the work."""
import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from flugs import marks
from flugs.agent import REPLY, gather
from flugs.marks import SECRET, Marks, aside
from tests.clock import own_clock
from test_progress import DONE, Brain, run  # noqa: F401

SCREEN = QRect(0, 0, 1366, 720)
note = lambda text, **more: {"do": "note", "text": text, **more}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_findings_are_gathered_without_repeats():
    one = gather("", "79: DeepSeek 1214 is being served")
    two = gather(one, "80: Kimi K3.1 is being served")
    assert two.split("\n") == ["79: DeepSeek 1214 is being served", "80: Kimi K3.1 is being served"]
    assert gather(two, "79: deepseek 1214 is being served") == two
    assert gather(two, "80: Kimi K3.1 is being served, and is idle").split("\n")[1] == "80: Kimi K3.1 is being served, and is idle"
    assert gather(two, "79: Kimi K3.1 is being served").count("\n") == 2  # another machine is another finding
    assert gather("", "First\n\nSecond") == "First\n\nSecond"


def test_a_task_uses_one_card_beside_the_work(run):  # noqa: F811
    a, said = run(Brain([note("79 serves DeepSeek", id=1), note("80 serves Kimi")], [DONE]))
    cards = [v for k, v in said if k == "mark"]
    assert {c["name"] for c in cards} == {REPLY} and all(c["rect"] is None for c in cards)
    assert cards[-1]["text"] == "79 serves DeepSeek\n80 serves Kimi" and "80 serves Kimi" in a.shown[REPLY]


def test_labels_that_were_asked_for_stay_apart(run):  # noqa: F811
    _, said = run(Brain([note("Save", id=1), note("Print", id=1)], [DONE]), ask="label every button")
    assert [v["name"] for k, v in said if k == "mark"] == ["", ""]


def test_named_and_big_notes_stay_apart(run):  # noqa: F811
    _, said = run(Brain([note("1 - 0", name="score"), note("GO", size="huge")], [DONE]))
    assert [v["name"] for k, v in said if k == "mark"] == ["score", ""]


def test_a_box_keeps_off_the_window_in_use():
    size, busy = (300, 150), QRect(0, 0, 900, 720)
    assert not QRect(*aside(size, busy, SCREEN, []), *size).intersects(busy)
    full, field = SCREEN, QRect(1000, 560, 300, 40)  # nowhere is free, so at least not on the field itself
    assert not QRect(*aside(size, full, SCREEN, [], field), *size).intersects(field)
    other = QRect(1048, 552, 300, 150)
    assert not QRect(*aside(size, full, SCREEN, [other]), *size).intersects(other)


def test_a_password_box_has_no_field_to_type_it_in(app):
    said = []
    m = Marks(said.append)
    m.ask("Please type your password in the sign-in window.", [], (500, 300, 800, 340))
    assert m.field is None and not m.question.geometry().intersects(QRect(500, 300, 300, 40))
    next(b for b in m.question.findChildren(QPushButton) if b.text().startswith("Done")).click()
    assert said == ["Done, carry on"] and m.question is None
    m.ask("Which report do you mean?", [])
    assert m.field is not None
    m.clear()
    m.close_question()
    assert SECRET.search("Enter the verification code yourself") and not SECRET.search("Should I reset the password?")


def test_a_growing_card_stays_one_card_on_the_screen(app):
    m = Marks(lambda t: None)
    text = ""
    for i in range(12):
        text = gather(text, f"Machine {i}: model-{i} is being served")
        m.note(text, name=REPLY)
    assert len(m.notes) == 1
    card = m.notes[0][0]
    assert "model-0 " in card.findChild(QLabel).text() and "model-11 " in card.findChild(QLabel).text()
    assert m.home().availableGeometry().bottom() >= card.geometry().bottom()
    m.clear()


def test_a_long_reply_scrolls_on_a_small_screen(app):
    m = Marks(lambda t: None)
    text = "\n".join(f"Machine {i}: model-{i} is being served and answers quickly" for i in range(50))
    m.note(text, name=REPLY)
    app.processEvents()
    card, area = m.notes[0][0], m.home().availableGeometry()
    assert area.contains(card.geometry()) and card.height() < area.height() * 0.6
    assert card.text == text and card.scroll.verticalScrollBar().maximum() > 0
    m.note(text + "\nMachine 50: idle", name=REPLY)  # grown, so the newest line shows
    app.processEvents()
    card = m.notes[0][0]
    assert card.scroll.verticalScrollBar().value() == card.scroll.verticalScrollBar().maximum() > 0
    m.ask("Which one? " * 80, ["First", "Second"])
    app.processEvents()
    assert area.contains(m.question.geometry()) and not m.question.geometry().intersects(card.geometry())
    m.clear()


def test_a_short_reply_is_not_cut_or_padded(app):
    m = Marks(lambda t: None)
    m.note("79 serves DeepSeek")
    app.processEvents()
    card = m.notes[0][0]
    assert card.scroll.verticalScrollBar().maximum() == 0 and card.height() < 115  # one or two lines, whatever the font
    m.clear()


def test_the_model_can_send_a_long_answer(run):  # noqa: F811
    long = "\n".join(f"{i}: " + "word " * 12 for i in range(20)) + "\nlast line"
    _, said = run(Brain([note(long)], [DONE]))
    assert [v["text"] for k, v in said if k == "mark"][0].endswith("last line")


def test_cards_make_way_when_the_work_moves_under_them(app):
    m = Marks(lambda t: None)
    work = [(0, 0, 300, 800)]
    m.work = lambda: work[0]
    m.note("79 serves DeepSeek", name=REPLY)
    m.ask("Carry on?", ["Yes", "No"])
    m._cards()[0].move(480, 60)
    busy = QRect(400, 0, 400, 800)
    work[0] = (400, 0, 800, 800)
    m.make_way()
    boxes = [c.geometry() for c in m._cards()]
    assert not any(b.intersects(busy) for b in boxes) and not boxes[0].intersects(boxes[1])
    still = [c.pos() for c in m._cards()]
    m.make_way()
    assert [c.pos() for c in m._cards()] == still  # it doesn't keep hopping
    m.question.moved = True
    work[0] = (0, 0, 400, 800)
    was = m.question.pos()
    m.make_way()
    assert m.question.pos() == was  # someone put it there
    m.field.setText("half an answer")
    m.clear()


def test_a_question_after_findings_keeps_the_card(run):  # noqa: F811
    a, _ = run(Brain([note("79 serves DeepSeek"), {"do": "ask", "text": "Check 80 too?", "options": ["Yes"]}]))
    assert a._asked and a._reply == "79 serves DeepSeek"


def test_a_box_stays_on_the_screen_with_the_work():
    second, size = QRect(-1920, -200, 1920, 1040), (300, 150)  # to the left of the main one, and higher
    for busy in (QRect(-1920, -200, 1000, 1040), QRect(-900, -200, 900, 1040), second):
        box = QRect(*aside(size, busy, second, []), *size)
        assert second.contains(box) and (busy == second or not box.intersects(busy))


@pytest.mark.parametrize("width,height", [(1093, 566), (1280, 672), (1920, 1032), (2560, 1392), (1080, 1872)])
def test_a_summary_fits_every_screen(app, width, height):
    """Laptop, scaled, full HD, large and upright: wide enough to read at a glance, never off the screen."""
    from PySide6.QtCore import QRect
    long = "This page is about travel.\n\n" + "\n".join(f"• Point {i}: something that takes a few words to say properly" for i in range(8)) + "\n\nThat is all there is."
    sizes = []
    for text in ("Done.", long, long * 4):
        card = marks.Card(text, lambda: None, takes_focus=False)
        card.fit(height * 45 // 100, width)
        w, h = card.width(), card.height()
        x, y = marks.aside((w, h), QRect(0, 0, width, height), QRect(0, 0, width, height), [], None)
        assert 0 <= x and 0 <= y and x + w <= width and y + h <= height
        sizes.append(w)
    assert sizes[0] == marks.NARROW <= sizes[1] <= sizes[2] <= marks.WIDEST
    assert width < 1200 or sizes[1] > marks.NARROW


def test_text_is_set_like_a_page_but_never_run_as_code():
    html = marks.laid_out("## Result\n- Hotels: up to **7,500**\n1. First\na <b>tag</b> & <script>x</script>\nhalf **bold")
    assert "<b>Result</b>" in html and "•" in html and "<b>7,500</b>" in html and "1." in html
    assert "&lt;b&gt;tag&lt;/b&gt; &amp; &lt;script&gt;" in html and "**" not in html and "<script" not in html


@pytest.mark.parametrize("what", ["another page", "window closed", "only a count changed", "being answered", "nobody answers"])
def test_a_question_does_not_outlive_its_page(app, monkeypatch, what):
    m = Marks(lambda t: None)
    title, there, clock = ["One more step"], [True], [1000.0]
    monkeypatch.setattr(marks, "page_name", lambda hwnd, real=marks.page_name: marks.re.sub(r"[\d*●•()\[\]\s]+", " ", title[0]).strip())
    monkeypatch.setattr(marks.win32.user32, "IsWindow", lambda h: there[0], raising=False)
    own_clock(monkeypatch, marks, monotonic=lambda: clock[0])
    m.ask("Please tick the box yourself.", [])
    m.question.born = clock[0]
    over = lambda after: (clock.__setitem__(0, clock[0] + after), m.question_over(77, clock[0]))[1]  # noqa: E731
    assert not over(0.7) and not over(0.7)
    if what == "another page":
        title[0] = "Welcome"
        assert not over(0.7) and over(1.4)
    elif what == "window closed":
        there[0] = False
        assert not over(0.7) and over(1.4)
    elif what == "only a count changed":
        title[0] = "(3) One more step *"
        assert not over(5) and not over(5)
    elif what == "being answered":
        title[0] = "Welcome"
        m.field.setText("Bl")
        assert not over(5) and not over(5)
    else:
        assert not over(100) and over(30)
