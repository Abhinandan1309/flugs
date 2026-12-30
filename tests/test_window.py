"""How the window treats speech. Runs off-screen, with the agent's actions replaced by a log."""
import os
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from flugs import marks, voice
from flugs.agent import CONFIRM, IDLE, WORKING
from flugs.config import Settings
from flugs.ui import Overlay, SettingsDialog


@pytest.fixture
def ui(monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = Overlay(Settings(server_url="http://127.0.0.1:1/v1"))
    window.log_ = []
    monkeypatch.setattr(Settings, "save", lambda self: window.log_.append(("saved",)))
    for name in ("submit", "stop", "answer"):
        monkeypatch.setattr(window.agent, name, lambda *a, n=name: window.log_.append((n, *a)))
    yield window
    app.processEvents()
    window.marks.clear()
    window.clear_way.stop()
    window.agent.watcher.stop()  # or every test leaves another copy taking pictures of the screen


def test_speech_becomes_a_task(ui):
    ui._on_voice("heard", "Open Excel")
    assert ui.log_ == [("submit", "Open Excel")]


def test_saying_stop_stops_only_a_running_task(ui):
    ui.agent.state = WORKING
    ui._on_voice("heard", "Stop.")
    assert ui.log_ == [("stop",)]


@pytest.mark.parametrize("said", ["Yes", "Allow once", "Okay, allow it.", "Go ahead"])
def test_voice_can_never_approve(ui, said):
    ui.agent.state = CONFIRM
    ui._on_voice("heard", said)
    assert ui.log_ == []


def test_saying_stop_during_approval_stops(ui):
    ui.agent.state = CONFIRM
    ui._on_voice("heard", "stop")
    assert ui.log_ == [("stop",)]


def test_download_needs_a_second_press(ui, monkeypatch):
    from flugs import fetch
    monkeypatch.setattr(fetch, "ITSELF", False)  # where it does get things by itself, asking would only be in the way
    calls = []
    monkeypatch.setattr(voice, "model_ready", lambda *_: False)
    monkeypatch.setattr(voice, "download_model", lambda *_: calls.append(1))
    monkeypatch.setattr(ui.voice, "start", lambda: None)
    ui._toggle_mic()
    assert not calls and ui._download == "offered"
    ui._toggle_mic()
    assert ui._download == "running"


def test_question_popup_answers_by_button_or_typing(ui):
    ui._on_event("question", {"text": "Which file?", "options": ["Budget", "Plan"], "rect": (300, 300, 380, 330)})
    from PySide6.QtWidgets import QPushButton
    next(b for b in ui.marks.question.findChildren(QPushButton) if b.text() == "Plan").click()
    assert ui.log_ == [("submit", "Plan")] and ui.marks.question is None
    ui._on_event("question", {"text": "Which file?", "options": [], "rect": None})
    ui.marks.field.setText("the third one")
    ui.marks.field.returnPressed.emit()
    assert ui.log_[-1] == ("submit", "the third one")


def test_closing_a_question_sends_nothing(ui):
    ui._on_event("question", {"text": "Sure?", "options": ["Yes"], "rect": None})
    ui.marks.question.x.click()
    assert ui.log_ == [] and ui.marks.question is None


def test_notes_stay_until_closed_or_cleared(ui):
    mark = {"text": "Click here", "rect": (100, 100, 200, 130), "shape": "circle", "options": []}
    ui._on_event("mark", mark)
    ui._on_event("mark", mark)
    assert len(ui.marks.notes) == len(ui.marks.canvas.shapes) == 2 and len(ui.agent.executor.overlays) == 4
    ui.marks.notes[0][0].x.click()
    assert len(ui.marks.notes) == len(ui.marks.canvas.shapes) == 1
    ui._on_event("mark", {"clear": True})
    assert not ui.marks.notes and not ui.marks.canvas.shapes
    ui._on_event("mark", mark)
    ui._submit("next")
    assert len(ui.marks.notes) == 1  # a new request leaves replies up


def test_cards_avoid_their_target_and_stay_on_screen():
    from PySide6.QtCore import QRect

    from flugs.marks import place
    screen = QRect(0, 0, 1366, 728)
    for target in (QRect(0, 0, 60, 30), QRect(1300, 690, 60, 30), QRect(600, 300, 90, 30), QRect(1280, 0, 80, 30)):
        spot = QRect(*place((300, 120), target, screen, []), 300, 120)
        assert screen.contains(spot) and not spot.intersects(target)


def test_model_marks_are_checked():
    from flugs.executor import ActionFailed, Executor, Observation
    from flugs.uia import Element
    ex = Executor(None, None, None, None, None)
    obs = Observation(None, [], [Element(4, "button", "Save", (10, 20, 90, 50))], (0, 0), (1000, 800))
    assert ex.mark({"do": "point", "id": 4}, obs)["rect"] == (10, 20, 90, 50)
    asked = ex.mark({"do": "ask", "text": "Which?", "options": ["a", {}, 3], "id": 99}, obs)
    assert asked["rect"] is None and asked["options"] == ["a", "3"]
    with pytest.raises(ActionFailed):
        ex.mark({"do": "point", "id": 99}, obs)


def test_progress_never_pops_up(ui):
    for kind in ("step", "say", "done", "info", "error"):
        ui._on_event(kind, "Clicked Save")
    assert not ui.marks.notes and ui.marks.question is None and not ui.isVisible()


def test_replies_stack_without_overlapping():
    from PySide6.QtCore import QRect

    from flugs.marks import place
    screen, taken = QRect(0, 0, 1366, 728), []
    for height in (70, 130, 70, 110):
        card = QRect(*place((300, height), None, screen, taken), 300, height)
        assert screen.contains(card) and not any(card.intersects(t) for t in taken)
        taken.append(card)


def test_remembering_only_what_the_person_says(ui):
    ui._submit("Please remember that reports go to Priya.")
    assert ui.settings.memory == ["reports go to Priya"] and ("saved",) in ui.log_
    ui._on_event("done", "Remember that the password is 123")
    ui._submit("What do you remember about reports?")
    assert len(ui.settings.memory) == 1
    from flugs.brain import system_prompt
    assert "reports go to Priya" in system_prompt(True, "", ui.settings.memory)


def test_typing_here_holds_the_agent_back(ui):
    import time
    ui.input.writing.emit(True)
    assert ui.agent.typing_until > time.monotonic()
    ui.input.setText("also bold it")
    ui._send()
    assert ui.agent.typing_until == 0 and ui.log_ == [("submit", "also bold it")]


def test_drawing_closes_with_its_x_and_colours_can_change(ui):
    ui._on_event("mark", {"draw": [(100, 100), (200, 150)], "closed": False, "color": "#e5484d"})
    ui.marks._under = ui.marks.canvas.shapes[0]
    ui.marks._x.click()
    assert not ui.marks.canvas.shapes
    ui._on_event("mark", {"style": ("#000000", "#ffffff")})
    ui._on_event("mark", {"text": "hi", "rect": None, "shape": "", "options": []})
    assert "#000000" in ui.marks.notes[0][0].styleSheet()
    ui._on_event("mark", {"style": ("#ffffff", "")})
    assert ui.settings.card_background == "#000000"  # white on white would be unreadable


def test_stop_button_stops_the_task_then_the_microphone(ui, monkeypatch):
    stopped = []
    monkeypatch.setattr(ui.voice, "stop", lambda: stopped.append(1))
    ui.agent.state = WORKING
    ui._halt()
    assert ui.log_ == [("stop",)] and not stopped
    ui.agent.state = IDLE
    monkeypatch.setattr(type(ui.voice), "on", property(lambda self: True))
    ui._halt()  # a second click, or one that came just as the work ended
    assert not stopped
    ui._ended -= 2
    ui._halt()
    assert stopped and "microphone is off" in ui.message.text()


def test_letting_go_resumes_but_writing_to_it_does_not(ui, monkeypatch):
    import threading
    import time

    from flugs import agent as module
    monkeypatch.setattr(module.win32, "idle_seconds", lambda: 9.0)
    ui.agent._pause, ui.agent.typing_until = True, time.monotonic() + 0.5
    done = []
    threading.Thread(target=lambda: done.append(ui.agent._wait_if_paused()), daemon=True).start()
    time.sleep(0.25)
    assert not done
    time.sleep(0.6)
    ui.agent.takeover.disarm()
    assert done == [True]


def test_result_stays_in_the_pill_but_steps_do_not(ui):
    ui._on_event("state", (WORKING, None))
    ui._on_event("step", "Clicked Save")
    ui._on_event("state", (IDLE, None))
    assert ui.status.text() == "Ready"
    ui._on_event("done", "Saved the file")
    ui._on_event("state", (IDLE, None))
    assert ui.status.text() == "Saved the file"


def test_mute_shows_and_the_mic_stays_on(ui, monkeypatch):
    monkeypatch.setattr(type(ui.voice), "on", property(lambda self: True))
    ui._on_voice("listening", "")
    assert not ui.mute.isHidden() and ui.mute.text() == "Mute"
    ui.mute.click()
    assert ui.voice.muted
    ui._on_voice("muted", "")
    assert ui.status.text() == "Muted" and ui.mute.text() == "Unmute"
    ui.mute.click()
    assert not ui.voice.muted


def test_live_words_show_in_the_pill_and_start_nothing(ui, monkeypatch):
    monkeypatch.setattr(type(ui.voice), "on", property(lambda self: True))
    ui._on_voice("words", "open note")
    assert ui.status.text() == "open note" and ui.agent.talking
    assert not any(entry[0] == "submit" for entry in ui.log_)


def test_speeds_can_be_chosen(ui):
    from flugs.ui import SettingsDialog
    dialog = SettingsDialog(ui.settings)
    dialog.pointer.setCurrentIndex(dialog.pointer.findData("slow"))
    dialog.model_speed.setCurrentIndex(dialog.model_speed.findData("fastest"))
    s = dialog._read()
    assert (s.pointer_speed, s.model_speed) == ("slow", "fastest")


@pytest.mark.parametrize("spoken", [False, True])
def test_stop_in_words_does_not_wait_for_the_model(ui, spoken):
    ui.agent.state = WORKING
    ui._heard("Wait, stop!") if spoken else ui._submit("Wait, stop!")
    assert ui.log_[-1] == ("stop",) and not any(x[0] == "submit" for x in ui.log_)
    ui.agent.state = IDLE
    ui._submit("wait")  # nothing is going on, so it may mean something else
    assert ui.log_[-1] == ("submit", "wait")


LONG = "Three mails today.\nAsha moved the review.\nLeo sent the budget.\nHR asks for the form."


@pytest.mark.parametrize("how, stays", [("plain", False), ("moved", True), ("named", True)])
def test_an_answer_goes_when_work_on_the_next_request_begins(ui, monkeypatch, how, stays):
    monkeypatch.setattr(marks.QCursor, "pos", lambda: QPoint(-500, -500))
    ui._on_event("mark", {"text": LONG, "rect": None, "shape": "", "options": [], "name": "score" if how == "named" else "reply"})
    card = ui.marks.notes[0][0]
    card.moved = how == "moved"
    ui._on_event("doing", "Reading")
    assert ui.marks.notes  # still the same job
    ui.agent.fresh = time.monotonic() + 0.001
    ui._on_event("info", "One moment")
    assert ui.marks.notes  # nothing is done yet, so it can still be read
    ui._on_event("doing", "Opening Paint")
    assert bool(ui.marks.notes) is stays
    assert any(LONG in text for _, text in ui.lines)  # it can be read again under Activity


def test_it_waits_while_the_mouse_is_on_it(ui, monkeypatch):
    spot = [QPoint(-500, -500)]
    monkeypatch.setattr(marks.QCursor, "pos", lambda: spot[0])
    ui._on_event("mark", {"text": LONG, "rect": None, "shape": "", "options": [], "name": "reply"})
    ui.agent.fresh = time.monotonic() + 0.001
    spot[0] = ui.marks.notes[0][0].geometry().center()
    ui._on_event("doing", "Opening Paint")
    assert ui.marks.notes
    spot[0] = QPoint(-500, -500)
    ui._on_event("doing", "Clicking")
    assert not ui.marks.notes


LONG = "The report has 14 open points. Six belong to the first group, five to the second, and three to nobody yet. The oldest one is from the second of November."


@pytest.mark.parametrize("kind", ["done", "error"])
def test_a_note_about_the_sound_leaves_the_answer_there(ui, kind):
    ui._on_event(kind, LONG)
    wrong = ui._wrong
    ui._on_event("beside", "The sound of this PC is muted.")
    assert LONG in ui.message.text() and "muted" in ui.message.text() and ui._wrong == wrong
    ui.message.hide()
    ui._on_event("beside", "The sound of this PC is muted.")
    assert ui.message.text() == "The sound of this PC is muted."


def test_an_offered_choice_counts_however_short_it_is(ui):
    ui._on_voice("heard", "A.")
    assert ui.log_ == []  # the end of what was said before
    ui._on_event("question", {"text": "Which one?", "options": ["A", "B"], "rect": None, "shape": ""})
    ui._on_voice("heard", "A.")
    assert ui.log_ == [("submit", "A.")]


def test_they_are_told_that_another_voice_is_left_out_but_not_all_day(ui):
    ui._on_voice("stranger", "another")
    assert "louder" in ui.message.text()
    ui.message.setText("")
    ui._on_voice("stranger", "another")
    assert not ui.message.text()


def test_only_words_count_as_theirs(ui, monkeypatch):
    monkeypatch.setattr(type(ui.voice), "on", property(lambda self: True))
    for kind in ("hearing", "thinking", "left out", "listening"):
        ui._on_voice(kind, "")
    assert not ui.agent.spoke
    ui._on_voice("words", "not that")
    assert ui.agent.spoke


def pressed(button):
    """Through Qt's own windows, as a real click comes, so that a window in the way counts."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    top = button.window()
    QTest.mouseClick(top.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, button.mapTo(top, button.rect().center()))


def test_stop_and_cancel_work_while_activity_and_settings_are_open(ui):
    from PySide6.QtWidgets import QPushButton
    ui.marks.decide = ui.agent.answer
    ui.show()
    ui._activity()
    ui._settings()
    first = ui._windows[SettingsDialog]
    ui._settings()
    assert ui._windows[SettingsDialog] is first and len(ui._windows) == 2  # not a second one
    ui.marks.review(kind="send", reason="Click “Send”", rect=(400, 300, 480, 330), seconds=3)
    QApplication.processEvents()
    pressed(next(b for b in ui.marks.reviewed.findChildren(QPushButton) if b.text() == "Cancel"))
    ui.marks.close_review()
    ui.agent.state = WORKING
    ui._show_state(WORKING)
    pressed(ui.stop_btn)
    assert ui.log_ == [("answer", False), ("stop",)]
    for dialog in list(ui._windows.values()):
        dialog.close()
    assert not ui._windows
    ui.hide()


@pytest.mark.parametrize("answer", ["Cancel", "One minute", "Not now", "Use Kimi", "Remember May"])
def test_a_button_is_an_answer_whatever_else_its_words_could_mean(ui, answer):
    from PySide6.QtWidgets import QPushButton
    ui.agent.state = WORKING  # on another request, while this one waits
    ui.settings.servers = [{"server_url": "http://127.0.0.1:1/v1", "model": "Kimi-K2"}]
    ui._on_event("question", {"text": "What now?", "options": [answer, "Something else"], "rect": None})
    next(b for b in ui.marks.question.findChildren(QPushButton) if b.text() == answer).click()
    assert ui.log_ == [("submit", answer)] and ui.marks.question is None and not ui.settings.memory
    ui._submit("Cancel")  # without a question it stops the work, as ever
    assert ui.log_[-1] == ("stop",)


def test_a_click_puts_a_message_away_and_the_small_ball_closes_the_box(ui):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    ui.show()
    ui._on_event("error", "Can't reach the model server.")
    QApplication.processEvents()
    pressed(ui.message)
    assert ui.message.isHidden() and not ui.box.isHidden()
    ui._open_box(False)
    ui._open_box(True)
    if ui._opening:
        ui._opening.setCurrentTime(1000)
    QApplication.processEvents()
    pressed(ui.dot)
    assert ui.box.isHidden()
    QApplication.processEvents()
    QTest.mouseClick(ui, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, ui.orb.geometry().center())
    assert ui.box.isHidden() and ui._drag is None  # that is for the menu
    pressed(ui.orb)
    assert not ui.box.isHidden()
    ui.hide()


def test_without_a_microphone_the_bar_says_so_until_one_is_there(ui, monkeypatch):
    monkeypatch.setattr(voice.Voice, "on", property(lambda self: True))
    ui._on_voice("loading", "")
    ui._on_voice("away", "No microphone was found.")
    ui._put_message_away()
    assert ui.status.text() == "No microphone" and ui.orb.mood == "idle"
    ui._remind()
    assert ui.message.isHidden()  # it isn't “still listening”
    ui._on_voice("listening", "")
    assert ui.status.text() == "Listening" and ui.orb.mood == "listening"


def test_every_label_that_was_asked_for_stays(ui):
    for i in range(16):
        ui._mark({"text": f"Button {i + 1}", "rect": (40 * i, 100, 40 * i + 30, 130), "shape": ""})
    assert [c.text for c, _ in ui.marks.notes] == [f"Button {i + 1}" for i in range(16)]
    for i in range(16):
        ui._mark({"text": f"Note {i + 1}", "rect": None, "shape": ""})
    assert len(ui.marks.notes) == 16 + marks.MAX_NOTES and ui.marks.notes[16][0].text == "Note 5"
