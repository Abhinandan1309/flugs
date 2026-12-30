"""A long job outlives a stop, a restart, a fault inside the app, a slow server and the step limit."""
import json
import time

import pytest

from flugs import unfinished
from flugs.agent import Agent
from flugs.config import Settings
from tests.test_long_jobs import ASK, PLAN, Long, pages
from tests.test_progress import DONE, LOOK, SAVE, Brain, finals, run, screen  # noqa: F401


class Words(Brain):
    """Lists and texts: a text is sent as it is."""
    def stream(self, messages, careful=False):
        self.asked += 1
        self.last = "\n".join(str(m["content"]) for m in messages[1:])
        now = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        yield now if isinstance(now, str) else "\n".join(json.dumps(a) for a in now)


def test_after_a_restart_continue_knows_everything(run):  # noqa: F811
    from flugs.brain import BrainError
    with pytest.raises(BrainError):
        run(Long(60, {30: BrainError("the power went")}), pages(60), ask=ASK)
    assert unfinished.FILE.exists()
    new = Agent(Settings(), lambda *_: None)
    assert new.bring_back() == ASK
    assert new.plan.open() == ["1. Collect", "2. Write", "3. Save"] and "6,150 euros" in new.plan.facts[0]
    a, said = run(Words([DONE]), ask="hello")  # any agent that is ready to run
    assert unfinished.FILE.exists()  # something quick in between doesn't lose it
    b = Agent(Settings(), lambda *_: None)
    b.bring_back()
    a.history, a.plan, a._request, a._job, a._asked, a._inbox = b.history, b.plan, b._request, 0, False, ["continue"]
    a._task(brain := Long(3))
    assert "48213" in a._request and "USER: " + ASK in brain.last and "row 12" in brain.last and "started again here" in brain.last
    assert not unfinished.FILE.exists()  # finished, so nothing is left lying around


def test_a_short_job_leaves_nothing_behind(run):  # noqa: F811
    run(Brain([SAVE, LOOK], [DONE]))
    assert not unfinished.FILE.exists()


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"at": "x"}', '{"at": 1, "request": "a", "steps": [], "facts": [], "asked": [], "history": [], "dropped": [0, []], "waiting": [], "stopped": false}',
                                  '{"at": %d, "request": "a", "steps": [1], "facts": [], "asked": [], "history": [], "dropped": [0, []], "waiting": [], "stopped": false}'])
def test_a_damaged_or_old_file_is_no_trouble(text):
    unfinished.FILE.write_text(text.replace("%d", str(int(time.time()))), "utf-8")
    a = Agent(Settings(), lambda *_: None)
    assert a.bring_back() == "" and not a.plan and not a.history


def test_a_fault_inside_the_app_does_not_end_the_job(run):  # noqa: F811
    brain = Long(8, {4: ValueError("odd"), 6: OSError("odder")})
    a, said = run(brain, pages(8), ask=ASK)
    assert finals(said) == ["Finished."] and sum("Something went wrong inside Flugs" in x for x in a.history) == 2
    with pytest.raises(ValueError):  # but one that keeps coming does
        run(Long(8, {n: ValueError("always") for n in range(3, 9)}), pages(8), ask=ASK)


def test_the_step_limit_only_ends_what_gets_nowhere(run):  # noqa: F811
    _, said = run(Words(*[[{"do": "plan", "keep": [f"fact {n}"]}, {"do": "type", "text": f"row {n}"}, LOOK] for n in range(24)], [DONE]), pages(30), max_steps=10)
    assert finals(said) == ["Finished."]
    _, said = run(Words(*[[{"do": "type", "text": f"row {n}"}, LOOK] for n in range(24)], [DONE]), pages(30), max_steps=10)
    assert not finals(said) and "stopped after 10 steps" in finals(said, "info")[-1]


def test_words_alone_do_not_end_a_job_with_open_steps(run):  # noqa: F811
    a, _ = run(Words([PLAN, SAVE, LOOK], [DONE]), ask=ASK)
    a.plan.apply({"undo": [1, 2, 3], "steps": PLAN["steps"]})
    a._asked, a._inbox = False, ["continue"]
    said = []
    a.emit = lambda kind, value=None: said.append((kind, value))
    a._task(Words("I can see the window.", "Next I would press the button.", [{"do": "plan", "done": [1, 2, 3]}, SAVE, LOOK], [DONE]))
    assert finals(said) == ["Finished."]


def test_what_was_just_said_is_kept_too_and_told_only_once(run):  # noqa: F811
    a = None

    class Asking(Long):
        def stream(self, messages, careful=False):
            if self.asked == 3:
                a.submit("also tell Priya that it is done")
                self.kept = unfinished.FILE.read_bytes()
            return super().stream(messages, careful)
    brain = Asking(5)
    real = Agent._task
    try:
        def task(self, b):
            nonlocal a
            a = self
            return real(self, b)
        Agent._task = task
        run(brain, pages(9), ask=ASK)
    finally:
        Agent._task = real
    assert not unfinished.FILE.exists()
    unfinished.FILE.write_bytes(brain.kept)
    first, second = Agent(Settings(), lambda *_: None), Agent(Settings(), lambda *_: None)
    assert first.bring_back() == ASK and first.plan.requests.open() == [1, 2] and first.history[-2].endswith("Priya that it is done")
    assert second.bring_back() == "" and second.plan.requests.open() == [1, 2]  # still there for “continue”, but not announced again


def test_a_job_the_user_stopped_is_not_brought_up_again(run):  # noqa: F811
    class Stopping(Long):
        def stream(self, messages, careful=False):
            if self.asked == 4:
                self.agent._stop = True
            return super().stream(messages, careful)
    brain = Stopping(9)
    real = Agent._task
    try:
        def task(self, b):
            b.agent = self
            return real(self, b)
        Agent._task = task
        a, said = run(brain, pages(9), ask=ASK)
    finally:
        Agent._task = real
    assert "Stopped." in finals(said, "info") and unfinished.FILE.exists()
    b = Agent(Settings(), lambda *_: None)
    assert b.bring_back() == "" and b.plan.steps and "48213" in b._request


@pytest.mark.parametrize("talk", ["I can see the window. The next thing to do is to press the button.", "Sure! Let me save that for you."])
def test_talk_about_what_comes_next_is_not_taken_for_the_answer(run, talk):  # noqa: F811
    brain = Words(talk, talk, [SAVE, LOOK], [DONE])
    a, said = run(brain, ask="save it")
    assert finals(said) == ["Finished."] and any(x.startswith("OK ") for x in a.history)


def test_an_answer_in_plain_words_still_gets_through(run):  # noqa: F811
    brain = Words("Paris is the capital of France.")
    _, said = run(brain, ask="what is the capital of France")
    assert finals(said) == ["Paris is the capital of France."] and brain.asked == 3


def test_a_stopped_job_that_goes_on_counts_as_running_from_the_first_moment(run):  # noqa: F811
    """They said stop and then continue. If the PC goes down before the next step, the job must be brought up again."""
    kept = []

    class Going(Long):
        def stream(self, messages, careful=False):
            if self.asked == 4 and not kept:
                self.agent._stop = True
                self.agent.submit("continue")
                kept.append(b"")
            elif kept == [b""]:
                kept[:] = [unfinished.FILE.read_bytes()]  # the model has only been asked, and nothing was done yet
            return super().stream(messages, careful)
    brain = Going(9)
    real = Agent._task
    try:
        def task(self, b):
            b.agent = self
            real(self, b)
            if self._after:  # what the worker does between two jobs
                self._inbox, self._after, self._stop = [*self._after], [], False
                real(self, b)
        Agent._task = task
        run(brain, pages(9), ask=ASK)
    finally:
        Agent._task = real
    unfinished.FILE.write_bytes(kept[0])
    assert Agent(Settings(), lambda *_: None).bring_back() == ASK
