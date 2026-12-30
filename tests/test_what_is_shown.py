"""What someone sees while they ask, wait and get an answer: every word whole, at the right moment, and gone when it has been read."""
import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QPushButton

from flugs import brain, marks
from flugs.agent import IDLE, REVIEW, WORKING
from tests.test_window import ui  # noqa: F401

LONG = "The report is ready, with a page for every region and a summary at the front. I left the file unsaved, so that you can still change it."


def settle(seconds: float = 0.0) -> None:
    end = time.monotonic() + seconds
    QApplication.processEvents()
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def working(ui, title="Make the report"):  # noqa: F811
    ui.agent.state = WORKING
    ui._title = title
    ui._show_state(WORKING)
    settle()


def finished(ui, text):  # noqa: F811
    ui._on_event("done", text)
    ui.agent.state = IDLE
    ui._show_state(IDLE)
    settle()


def test_a_long_result_can_be_read_to_the_end(ui):  # noqa: F811
    working(ui)
    finished(ui, LONG)
    assert not ui.message.isHidden() and ui.message.text() == LONG and "…" not in ui.status.text()
    assert ui.message.height() >= ui.message.heightForWidth(ui.message.width())


def test_a_short_result_stays_in_the_bar(ui):  # noqa: F811
    working(ui)
    finished(ui, "Sent.")
    assert ui.status.text() == "Sent." and ui.message.isHidden()


def test_what_is_on_a_card_already_is_not_said_again(ui):  # noqa: F811
    working(ui)
    ui._log("user", "make the report")
    ui._log("note", LONG)
    finished(ui, LONG)
    assert ui.message.isHidden() and "…" not in ui.status.text()


def test_the_bar_stays_where_it_is(ui):  # noqa: F811
    ui.show()
    ui._open_box(True)
    settle(0.4)
    spots = {ui.box.mapToGlobal(QPoint(0, 0)).toTuple()}
    for change in (lambda: working(ui), lambda: finished(ui, LONG), ui._put_message_away, lambda: ui._say(""), lambda: working(ui), lambda: finished(ui, "Sent.")):
        change()
        settle(0.05)
        spots.add(ui.box.mapToGlobal(QPoint(0, 0)).toTuple())
    assert len(spots) == 1, spots


def test_the_words_understood_are_shown_before_the_name_of_the_job(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ui, "_heard", lambda text: working(ui, "Erase the line"))
    monkeypatch.setattr(type(ui.voice), "on", property(lambda s: True))
    seen = []
    show = ui._show_pill
    monkeypatch.setattr(ui, "_show_pill", lambda: (show(), seen.append(ui.status.text() or ui.job.text())))
    for kind, text in (("words", "erase the"), ("thinking", ""), ("heard", "Erase the line on the left"), ("listening", "")):
        ui._on_voice(kind, text)
        settle()
    assert set(seen) == {"erase the", "Erase the line on the left"}  # nothing flashes up in between
    ui._seen()
    assert ui.job.text() == "Erase the line"
    ui._understood = "Erase the line on the left"
    ui._on_voice("hearing", "")
    assert not ui._understood


def test_a_message_about_a_page_can_be_read_although_the_page_changes(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(marks, "page_name", lambda hwnd: "another page")
    monkeypatch.setattr(marks.win32.user32, "IsWindow", lambda hwnd: 1)
    ui._tell("Stopped.")
    ui._about = (1, "the page it was")
    ui._keep_tidy()
    assert not ui.message.isHidden()
    ui._shown_at -= 10
    ui._keep_tidy()
    assert ui.message.isHidden()


def test_the_countdown_waits_while_the_mouse_is_on_it_and_ends_in_the_right_words(ui):  # noqa: F811
    ui._show_state(REVIEW, {"kind": "send", "reason": "Click “Send” in “Mail”", "rect": (300, 300, 380, 330), "seconds": 3.0})
    card, at = ui.marks.reviewed, QPointF(5, 5)
    QApplication.sendEvent(card, QEnterEvent(at, at, at))
    assert ui.agent.hovering
    QApplication.sendEvent(card, QEvent(QEvent.Type.Leave))
    assert not ui.agent.hovering
    said = [card.label.text()]
    ui.marks.countdown.run(0.05)
    settle(0.1)
    said.append(card.label.text())
    ui.marks.countdown.run(0)
    assert [*said, card.label.text()] == ["Sending in 3…", "Sending…", "Sending on hold"]
    ui._show_state(WORKING)


def test_every_answer_to_a_question_can_be_read_whole(ui):  # noqa: F811
    options = ["The first one", "The draft from last week, the one in the shared folder of the design team", "Both"]
    got = []
    ui.marks.answer = got.append
    ui.marks.ask("Which one do you mean?", options)
    settle()
    buttons = [b for b in ui.marks.question.findChildren(QPushButton) if b.text() != "✕"]
    assert [" ".join(b.text().split()) for b in buttons] == options
    for b in buttons:
        assert max(b.fontMetrics().horizontalAdvance(line) for line in b.text().split("\n")) < b.width()
    buttons[1].click()
    assert got == [options[1]]


@pytest.mark.parametrize("text, rows, numbers", [
    ("Region | Sales\nNorth | 1,240\nSouth | 980", 3, [False, True]),
    ("| Name | Due | Amount |\n|---|:---:|---:|\n| A <b> | May | $98.50 |\nand more", 2, [False, False, True]),
    ("Write a | b for a choice", 0, []), ("a | b\nc | d | e", 0, []), ("One line\nand another", 0, [])])
def test_a_table_is_a_table(text, rows, numbers):
    found = marks.table(text.split("\n"))
    assert (len(found.cells), found.numbers) == (rows, numbers) if rows else found is None
    page = marks.laid_out(text)
    assert page.count("<tr>") == rows and "---" not in page and "<b>&gt;" not in page
    assert ("|" in page) == (rows == 0 and "|" in text)


@pytest.mark.parametrize("detail, shown", [
    ("<!DOCTYPE html>\n<html><body>Error 500</body></html>", ""), ('{"error":{"message":"The model is loading","code":3}}', "The model is loading"),
    ('{"object":"error","message":"Too many people\\nat once"}', "Too many people at once"), ('{"error": {"message": "It was cut off here", "param": "me', "It was cut off here"),
    ("plain words", "plain words"), ("", ""), ("[1, 2]", "[1, 2]")])
def test_what_the_server_said_in_words(detail, shown):
    assert brain._readable(detail) == shown
    assert len(brain._readable("word " * 300)) < 250
