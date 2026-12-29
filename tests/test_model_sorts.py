"""Whether new words are a request of their own or part of the one before is the model's to say. The app only makes a first
guess and tells the model what it took them for. None of these sentences were used in making the guess."""
import time

import pytest

from flugs.agent import Agent
from flugs.config import Settings
from tests.whole_app import App, Pc, Thing, act, running

NEW = ["tickets for tonight's show please", "the quarterly numbers, are they out yet", "to-do list for tomorrow", "for Asha, a birthday card in Word",
       "but first tell Ravi I'm late", "or you know what, book a room for 3pm", "that report from yesterday, open it", "this week's meetings", "volume down a bit"]
PART = ["roof should be red", "could the door be wider", "birds, maybe three", "take the clouds away", "double the size of the house", "put the sun on the other side",
        "a tree on the left too", "not so many lines", "I'd prefer blue"]
HOUSE = "draw a house with mountains in paint"


def agent(first=HOUSE):
    a = Agent(Settings(), lambda *_: None)
    a._inbox = [first]
    a._take_messages()
    a._note("OK drag: drew the walls")
    return a


def hear(a, text):
    a._inbox = [text]
    a._take_messages()
    return a.plan.requests


@pytest.mark.parametrize("said", NEW)
def test_the_model_says_it_is_new(said):
    a = agent()
    hear(a, said)
    if len(a.plan.requests) == 1:
        assert 'guess is "part"' in a.history[-1] and HOUSE in a.history[-1]
        a._sort("new", None)
    assert [t for t, _ in a.plan.requests.items] == [HOUSE, said] and a.plan.requests.open() == [1, 2]
    assert HOUSE in a._request and said in a._request


@pytest.mark.parametrize("said", PART)
def test_the_model_says_it_belongs_to_the_one_before(said):
    a = agent()
    hear(a, said)
    if len(a.plan.requests) == 2:
        assert 'guess is "new"' in a.history[-1]
        assert "request 1" in a._sort("part", None)
    (only, done), = a.plan.requests.items
    assert only == f"{HOUSE} … {said}" and not done


@pytest.mark.parametrize("said", NEW + PART)
def test_the_model_says_instead_and_the_old_job_waits(said):
    a = agent()
    a.plan.apply({"steps": ["walls", "roof"]})
    hear(a, said)
    a._sort("instead", None)
    assert [t for t, _ in a.plan.requests.items] == [said] and a._request == said and not a.plan.steps
    assert a._left.requests.items[0][0] == HOUSE and a._left.steps and a._left_request == HOUSE
    hear(a, "continue")
    assert a._left.requests.items  # it is still there for when this one is finished


def stopped(said):
    a = agent()
    a.plan.apply({"steps": ["walls", "roof"]})
    a._left, a._left_job, a._left_request = a.plan, a._job, a._request
    a.plan, a._builds, a._halted = type(a.plan)(), False, time.monotonic()
    a._last_job, a._job = a._job, len(a.history)
    hear(a, said)
    return a


@pytest.mark.parametrize("said", NEW)
def test_after_a_stop_something_new_does_not_bring_the_old_job_back(said):
    a = stopped(said)
    if a._resumed:
        assert '"as":"new"' in a.history[-1]
        a._sort("new", None)
    assert [t for t, _ in a.plan.requests.items] == [said] and a._request == said and not a.plan.steps
    assert a._left.requests.items[0][0] == HOUSE


@pytest.mark.parametrize("said", PART)
def test_after_a_stop_a_change_goes_on_with_the_old_job(said):
    a = stopped(said)
    if not a._resumed:
        assert '"as":"old"' in a.history[-1]
        a._sort("old", None)
    (only, _), = a.plan.requests.items
    assert only == f"{HOUSE} … {said}" and a.plan.steps and HOUSE in a._request


def test_the_first_request_and_continue_need_no_sorting():
    a = agent()
    assert not any("how it is meant" in x for x in a.history) and not a._sorting
    assert a._sort("new", None) == ""  # nothing to sort, and no harm done


def test_it_is_said_once_and_kept_out_of_the_steps():
    a = agent()
    hear(a, NEW[3])
    before = len(a.plan.requests)
    a._sort("new" if len(a.plan.requests) == 1 else "part", None)
    assert not any('"do":"sort"' in x for x in a.history)  # it isn't asked for any more, or a model goes on answering it
    items = [list(x) for x in a.plan.requests.items]
    assert a._sort("part", None) == "" and [list(x) for x in a.plan.requests.items] == items and before


def test_in_the_running_app(monkeypatch, tmp_path):
    """The model sorts the words and goes on in the same reply. The old job isn't brought back afterwards."""
    with running(monkeypatch, tmp_path) as start:
        seen = []

        def model(messages):
            seen.append(str(messages[-1]["content"]))
            if len(seen) == 1:
                desk.agent.submit("the quarterly numbers, are they out yet")
                return act({"do": "look"})
            if any("SORTED" in x for x in desk.agent.history):
                return act({"do": "done", "text": "Not yet."})
            return act({"do": "sort", "as": "instead"}, {"do": "done", "text": "Not yet."}) if "how it is meant" in seen[-1] else act({"do": "look"})
        desk = start(Pc(App(1, "Untitled - Paint", "mspaint.exe", [Thing("button", "Pencil", (10, 40, 40, 70))])), model)
        desk.type(HOUSE)
        desk.finish()
        assert any("how it is meant" in x for x in seen) and desk.told("done") and "Not yet." in str(desk.told("done")[-1]) and len(seen) < 8
        assert desk.agent._left.requests.items[0][0] == HOUSE


def test_a_question_left_open_holds_up_only_its_own_request():
    """Asked about the second of two things, the user asks for a third. The first must not be forgotten with it."""
    a = Agent(Settings(), lambda *_: None)
    a._inbox = ["put the build time from the dashboard into the sheet"]
    a._take_messages()
    a._inbox = ["move ticket PAY-421 to in progress"]
    a._take_messages()
    a._note("YOU (ask): Please sign in on the ticket page. I'll go on after that.")
    a._asked = a._answering = a._builds = True
    a._inbox = ["run the tests and tell Priya how many failed"]
    a._take_messages()
    r = a.plan.requests
    assert [t.split()[0] for t, _ in r.items] == ["put", "move", "run"] and r.open() == [1, 2, 3]
    assert r.waits[0] == 2 and "waits for the user's answer" in r.tell()[0]
    assert not any("set aside" in h for h in a.history) and r.next().startswith("1")
    a._inbox = ["done, I have signed in"]
    a._take_messages()
    assert r.waits is None and len(r.items) == 3


REPORT, SHOW = "read about vla for robotics and make a short report with images", "enough scroll and show the document"


@pytest.mark.parametrize("sorts", [True, False])
@pytest.mark.parametrize("numbered", [True, False])
def test_enough_of_it_ends_the_old_job(monkeypatch, tmp_path, sorts, numbered):
    """They had had enough of a long job and asked to see its result. It was shown, and then the app itself
    sent the model back to the old job. The model stands in for one that does what it is told and doesn't always sort."""
    with running(monkeypatch, tmp_path) as start:
        seen, back = [], []

        def model(messages):
            words = "\n".join(desk.agent.history)
            seen.append(words)
            if len(seen) == 2:
                desk.agent.submit(SHOW)
                return act({"do": "look"})
            if len(seen) == 1:
                return act({"do": "plan", "steps": ["Read about it", "Write the report", "Put in the images", "Check it"], "done": [1, 2]}, {"do": "look"})
            instead = {"do": "sort", "as": "instead"}
            if sorts and "SORTED" not in words:
                return act(instead, {"do": "done", "text": "The report is on screen."})
            if '"as":"instead"' in words.rsplit("on screen", 1)[-1]:
                return act(instead, {"do": "done", "text": "It is all there."})
            if "on screen" in words and "SORTED" not in words:
                back.append(words[-600:])  # nothing tells it that it may stop, so it goes back to the images
                return act({"do": "click", "id": 1})
            return act({"do": "done", "text": "The report is on screen.", **({"for": len(desk.agent.plan.requests)} if numbered else {})})
        desk = start(Pc(App(1, "Report - Word", "winword.exe", [Thing("button", "Insert", (10, 40, 90, 70))])), model)
        desk.type(REPORT)
        desk.finish()
        assert not back, back[0]
        assert len(desk.told("done")) == 1 and "Insert" not in str(desk.pc.did("click"))
        left = desk.agent._left
        assert left.requests.items[0][0] == REPORT and [d for _, d in left.steps] == [True, True, False, False]
        assert any("continue" in x for x in desk.told("info"))


def test_continue_brings_the_old_job_back_as_far_as_it_got():
    a = agent(REPORT)
    a.plan.apply({"steps": ["read", "write", "images"], "done": [1]})
    hear(a, SHOW)
    a.plan.apply({"done": [2], "keep": ["93.3 % on LIBERO"]})  # it got on before it saw what they meant
    a._sort("instead", None)
    a.plan.requests.finish([1])
    a._builds = False
    hear(a, "continue")
    assert [t for t, _ in a.plan.requests.items] == [REPORT] and a.plan.requests.open() == [1]
    assert a.plan.steps == [["read", True], ["write", True], ["images", False]] and a.plan.facts == ["93.3 % on LIBERO"]


@pytest.mark.parametrize("way", ["part", "new"])
def test_a_plan_made_since_then_is_kept(way):
    a = agent(REPORT)
    a.plan.apply({"steps": ["read", "write"]})
    hear(a, "with a table of the scores too")
    a.plan.apply({"steps": ["read", "write", "table"], "done": [1]})
    a._sort(way, None)
    assert a.plan.steps == [["read", True], ["write", False], ["table", False]] and not a._enough()


def test_the_app_speaks_of_it_only_when_it_goes_back_to_something_older():
    a = agent(REPORT)
    assert not a._enough()
    hear(a, SHOW)
    assert SHOW in a._enough() and '"as":"instead"' in a._enough()
    a._take_messages()  # nothing new was said
    assert SHOW in a._enough()
    a._sort("new", None)
    assert not a._enough()  # the model has said that both count
