"""A job that waits for an answer isn't lost, whatever becomes of what was asked for after it: finished, stopped, or cut short because
Flugs or the PC went down. In 3 of 336 made-up days one was lost that way."""
import pytest

from flugs import unfinished
from flugs.agent import Agent
from flugs.config import Settings
from tests.test_any_order import programs
from tests.whole_app import act, running

FIRST, SECOND, THIRD = "Move ticket PAY-412 to in review", "Reply to Leo that the review is on Friday", "Tell me the first error in the log file"
ASKS = {"do": "ask", "text": "Please sign in on the ticket page. I'll go on after that."}


@pytest.fixture
def start(monkeypatch, tmp_path):
    monkeypatch.setattr(unfinished, "FILE", tmp_path / "unfinished.json")
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def day(start, *replies):
    left, heard = list(replies), []

    def model(messages):
        heard.append(messages)
        return act(left.pop(0) if left else {"do": "done", "for": "all", "text": "All done."})
    desk = start(programs(), model, second_look=False, check_work=False)
    desk.say(FIRST), desk.finish()
    return desk


def reopened() -> tuple[str, Agent]:
    agent = Agent(Settings(), lambda *_: None)
    return agent.bring_back(), agent


def asked(agent) -> list:
    return [tuple(x) for x in agent.plan.requests.items]


def busy(desk):
    """The second request, in the middle of its work."""
    desk.say(SECOND)
    desk.until(lambda: any(h.startswith("USER: Reply to Leo") for h in desk.agent.history) and desk.agent.state == "working" and len(desk.server.asked) == 2)
    desk.rest(0.3)


def test_stopping_the_next_job_does_not_lose_it(start):
    desk = day(start, ASKS, {"do": "wait", "seconds": 9})
    busy(desk)
    desk.agent.stop(), desk.finish()
    desk.say("Continue"), desk.finish()
    assert [t for t, _ in asked(desk.agent)] == [SECOND, FIRST]  # the numbers of what was under way stay as they were
    assert any("counts again" in h for h in desk.agent.history) and desk.told("done")[-1] == "All done."


def test_going_down_in_the_middle_of_the_next_job_does_not_lose_it(start):
    desk = day(start, ASKS, {"do": "wait", "seconds": 9})
    busy(desk)
    desk.until(lambda: "is set aside" in unfinished._patiently(unfinished.FILE.read_text, "utf-8"))
    kept = unfinished._patiently(unfinished.FILE.read_bytes)
    desk.agent.stop(), desk.finish()
    unfinished.FILE.write_bytes(kept)
    about, agent = reopened()
    assert about == SECOND and asked(agent) == [(SECOND, False), (FIRST, False)]
    assert any("Please sign in" in h for h in agent.history) and any(h == f"USER: {FIRST}" for h in agent.history)


def test_a_question_can_wait_until_tomorrow(start):
    day(start, ASKS)
    about, agent = reopened()
    assert about == FIRST and any("Please sign in" in h for h in agent.history)


def test_what_was_said_a_moment_before_going_down_is_not_lost(start, monkeypatch):
    desk, seen = day(start, ASKS, {"do": "done", "for": "all", "text": "All done."}), []
    real = Agent._take_messages

    def first(self):
        if not seen:
            seen.append(unfinished._patiently(unfinished.FILE.read_bytes))  # as it is on the disk before the job has looked at the new words
        return real(self)
    monkeypatch.setattr(Agent, "_take_messages", first)
    desk.say(SECOND), desk.finish()
    unfinished.FILE.write_bytes(seen[0])
    about, agent = reopened()
    assert about == FIRST and [t for t, _ in asked(agent)] == [FIRST, SECOND]


def test_going_down_after_the_next_job_does_not_lose_it(start):
    desk = day(start, ASKS, {"do": "done", "text": "Leo knows."})
    desk.say(SECOND), desk.finish()
    about, agent = reopened()
    assert about == FIRST and asked(agent) == [(FIRST, False)]
    desk.say("Continue"), desk.finish()
    assert desk.told("done")[-1] == "All done." and not unfinished.FILE.exists()  # and once it is done, nothing is left lying around


def test_what_they_gave_up_themselves_does_not_come_back(start):
    desk = day(start, ASKS, {"do": "wait", "seconds": 9}, {"do": "done", "text": "It is E1."})
    desk.say("Continue"), desk.until(lambda: desk.agent.state == "working" and len(desk.server.asked) == 2), desk.rest(0.3)
    desk.agent.stop(), desk.finish()
    desk.say(THIRD), desk.finish()
    assert [t for t, _ in asked(desk.agent)] == [THIRD] and not [x for x in desk.told("info") if "PAY-412" in str(x)]
    assert reopened()[0] == ""
