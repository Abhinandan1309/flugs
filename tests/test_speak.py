"""Short answers said aloud, without listening to itself."""
import time
import types

import pytest

from flugs import speak
from flugs.agent import IDLE, WORKING
from tests.test_window import ui  # noqa: F401

REAL = speak.Talker.say  # the tests are silent otherwise


@pytest.mark.parametrize("text, said", [
    ("Sent to Asha.", "Sent to Asha."), ("", ""), ("  \n ", ""), ("**Done.** See `x.py`", "Done. See x.py"),
    ("Saved as C:\\Users\\me\\Documents\\Solar.pptx", "Saved as Solar.pptx"), ("It's at https://www.example.com/a/b?c=1 now", "It's at example.com now"),
    ("Three trains:\n- 9:10\n- 10:40", "Three trains: The rest is on the screen."), ("See [the plan](http://x.y/z)", "See the plan"),
    ("One.\nTwo.", "One. Two.")])
def test_what_is_worth_hearing(text, said):
    assert speak.aloud(text) == said


def test_a_long_answer_is_cut_at_a_sentence():
    said = speak.aloud("The build passed. " + "It took nine minutes and used every core. " * 9)
    assert said.startswith("The build passed.") and said.endswith("The rest is on the screen.") and len(said) < 230
    assert len(speak.aloud("word " * 200)) < 230


def test_it_knows_its_own_words_for_a_moment():
    t, now = speak.Talker(), time.monotonic()
    assert not t.mine("room four is booked") and not t.echoing
    note = t.told("Room four is booked for Friday", now - 1)
    assert t.mine("room four is booked") and t.mine("Room for is booked") and t.echoing and t.quiet_for < 0
    assert not t.mine("book room five for Monday instead") and not t.mine("")
    note[1] = now - speak.ECHO - 1
    assert not t.mine("room four") and not t.echoing


def test_an_answer_with_the_same_words_is_told_from_the_echo():
    t, now = speak.Talker(), time.monotonic()
    t.told("Shall I send it now or wait for Rahul?", now - 3, now - 1)
    assert t.mine("wait for Rahul", now - 2) and t.mine("wait for Rahul", now - 2, 0.9)
    assert not t.mine("wait for Rahul", now - 0.5)  # it began after the question had ended
    assert not t.mine("wait for Rahul", now - 2, 0.3)  # and the microphone didn't follow the speakers, as with earphones
    assert not t.mine("yes, wait for Rahul", now - 2)


def hear(ui, text, began=0.0, follows=None, phrase=1, live=False):  # noqa: F811
    """Through the real listener: `text` was said in a second of sound, which began so many seconds ago."""
    import queue
    import threading

    import numpy as np

    from flugs import voice
    v, jobs = ui.voice, queue.Queue()
    v._transcriber = lambda audio: text
    v._speakers = types.SimpleNamespace(said=lambda *a: False, follows=lambda *a: follows, stop=lambda: None)
    job = voice.Job(np.zeros(voice.RATE, np.float32), phrase, live)
    job.ended = time.monotonic() - began + 1 - voice.LEAD
    if not live:
        job.decide(True)
    jobs.put(job), jobs.put(None)
    v._transcribe(jobs, threading.Event())


def test_its_own_voice_starts_nothing(ui):  # noqa: F811
    ui.talker.told("The report was sent to Asha", time.monotonic() - 2)
    for live in (True, False):
        ui._on_voice("hearing", "")
        hear(ui, "The report was sent to Asha", 1.5, live=live)
        assert ui.log_ == [] and not ui.agent.talking and not ui._words


def test_talking_over_it_works_and_stop_always_does(ui, monkeypatch):  # noqa: F811
    hushed = []
    monkeypatch.setattr(ui.talker, "hush", lambda: hushed.append(1))
    note = ui.talker.told("The report was sent to Asha", time.monotonic() - 2)
    hear(ui, "Open the calendar", 1.5)
    assert hushed and ui.log_ == [("submit", "Open the calendar")]
    ui.log_.clear(), hushed.clear()
    ui.agent.state = WORKING
    hear(ui, "Stop.", 1)
    assert ui.log_ == [("stop",)] and hushed
    ui.log_.clear(), hushed.clear()
    ui.agent.state = IDLE
    note[1] = time.monotonic() - 0.4
    hear(ui, "Stop", 0.8)
    assert hushed and ui.log_ == []  # it only had to be quiet


@pytest.mark.parametrize("ask, answer", [("Shall I send it to Priya or Rahul?", "Priya"), ("Shall I send it to Priya now?", "Yes, send it to Priya."), ("Shall I send it now or wait for Rahul?", "Wait for Rahul."),
                                         ("Should it be the 9:10 or the 10:40 train?", "The 10:40 train.")])
@pytest.mark.parametrize("began, follows", [(0.1, None), (1.0, 0.3)])  # just after the question; or during it, with earphones
def test_an_answer_in_the_words_of_the_question_counts(ui, ask, answer, began, follows):  # noqa: F811
    ui.talker.told(ask, time.monotonic() - 3, time.monotonic() - 0.6)
    hear(ui, answer, began, follows)
    assert ui.log_ == [("submit", answer)]


def test_a_choice_said_over_the_question_counts_but_the_question_itself_does_not(ui):  # noqa: F811
    asked = "Shall I send it to Priya or Rahul?"
    ui._on_event("question", {"text": asked, "options": ["Priya", "Rahul"], "rect": None, "shape": ""})
    ui.talker.told(asked, time.monotonic() - 2)  # it is still talking
    hear(ui, asked, 1.8)
    assert ui.log_ == []
    hear(ui, "Priya.", 1)
    assert len(ui.log_) == 1 and "Priya" in str(ui.log_)


def test_an_echo_that_ends_late_is_still_an_echo(ui):  # noqa: F811
    ui.talker.told("The report was sent to Asha", time.monotonic() - 4, time.monotonic() - 1.4)  # the words come after it has finished
    hear(ui, "The report was sent to Asha", 3.5)
    assert ui.log_ == []


def test_a_new_sentence_does_not_bring_the_old_one_back(monkeypatch):
    """Quiet, and at once something new: the old sentence is over."""
    said = []

    class Voice:
        Rate = 0

        def Speak(self, text, flags):  # noqa: N802
            said.append(text)

        def WaitUntilDone(self, ms):  # noqa: N802
            time.sleep(0.03)
            return said[-1] == "Two."
    import comtypes.client
    monkeypatch.setattr(comtypes.client, "CreateObject", lambda *a: Voice())
    t = speak.Talker()
    monkeypatch.setattr(t, "_pick", lambda *a: None), monkeypatch.setattr(t, "say", lambda text: REAL(t, text))
    talking = [False]
    t.waits = lambda: talking[0]

    def until(check):
        end = time.monotonic() + 3
        while not check() and time.monotonic() < end:
            time.sleep(0.01)
        return check()
    t.say("One.")
    assert until(lambda: said == ["One."])
    t.hush(), t.say("Two.")
    assert until(lambda: said == ["One.", "", "Two."]) and until(lambda: not t.saying)
    talking[0] = True  # somebody speaks
    t.say("Three.")
    time.sleep(0.25)
    assert "Three." not in said
    talking[0] = False
    assert until(lambda: said[-1] == "Three.")
    t.hush()


@pytest.mark.parametrize("when, spoken, silent", [("voice", 1, 0), ("always", 2, 0), ("never", 0, 0)])
def test_when_it_answers_aloud(ui, said_aloud, when, spoken, silent):  # noqa: F811
    ui.settings.speak = when
    ui._submit("open Excel", spoken=True)
    ui._on_event("done", "Excel is open.")
    ui._submit("open Word")
    ui._on_event("done", "Word is open.")
    assert len(said_aloud) == spoken


def test_each_finished_request_and_question_is_said(ui, said_aloud):  # noqa: F811
    ui._submit("email Asha and book a room", spoken=True)
    ui._on_event("requests", (0, 2))
    ui.agent.state = WORKING
    ui._show_pill()
    assert "0 of 2 done" in ui.status.toolTip()
    ui._on_event("requests", (1, 2))
    ui._on_event("part", "Sent to Asha.")
    ui._on_event("question", {"text": "Which room?", "options": ["4", "5"], "rect": None, "shape": ""})
    ui._on_event("step", "Clicked “Rooms”")
    ui._on_event("done", "Room 4 is booked.")
    assert said_aloud == ["Sent to Asha.", "Which room?", "Room 4 is booked."]


def test_a_pc_without_voices_is_no_problem(monkeypatch):
    monkeypatch.undo()
    t = speak.Talker()
    t.broken = "no voices"
    t.say("hello")
    t.hush()
    assert not t.saying and t._thread is None


def test_nothing_that_finished_is_missed_by_someone_working_elsewhere(ui, monkeypatch):  # noqa: F811
    told = []
    monkeypatch.setattr(ui, "_call_over", lambda kind, title, text: told.append((title, text)))
    ui._submit("email Asha, then book a room")
    ui._on_event("requests", (0, 2))
    ui._on_event("requests", (1, 2))
    ui._on_event("part", "Sent to Asha.")
    ui._on_event("requests", (2, 2))
    ui._on_event("done", "Room 4 is booked.")
    assert told == [("1 of 2 done", "Sent to Asha."), ("All 2 done", "Sent to Asha.\nRoom 4 is booked.")]
    assert "All 2 done" in ui.status.toolTip()
    told.clear()
    ui._on_event("requests", (0, 1))
    ui._on_event("done", "Excel is open.")
    assert told == [("Done", "Excel is open.")]
