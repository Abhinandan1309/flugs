"""What the bar says while a request that was given in a long sentence is worked on."""
import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from flugs import brain
from flugs import ui as module
from flugs.agent import WORKING
from tests.test_abilities import app, ui  # noqa: F401
from tests.test_model_sorts import agent
from tests.whole_app import App, Pc, Thing, act, running

LONG = "You are reducing the whole canvas, please make only the house that you drew smaller and keep the hills and the sun where they are"


def test_the_bar_takes_the_name_that_the_model_gives(ui):  # noqa: F811
    ui._title, ui.agent.state = module.title(LONG), WORKING
    ui._on_event("job", "shrink only the house.")
    ui._on_event("doing", "Clicking “Select”")
    assert ui._title == "Shrink only the house" and ui._title.startswith(ui.job.text().rstrip("…")) and not ui.status.text()


def test_until_then_it_shows_whole_words(ui):  # noqa: F811
    ui._title, ui.agent.state = module.title(LONG), WORKING
    ui._show_pill()
    shown = ui.job.text().rstrip("…").split()
    assert len(shown) >= 2 and module.title(LONG).split()[:len(shown)] == shown


def test_real_news_still_shows_and_then_the_name_comes_back(ui, text="Sent to Asha."):  # noqa: F811
    ui._submit("email Asha and book a room")
    ui.agent.state = WORKING
    ui._on_event("part", text)
    assert text.startswith(ui.status.text().rstrip("…")) and ui.status.text() and not ui.job.text()
    ui.fade.timeout.emit()
    assert ui.job.text() and not ui.status.text()


def test_words_that_do_not_fit_are_left_out_whole():
    QApplication.instance() or QApplication([])
    metrics = QFontMetrics(QApplication.font())
    for room in range(60, 400, 13):
        text = module.fitting(LONG, metrics, room)
        assert metrics.horizontalAdvance(text) <= room
        words = text.rstrip("…").split()
        assert len(words) == 1 or LONG.split()[:len(words)] == [*words[:-1], LONG.split()[len(words) - 1]]


@pytest.mark.parametrize("said, shown", [(LONG, "You are reducing the whole…"), ("open Paint", "Open Paint"), ("Please open Paint.", "Open Paint")])
def test_only_a_shortened_request_ends_in_dots(ui, said, shown):
    ui._submit(said)
    assert ui._title == shown


def test_the_model_is_sent_every_word():
    a = agent()
    a.submit(LONG)
    a._take_messages()
    assert any(LONG in x for x in a.history)
    assert '"job":' in brain.system_prompt(True, "", [], False)


def test_in_the_running_app_the_name_reaches_the_bar(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as start:
        shown = []

        def model(messages):
            shown.append((desk.ui.job.toolTip(), desk.ui._title))
            if len(shown) == 1:
                return act({"do": "click", "id": 1, "job": "Shrink the house"})
            return act({"do": "done", "text": "It is smaller."})
        desk = start(Pc(App(1, "Untitled - Paint", "mspaint.exe", [Thing("button", "Select", (10, 40, 40, 70))])), model)
        desk.type(LONG)
        desk.finish()
        assert shown[1][1] == "Shrink the house" and LONG in shown[1][0]  # and the whole sentence is there when they point at it
        assert not any("FAILED" in x for x in desk.agent.history)
