"""The real listener and the real window together, with a speech model that needs a moment, as the real one does. Each part can be right by itself while
the bar says “Listening” with the microphone off."""
import threading
import time
import types

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from flugs import address, mic, voice
from flugs.agent import CONFIRM, IDLE, REVIEW, WORKING
from tests.test_window import ui  # noqa: F401

TONE = (0.3 * np.sin(2 * np.pi * 250 * np.arange(voice.BLOCK) / voice.RATE)).astype(np.float32)
QUIET = np.zeros(voice.BLOCK, np.float32)


class Mic:
    name, slow, gone = "earphones", 0.0, False
    all: list = []

    def __init__(self, hear, *_):
        self.hear, self.on = hear, False
        Mic.all.append(self)

    def open(self):
        if Mic.gone:
            raise mic.NoMicrophone("There is no microphone.")
        self.on = True

    def works(self): ...

    def rest(self):
        self.on = False

    def wake(self):
        self.on = True

    def close(self):
        self.on = False
        time.sleep(Mic.slow)


class Speakers:
    microphone, silenced = "earphones", False

    def __init__(self):
        self.running = False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def said(self, *a):
        return False


class Model:
    def __init__(self):
        self.text, self.takes, self.fails = "open the calendar", 0.05, 0

    def follow(self, audio, known=None, live=False):
        time.sleep(self.takes)
        if self.fails and not live:
            self.fails -= 1
            raise RuntimeError("bad allocation")
        return voice.Heard([voice.Word((w, 0.1 + 0.2 * i)) for i, w in enumerate(self.text.split())], len(audio) / voice.RATE)


class Desk:
    def __init__(self, ui):  # noqa: F811
        self.ui, self.model, self.kinds = ui, Model(), []
        ui.voice._speakers, ui.voice._transcriber = Speakers(), self.model
        was = ui._on_voice
        ui.voice_in.disconnect()
        ui.voice_in.connect(lambda k, t: (self.kinds.append(k), was(k, t)))
        ui.settings.server_url = "http://x"

    def until(self, check, seconds=4.0):
        end, sound = time.monotonic() + seconds, time.monotonic()
        while not check() and time.monotonic() < end:
            if Mic.all and Mic.all[-1].on and time.monotonic() > sound:  # a real one never stops, also when nobody speaks
                Mic.all[-1].hear(QUIET)
                sound += voice.BLOCK / voice.RATE
            QApplication.processEvents()
            time.sleep(0.003)
        QApplication.processEvents()
        return check()

    def on(self):
        self.ui.voice.start()
        assert self.until(lambda: self.ui._hearing == "listening")
        return self

    def play(self, *blocks, pace=0.0):
        for b in blocks:
            if Mic.all[-1].on:
                Mic.all[-1].hear(b)
            time.sleep(pace)
            QApplication.processEvents()

    def say(self, text, speech=10, pause=12):
        self.model.text = text
        self.play(*[TONE] * speech, *[QUIET] * pause)

    @property
    def asked(self):
        return [x[1] for x in self.ui.log_ if x[0] == "submit"]


@pytest.fixture
def desk(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mic, "Microphone", Mic)
    monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda b: bool(np.abs(b).max() > 0.1))
    for name in ("read_ahead", "warm", "guess", "forget_guess"):
        monkeypatch.setattr(ui.agent, name, lambda *a: None)  # nothing here looks at the real screen
    monkeypatch.setattr(Mic, "slow", 0.0), monkeypatch.setattr(Mic, "gone", False)
    d = Desk(ui)
    yield d
    ui.voice.stop()
    d.until(lambda: not ui._hearing, 2)


def test_muted_right_after_a_phrase_stays_muted_on_the_screen(desk):
    desk.on().model.takes = 0.3
    desk.say("open the calendar")
    assert desk.until(lambda: "thinking" in desk.kinds)
    desk.ui.voice.muted = True
    assert desk.until(lambda: desk.asked == ["open the calendar"])  # it was said before
    desk.until(lambda: False, 0.4)
    assert desk.ui._hearing == "muted" and not Mic.all[-1].on
    desk.ui.voice.muted = False
    assert desk.until(lambda: desk.ui._hearing == "listening") and Mic.all[-1].on


def test_muted_in_the_middle_of_a_phrase_nothing_of_it_counts(desk):
    desk.on().model.takes = 0.2
    desk.play(*[TONE] * 12, pace=0.02)
    assert desk.until(lambda: desk.ui.agent.talking)
    desk.ui.voice.muted = True
    desk.until(lambda: False, 0.6)
    assert desk.ui._hearing == "muted" and not desk.ui.agent.talking and not desk.ui._words
    desk.ui.voice.muted = False
    desk.until(lambda: desk.ui._hearing == "listening")
    desk.play(*[QUIET] * 12)
    desk.until(lambda: False, 0.3)
    assert desk.asked == []


def test_off_and_quickly_on_again_goes_on_listening(desk, monkeypatch):
    desk.on()
    monkeypatch.setattr(Mic, "slow", 0.3)
    desk.ui.voice.stop()
    desk.until(lambda: False, 0.05)
    desk.ui.voice.start()
    desk.until(lambda: False, 0.8)
    assert desk.ui._hearing == "listening" and desk.ui.voice.on and desk.ui.voice._speakers.running
    desk.say("open the calendar")
    assert desk.until(lambda: desk.asked == ["open the calendar"])


def test_earphones_may_stay_away_as_long_as_they_like(desk, monkeypatch):
    monkeypatch.setattr(voice, "RETRY", 0.1)
    desk.on()
    Mic.gone = True
    desk.ui.voice._speakers.microphone = "none"
    desk.play(QUIET)
    assert desk.until(lambda: "away" in desk.kinds, 6)
    desk.until(lambda: False, 1.2)
    assert desk.kinds.count("away") == 1 and desk.ui.voice.on
    Mic.gone = False
    assert desk.until(lambda: desk.ui._hearing == "listening", 5)
    desk.say("open the calendar")
    assert desk.until(lambda: desk.asked == ["open the calendar"])


def test_one_error_costs_nothing_and_a_lasting_one_is_said_and_forgotten(desk):
    desk.on().model.fails = 1
    desk.say("open the calendar")
    assert desk.until(lambda: desk.asked == ["open the calendar"]) and "error" not in desk.kinds  # the whole phrase was tried once more
    desk.model.fails = 9
    desk.say("open the calendar")
    assert desk.until(lambda: "error" in desk.kinds) and desk.until(lambda: desk.ui._hearing == "listening")
    desk.model.fails, desk.ui.agent.state = 0, WORKING
    desk.say("Stop.")
    assert desk.until(lambda: ("stop",) in desk.ui.log_)


@pytest.mark.parametrize("moment", ["before it is wanted", "after it is wanted"])
def test_an_error_just_as_the_phrase_ends_is_tried_again_once(desk, monkeypatch, moment):
    """The phrase ends while it is being understood, and that fails: right before the other side hears of it, or right after."""
    desk.on()
    fail, decide, tries, wanted = voice.Job.fail, voice.Job.decide, [], threading.Event()

    def follow(audio, known=None, live=False):
        if live:
            return voice.Heard([], 0)
        tries.append(1)
        if len(tries) == 1:
            if moment == "after it is wanted":
                wanted.wait(5)
            raise RuntimeError("bad allocation")
        return voice.Heard([voice.Word((w, 0.1 + 0.2 * i)) for i, w in enumerate("open the calendar".split())], len(audio) / voice.RATE)

    def decided(job, keep):
        failed = decide(job, keep)
        if keep:
            wanted.set()
            time.sleep(0.05)
        return failed

    def failing(job):
        out = fail(job)
        if moment == "before it is wanted":
            wanted.wait(5)  # the listening side decides exactly between the failure and what follows from it
        return out
    monkeypatch.setattr(desk.model, "follow", follow)
    monkeypatch.setattr(voice.Job, "decide", decided)
    monkeypatch.setattr(voice.Job, "fail", failing)
    desk.say("open the calendar")
    assert desk.until(lambda: desk.asked == ["open the calendar"]) and "error" not in desk.kinds and len(tries) == 2
    end = time.monotonic() + 0.3
    assert not desk.until(lambda: len(desk.asked) > 1 or time.monotonic() > end) or len(desk.asked) == 1


def test_an_error_while_a_voice_is_learnt_does_not_end_the_hearing(desk, monkeypatch):
    near, real = [], voice.Closest.words

    def words(self, known, audio, learn=False, quick=False):
        if learn:
            near.append(1)
            raise MemoryError("bad allocation")
        return real(self, known, audio, learn, quick)
    monkeypatch.setattr(voice.Closest, "words", words)
    desk.on()
    for i, text in enumerate(("open the calendar", "open the budget"), 1):
        desk.say(text)
        assert desk.until(lambda: len(desk.asked) == i) and desk.until(lambda: desk.ui._hearing == "listening")
    assert len(near) == 2


@pytest.mark.parametrize("takes", [0.05, 0.5])
def test_the_pause_after_an_unfinished_word_is_as_long_on_a_slow_pc(desk, takes):
    desk.on().model.takes = takes
    desk.model.text = "send it to"
    desk.play(*[TONE] * 10, pace=0.01)
    desk.play(*[QUIET] * 10, pace=voice.BLOCK / voice.RATE)  # 0.6 s of thinking
    desk.model.text = "send it to Priya"
    desk.play(*[TONE] * 8, pace=0.01)
    desk.play(*[QUIET] * 14)
    assert desk.until(lambda: desk.asked) and desk.asked == ["send it to Priya"]


def test_muted_in_windows_is_shown_until_it_is_over(desk):
    desk.on().ui.voice._speakers.silenced = True
    desk.play(QUIET, QUIET)
    assert desk.until(lambda: desk.ui._hearing == "silenced")
    desk.ui._news = ""
    desk.ui._show_pill()
    assert "muted in Windows" in desk.ui.status.toolTip()
    desk.until(lambda: False, 0.2)
    assert desk.ui._hearing == "silenced"
    desk.ui.voice._speakers.silenced = False
    desk.play(QUIET, QUIET)
    assert desk.until(lambda: desk.ui._hearing == "listening")


def test_a_video_does_not_hold_the_card_up(desk):
    desk.on().ui.voice._speakers.said = lambda *a: True
    desk.ui.agent.state = REVIEW
    desk.play(*[TONE] * 12, pace=0.02)
    assert desk.until(lambda: "played" in desk.kinds) and desk.until(lambda: not desk.ui.agent.talking, 1)


def test_the_card_waits_while_the_words_are_worked_out(desk):
    desk.on().model.takes = 0.4
    desk.ui.agent.state = REVIEW
    desk.play(*[TONE] * 10)
    assert desk.until(lambda: desk.ui.agent.talking)
    desk.model.text = "No."
    held = []
    desk.until(lambda: held.append(desk.ui.agent.talking) or ("answer", False) in desk.ui.log_)
    assert ("answer", False) in desk.ui.log_ and len(held) > 9 and all(held[:-2])  # until the answer was in


# ------------------------------------------------------- the same words mean the same, said or typed

SEND = "Click “Send” in “Mail”"


@pytest.fixture(params=["said", "typed"])
def tell(ui, request):  # noqa: F811
    def tell(text, state=None, reason=SEND, go="Send now"):
        ui.log_.clear()
        if state:
            ui.agent.state, ui.agent.reviewing, ui.marks.go = state, reason, go
        if request.param == "said":
            ui._heard(text)
        else:
            ui.input.setText(text)
            ui._send()
        return [x for x in ui.log_ if x[0] in ("submit", "stop", "answer")]
    return tell


@pytest.mark.parametrize("text", ["Yes.", "Yes", "Send now", "Send it.", "Yes, send it now", "Okay.", "All right.", "Click send"])
def test_yes_to_the_card(tell, text):
    assert tell(text, REVIEW) == [("answer", True)]


@pytest.mark.parametrize("go, text, yes", [("Delete now", "Delete it", True), ("Delete now", "Delete now.", True), ("Shut down now", "Yes, shut down", True), ("Go ahead", "Go ahead", True),
                                           ("Delete now", "Pay now", False), ("Delete now", "Don't delete it", False), ("Delete now", "Delete the other one", False)])
def test_what_is_on_the_button_means_yes(tell, go, text, yes):
    assert (tell(text, REVIEW, "Click “X” in “Files”", go) == [("answer", True)]) is yes


@pytest.mark.parametrize("state", [REVIEW, CONFIRM])
@pytest.mark.parametrize("text", ["No.", "Cancel.", "Cancel it", "Not yet.", "Don't.", "Don't send it.", "No, cancel that"])
def test_cancel_is_the_same_as_its_button(tell, text, state):
    assert tell(text, state) == [("answer", False)]


@pytest.mark.parametrize("state", [REVIEW, CONFIRM, WORKING])
@pytest.mark.parametrize("text", ["Stop.", "Wait!", "Hold on", "No, stop."])
def test_stop_ends_the_job(tell, text, state):
    assert tell(text, state) == [("stop",)]


@pytest.mark.parametrize("state", [REVIEW, CONFIRM])
def test_a_change_gets_through_while_a_card_is_up(tell, state):
    for text in ("No, make it Friday.", "Also book room four."):
        assert tell(text, state) == [("submit", text)]


def test_an_offered_answer_is_an_answer_whatever_it_sounds_like(ui, tell):  # noqa: F811
    for state in (WORKING, IDLE):
        ui._on_event("question", {"text": "How long should it be?", "options": ["One minute", "Cancel"], "rect": None})
        assert tell("One minute.", state) == [("submit", "One minute.")]
        ui._on_event("question", {"text": "How long should it be?", "options": ["One minute", "Cancel"], "rect": None})
        assert tell("Cancel", state) == [("submit", "Cancel")]


def test_thinking_about_a_question_keeps_it_open(ui, tell):  # noqa: F811
    ui._on_event("question", {"text": "To whom?", "options": ["Priya", "Rahul"], "rect": None})
    for text in ("One moment.", "Hold on, let me think", "Um, wait a second"):
        assert tell(text, IDLE) == [] and ui.marks.question
    assert tell("Never mind", IDLE) == [("submit", "Never mind")]


@pytest.mark.parametrize("text", ["Wait, wait.", "No.", "That's fine.", "Stop.", "Stop, stop!", "Okay, thanks.", "Never mind."])
def test_after_a_stop_these_only_confirm_it(ui, tell, text):  # noqa: F811
    ui.agent._halted = time.monotonic() - 1
    assert tell(text, IDLE) == []


@pytest.mark.parametrize("text", ["Continue.", "The other one", "Make it Friday", "Open the calendar", "No, the blue one"])
def test_after_a_stop_other_words_still_count(ui, tell, text):  # noqa: F811
    ui.agent._halted = time.monotonic() - 1
    assert tell(text, IDLE) == [("submit", text)]


def test_stop_in_the_same_breath_as_half_a_sentence(ui, tell):  # noqa: F811
    assert tell("Send it to… Stop.", WORKING) == [("stop",)] and tell("Send it to. No, wait!", IDLE) == []
    for text in ("Press play, then stop.", "Tell her to stop.", "Open the page and wait"):
        assert tell(text, WORKING) == [("submit", text)]


def test_what_only_looks_like_a_command_to_flugs_goes_to_the_model(ui, tell):  # noqa: F811
    assert tell("Clear the rules", IDLE) == [("submit", "Clear the rules")]
    assert tell("Remember to call Priya at five", IDLE) == [("submit", "Remember to call Priya at five")] and not ui.settings.memory
    tell("Remember that Priya sits on floor two", IDLE)
    assert ui.settings.memory == ["Priya sits on floor two"]
    ui.agent.rules = ["From now on use the metric system"]
    assert tell("Forget that rule", IDLE) == [] and ui.agent.rules == []


@pytest.mark.parametrize("said, typed", [
    ("Look at amazon.com", "look@amazon.com"), ("Sign in at portal.example.com", "in@portal.example.com"), ("We had lunch at mail.example.in", "lunch@mail.example.in"),
    ("Email vikram at contoso.com", "vikram@contoso.com"), ("Put zoya at corp dot com on copy", "zoya@corp.com"), ("Loop in anne-marie at example.in", "anne-marie@example.in")])
def test_the_model_tells_a_mail_address_from_a_place(said, typed):
    """No list of words can: the words stay as they were said, and the model is told how the address would be typed."""
    assert address.written(said) == said
    assert any(f"“{said.split(' at ')[0].split()[-1]} at " in x and typed in x for x in address.advice(said, True, []))
    assert address.advice(said, False, []) == []  # typed, so it is what they mean


@pytest.mark.parametrize("said, written", [
    ("Send it to m.patel at contoso.com", "Send it to m.patel@contoso.com"), ("Open vikram.k at corp dot com", "Open vikram.k@corp.com"), ("Ask team42 at example.in", "Ask team42@example.in"),
    ("Meet me at 5", None), ("I work at Contoso", None)])
def test_a_name_that_can_only_be_an_address_is_written_as_one(said, written):
    assert address.written(said) == (written or said)


# ------------------------------------------------------- the complete app, with a made-up PC and model server

@pytest.fixture
def start(monkeypatch, tmp_path):
    from tests.whole_app import running
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def test_a_stopped_job_stays_stopped_until_it_is_asked_for(start):
    from tests.test_any_order import programs
    from tests.whole_app import act
    desk = start(programs(), lambda messages: act({"do": "wait", "seconds": 5}, {"do": "look"}))
    desk.say("Write the report and send it to Asha")
    desk.until(lambda: desk.server.asked)
    desk.rest(0.3)
    desk.say("Wait."), desk.finish()
    asked = len(desk.server.asked)
    for text in ("Wait, wait.", "No.", "Okay, that's fine."):
        desk.say(text)
        desk.rest(0.4)
        assert len(desk.server.asked) == asked and desk.agent.state == IDLE, text
    desk.say("Continue")
    desk.until(lambda: len(desk.server.asked) > asked)
    assert any("went on with the job" in h for h in desk.agent.history) or desk.agent._resumed
    desk.ui._halt(), desk.finish()


def test_cancel_leaves_out_one_step_and_the_rest_goes_on(start):
    import re

    from tests.test_any_order import programs
    from tests.whole_app import act, words_of

    def model(messages):
        seen = words_of(messages)
        n = lambda what: int(re.findall(rf"^(\d+) {what}", seen, re.M)[-1])  # noqa: E731
        if "Front window: Notes" not in seen:
            return act({"do": "switch", "window": int(re.search(r"(\d+)\. Notes", seen)[1])}, {"do": "look"})
        if "did NOT allow" in seen or "said no" in seen or "NOT done" in seen or "cancel" in seen.lower():
            return act({"do": "done", "text": "I left that one."})
        return act({"do": "click", "id": n("edit 'Message'")}, {"do": "type", "text": "hello"}, {"do": "click", "id": n("button 'Send'")}, {"do": "look"})
    desk = start(programs(), model, review_seconds=1.5, second_look=False)
    desk.type("write hello and send it")
    desk.until(lambda: desk.agent.state == REVIEW)
    desk.say("Cancel.")
    desk.finish()
    assert "I left that one." in desk.told("done") and not any("stopped the task" in h for h in desk.agent.history)


def test_continue_goes_back_to_the_job_that_was_waiting_and_says_which(start):
    """They were asked something, wanted another thing first, and that is finished. “Continue” means the first one."""
    from tests.test_any_order import programs
    from tests.whole_app import act, words_of
    prompts = []

    def model(messages):
        prompts.append(words_of(messages))
        if len(prompts) == 1:
            return act({"do": "ask", "text": "Please sign in on the ticket page. I'll go on after that."})
        if len(prompts) == 2:
            return act({"do": "done", "text": "The first error is E3118."})
        return act({"do": "done", "text": "The ticket is moved."})
    desk = start(programs(), model, second_look=False, check_work=False)
    desk.say("Move ticket PAY-412 to in review"), desk.finish()
    desk.say("Tell me the first error in the log file"), desk.finish()
    assert any("PAY-412" in str(x) and "continue" in str(x) for x in desk.told("info"))
    desk.say("Continue"), desk.finish()
    assert "job that was left before: “Move ticket PAY-412 to in review”" in prompts[-1]
    assert [x[0] for x in desk.agent.plan.requests.items] == ["Move ticket PAY-412 to in review"] and desk.told("done")[-1] == "The ticket is moved."


def test_two_jobs_set_aside_in_a_row_are_both_kept(start):
    from tests.test_any_order import programs
    from tests.whole_app import act
    replies = [{"do": "ask", "text": "Please sign in on the ticket page. I'll go on after that."}, {"do": "ask", "text": "Please sign in on the dashboard. I'll go on after that."},
               {"do": "done", "text": "Leo knows."}, {"do": "done", "text": "The build time is in."}, {"do": "done", "text": "The ticket is moved."}]
    desk = start(programs(), lambda messages: act(replies.pop(0)), second_look=False, check_work=False)
    for text in ("Move ticket PAY-412 to in review", "Put the build time from the dashboard into the sheet", "Reply to Leo that the review is on Friday"):
        desk.say(text), desk.finish()
    desk.say("Continue"), desk.finish()  # the newest of them first
    assert [x[0] for x in desk.agent.plan.requests.items] == ["Put the build time from the dashboard into the sheet"]
    assert any("Move ticket PAY-412 to in review" in str(text) and "still waiting" in str(text) for _, text in desk.ui.lines)
    desk.say("Continue"), desk.finish()
    assert [x[0] for x in desk.agent.plan.requests.items] == ["Move ticket PAY-412 to in review"] and not replies
