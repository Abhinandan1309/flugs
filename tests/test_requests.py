"""Several requests at once, across apps: each is kept, finished and answered for by itself."""
import json

import pytest

from flugs.plan import Requests
from tests.test_progress import DONE, LOOK, SAVE, Brain, finals, run, screen  # noqa: F401


def after(*said):
    r = Requests()
    for text in said:
        r.hear(text)
    return [t for t, _ in r.items]


@pytest.mark.parametrize("said, count", [
    (["email Asha the report", "book room 4 for Friday", "what's the weather in Pune"], 3),
    (["email Asha the report", "also open the budget in Excel"], 2), (["open Excel", "can you then message Ravi that I'm late"], 2),
    (["open Excel", "after that, close Notepad"], 2), (["open Excel", "one more thing, mute the call"], 2), (["fix the title", "when you're done, post it"], 2),
    (["email Asha the report", "no, make it Friday"], 1), (["email Asha", "about the lunch tomorrow"], 1), (["email Asha", "actually send it to Ravi"], 1),
    (["book a room", "sorry, I meant room 5"], 1), (["book a room", "for ten people"], 1), (["type hello", "and make it bold"], 1),
    (["open the big one", "the blue one"], 1), (["send it to Asha", "use Teams instead"], 1), (["book a room", "wait, not that one"], 1)])
def test_what_is_new_and_what_belongs_to_the_one_before(said, count):
    assert len(after(*said)) == count, after(*said)


def test_a_correction_opens_its_request_again():
    r = Requests()
    r.hear("email Asha the report"), r.hear("book room 4")
    r.finish([2])
    r.hear("no, room 5")
    assert r.open() == [1, 2] and "room 4 … no, room 5" in r.items[1][0]


@pytest.mark.parametrize("question, text, count", [
    ("Please sign in on the ticket page.", "reply to Leah that the review is on Monday", 2), ("Please sign in.", "I signed in", 1),
    ("Please sign in on the ticket page.", "move ticket PAY-421 to in review", 2),
    ("Please sign in.", "tell me the first error in app.log", 2), ("Which Priya do you mean?", "Priya Shah", 1),
    ("Which file should I open, budget 2025 or budget 2026?", "open the budget from this year please", 1),
    ("Should I save the note first?", "no, close it without saving", 1), ("How should I go on?", "try the menu instead of the button", 1),
    ("Which room?", "book the one on the second floor", 1), ("Which room?", "also mute the call that is ringing in Teams", 2),
    ("How should I go on?", "Try another way", 1), ("Which address?", "send it to the one he wrote from last week", 1)])
def test_a_new_request_while_a_question_is_open_is_not_its_answer(question, text, count):
    r = Requests()
    r.hear("move the ticket to done")
    r.hear(text, True, question)
    assert len(r) == count, r.items


@pytest.mark.parametrize("text, question, at", [
    ("no, make it Monday", "", 0), ("no, make it Monday", "Please sign in", 0), ("actually 4 pm", "", 1), ("sorry, room 5", "", 1),
    ("no, make it blue", "", 2), ("no, Monday", "Friday or Monday?", 1), ("make that $300", "", 2), ("no, not that one", "", 2)])
def test_a_correction_finds_the_request_it_fits(text, question, at):
    r = Requests()
    r.hear("reply to Leah that the review is on Friday"), r.hear("book room 4 at 3 pm"), r.hear("draw a red house")
    r.finish([1, 3])
    r.hear(text, bool(question), question)
    assert [i for i, (t, _) in enumerate(r.items) if text in t] == [at] and at + 1 in r.open()


def test_an_answer_never_opens_what_was_finished():
    """Or its message would be sent a second time."""
    r = Requests()
    r.hear("move the ticket to done"), r.hear("tell Leo how many tests failed")
    r.finish([2])
    r.hear("I signed in", True, "Please sign in")
    assert r.open() == [1] and "I signed in" in r.items[0][0]


@pytest.mark.parametrize("which, numbers", [(1, [1]), ("2", [2]), ([1, 3], [1, 3]), ("1 and 2", [1, 2]), ("all", [1, 2, 3]), (9, None), (0, None), (None, None),
                                            (True, None), ({}, None), ("the email", None), ([1, 1], [1])])
def test_which_one_is_meant(which, numbers):
    r = Requests()
    for t in ("open a", "open b", "open c"):
        r.hear(t)
    assert r.meant(which) == numbers


def test_one_request_is_never_listed():
    r = Requests()
    r.hear("open Excel")
    assert r.tell() == [] and r.doubt() == ""


THREE = ["email Asha the report", "book room 4 for Friday", "open the budget in Excel"]


def several(run, brain, asks=THREE, **settings):  # noqa: F811
    """All of them are said before it begins."""
    from flugs.agent import Agent
    real = Agent._take_messages

    def all_at_once(self):
        if len(self._inbox) == 1 and self._inbox[0] == asks[0]:
            self._inbox = list(asks)
        return real(self)
    Agent._take_messages = all_at_once
    try:
        return run(brain, ask=asks[0], **settings)
    finally:
        Agent._take_messages = real


def part(n, text="Done one."):
    return {"do": "done", "for": n, "text": text}


def test_each_is_finished_by_itself_in_one_go(run):  # noqa: F811
    seen = []

    class Watching(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]))
            return super().stream(messages, careful)
    brain = Watching([SAVE, LOOK], [part(1, "Sent."), SAVE, LOOK], [part(2, "Booked."), SAVE, LOOK], [part("3", "Open.")])
    a, said = several(run, brain)
    assert finals(said, "part") == ["Sent.", "Booked."] and finals(said) == ["Open."] and brain.asked == 4 and a.checked == 0
    assert finals(said, "requests") == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert "[ ] 1. email Asha" in seen[0] and "[x] 1. email Asha" in seen[2] and "[ ] 3. open the budget" in seen[2]


def test_everything_done_is_not_believed_while_requests_are_open(run):  # noqa: F811
    brain = Brain([SAVE, LOOK], [DONE], [part(1), SAVE, LOOK], [part(2), SAVE, LOOK], [part(3, "All there.")])
    a, said = several(run, brain)
    told = next(x for x in a.history if x.startswith("CHECK before you finish"))
    assert "2. “book room 4 for Friday”" in told and finals(said) == ["All there."] and finals(said, "part") == ["Done one."] * 2


def test_if_it_insists_the_user_is_told_which(run):  # noqa: F811
    a, said = several(run, Brain([SAVE, LOOK], [DONE]))
    assert finals(said) == ["Finished."] and any("book room 4" in x and "Please check" in x for x in finals(said, "info"))


def test_all_at_once_costs_nothing_extra(run):  # noqa: F811
    brain = Brain([SAVE, LOOK], [{"do": "done", "for": "all", "text": "All three."}])
    a, said = several(run, brain)
    assert brain.asked == 2 and finals(said) == ["All three."] and not finals(said, "info") and a.plan.requests.open() == []


def test_a_part_that_failed_is_looked_at_again(run):  # noqa: F811
    from flugs.executor import ActionFailed
    answers = iter([ActionFailed("greyed out"), "ok", "ok"])
    brain = Brain([SAVE], [part(1)], [SAVE, LOOK], [part(1), LOOK], [{"do": "done", "for": "all", "text": "All."}])
    a, said = several(run, brain, asks=THREE[:2], )
    a2, said2 = run(Brain([SAVE], [DONE], [SAVE, LOOK], [DONE]), result=lambda action: next(answers))
    assert finals(said)[-1] == "All." and any("failed" in x for x in a2.history if x.startswith("CHECK before you finish"))


def test_saying_the_same_part_twice_is_no_progress(run):  # noqa: F811
    from flugs.brain import BrainError
    with pytest.raises(BrainError):
        several(run, Brain([part(1)]))


def test_stopped_in_the_middle_it_goes_on_with_what_is_open(run):  # noqa: F811
    a, _ = run(Brain([DONE]))
    for t in THREE:
        a.plan.requests.hear(t)
    a.plan.requests.finish([1])
    a._asked, a._inbox = False, ["what is the time"]
    a._task(Brain([DONE]))
    a._asked, a._inbox = False, ["continue"]
    seen = []

    class Watching(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]))
            return super().stream(messages, careful)
    a._task(Watching([{"do": "done", "for": "all", "text": "Rest done."}]))
    assert "book room 4" in seen[0] and "continue" not in str(a.plan.requests.items)
    a._inbox = ["open Word"]
    a._task(Brain([DONE]))
    assert len(a.plan.requests) == 1


def test_an_answer_belongs_to_the_request_it_was_asked_for(run):  # noqa: F811
    a, _ = several(run, Brain([{"do": "ask", "text": "Which room?"}]), asks=THREE[:2])
    a._inbox = ["open one with a screen"]
    a._task(Brain([{"do": "done", "for": "all", "text": "Ok."}]))
    assert len(a.plan.requests) == 2 and "with a screen" in a.plan.requests.items[1][0]


@pytest.mark.parametrize("to, text, wrong", [
    ("To: Ravi", "The quarterly budget figures are attached", True), ("To: Asha", "The quarterly budget figures are attached", False),
    ("To: Ravi", "Running late for lunch, start without me", False), ("To: Ravi", "Hello there", False), ("To: Meera", "The quarterly budget figures", False)])
def test_one_persons_message_does_not_go_to_the_other(to, text, wrong):
    r = Requests()
    r.hear("email Asha the quarterly budget figures"), r.hear("message Ravi saying I'm late for lunch")
    assert bool(r.mixed(to, text)) is wrong


def test_the_same_thing_for_both_is_fine():
    r = Requests()
    r.hear("email Asha the quarterly budget figures"), r.hear("send the same to Ravi")
    assert r.mixed("To: Ravi", "The quarterly budget figures are attached") == ""


def test_told_twice_it_hears_what_is_next(run):  # noqa: F811
    brain = Brain([SAVE, LOOK], [part(1), LOOK], [part(1)], [SAVE, LOOK], [part(2)], [part(3, "All there.")])
    a, said = several(run, brain)
    assert finals(said) == ["All there."] and any(x.startswith("ALREADY FINISHED: 1\nGo on with request 2 (“book room 4") for x in a.history)


def test_while_one_is_loading_it_is_pointed_to_another(run):  # noqa: F811
    from flugs.executor import ActionFailed
    answers = iter([ActionFailed("“Load report” is greyed out")] + ["ok"] * 5)
    a, said = several(run, Brain([SAVE], [SAVE, LOOK], [{"do": "done", "for": "all", "text": "All."}]), result=lambda action: next(answers))
    assert any("another open request meanwhile" in x for x in a.history) and finals(said) == ["All."]
    a, _ = run(Brain([SAVE], [SAVE, LOOK], [DONE]), result=lambda action, x=iter([ActionFailed("it is greyed out"), "ok", "ok"]): next(x))
    assert not any("another open request" in x for x in a.history)  # with one request there is nothing else to do


def test_a_part_is_not_held_up_for_the_length_of_the_whole_job(run):  # noqa: F811
    brain = Brain([SAVE] * 9 + [LOOK], [SAVE] * 9 + [LOOK], [part(1), SAVE, LOOK], [part(2), SAVE, LOOK], [part(3, "All there.")], [part(3, "All there.")])
    a, said = several(run, brain)
    assert finals(said, "part") == ["Done one."] * 2 and finals(said) == ["All there."]


@pytest.mark.parametrize("text, about", [
    ("no, make it Friday", 0), ("sorry, Friday", 0), ("the one on Friday", 0), ("make it blue", 1), ("not that one", 1), ("I meant Priya Shah", 1),
    ("actually, open Excel", None), ("no, open the report for Friday", None), ("actually book a room on Friday", None), ("what is the time", None),
    ("and the weather on Friday?", None), ("email Asha on Friday", None), ("no thanks", None)])
def test_a_correction_of_finished_work_says_what_it_is_about(text, about):
    """Listed among others, “no, make it Friday” alone would mean nothing."""
    former, r = ["reply to Priya that the review is on Monday", "draw a red house"], Requests()
    r.hear(text, former=former)
    r.hear("open the budget", former=former)
    assert [t for t, _ in r.items] == [f"{former[about]} (done before) … {text}" if about is not None else text, "open the budget"]


def test_quick_questions_beside_an_unfinished_job_are_not_piled_up(run):  # noqa: F811
    a, _ = run(Brain([DONE]))
    for t in THREE:
        a.plan.requests.hear(t)
    for t in ("what is the time", "open the budget"):
        a._asked, a._inbox = False, [t]
        a._task(Brain([DONE]))
        assert [x for x, _ in a.plan.requests.items] == [t]
    a._asked, a._inbox = False, ["continue"]
    a._task(Brain([{"do": "done", "for": "all", "text": "Rest done."}]))
    assert [x for x, _ in a.plan.requests.items][-3:] == list(THREE)


# ------------------------------------------------ one waits for the user, and the others go on

ROOM = {"do": "ask", "text": "Which room do you want for Friday?"}


def test_while_one_waits_for_an_answer_the_others_go_on(run):  # noqa: F811
    seen = []

    class Watching(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]))
            return super().stream(messages, careful)
    a, said = several(run, Watching([ROOM], [SAVE, LOOK], [part(1, "Sent.")], [ROOM]), asks=THREE[:2])
    assert finals(said, "part") == ["Sent."] and finals(said, "ask") == [ROOM["text"]] * 2  # asked again only once nothing else was left
    assert "book room 4 for Friday (waits for the user's answer)" in seen[1] and "Asha the report (waits" not in seen[1]
    assert any("They haven't answered" in x for x in a.history) and a._asked and a.plan.requests.open() == [2]


def test_the_answer_comes_while_it_is_busy_with_something_else(run):  # noqa: F811
    answer = []

    class Answering(Brain):
        def stream(self, messages, careful=False):
            if self.asked == 1:
                answer.append(1)
                a_ = holder[0]
                a_._inbox.append("the big one")
            return super().stream(messages, careful)
    from flugs.agent import Agent
    holder, real = [], Agent._take_messages

    def noted(self):
        holder[:] = [self]
        return real(self)
    Agent._take_messages = noted
    try:
        a, said = several(run, Answering([ROOM], [SAVE, LOOK], [part(1, "Sent."), SAVE, LOOK], [part(2, "Booked the big one.")]), asks=THREE[:2])
    finally:
        Agent._take_messages = real
    assert any(x.startswith("(That answers your question about request 2") for x in a.history)
    assert len(a.plan.requests) == 2 and "the big one" in a.plan.requests.items[1][0] and not a.plan.requests.waits
    assert finals(said) == ["Booked the big one."] and not a._asked


def test_a_new_wish_is_not_taken_for_the_answer():
    r = Requests()
    r.hear("email Asha the report"), r.hear("book a room for Friday")
    r.waits = (2, "Which room do you want?")
    r.hear("mute the call that is ringing in Teams")
    assert len(r) == 3 and r.waits
    r.hear("room 4")
    assert len(r) == 3 and not r.waits and "room 4" in r.items[1][0]


def test_being_stuck_with_one_does_not_hold_up_the_others(run):  # noqa: F811
    from flugs.executor import ActionFailed
    results = lambda action: ActionFailed("nothing happened") if action.get("id") == 1 else "ok"  # noqa: E731
    other = {"do": "click", "id": 2}
    a, said = several(run, Brain(*[[SAVE]] * 8, [other, LOOK], [part(2, "Booked.")], [{"do": "ask", "text": "How should I go on?"}]), asks=THREE[:2], result=results)
    assert finals(said, "part") == ["Booked."] and finals(said, "ask")[0].startswith("I tried several ways") and len(finals(said, "ask")) == 2
    assert a._asked and a.plan.requests.open() == [1]


@pytest.mark.parametrize("text, which, number", [
    ("The calendar has signed you out. Please type your password", None, 3), ("Which Asha do you mean?", None, 1), ("Shall I go on?", None, 1),
    ("Shall I go on?", 2, 2), ("Which room?", "2", 2), ("Anything", 9, 1)])
def test_which_request_a_question_is_about(text, which, number):
    r = Requests()
    r.hear("email Asha the report"), r.hear("book room 4"), r.hear("and put the review in my calendar for Thursday")
    assert len(r) == 3 and r.concerning(text, which) == number


@pytest.mark.parametrize("text, count", [
    ("and put the quarterly review in my calendar for Thursday at 3 pm", 2), ("and tell Ravi how many of the tests failed", 2), ("and make it bold", 1),
    ("and save it as a PDF in my documents", 1), ("and for Thursday at 3 pm", 1), ("and the other two as well please", 1), ("and send that to Ravi and Leah today", 1)])
def test_and_can_start_something_new(text, count):
    r = Requests()
    r.hear("email Asha the report"), r.hear(text)
    assert len(r) == count, r.items
