"""Long jobs: a checklist that is kept in view, facts that survive leaving a page, and a second request that doesn't push out the first."""
import json

import pytest

from flugs import forgive
from flugs.plan import GO_ON, Plan
from tests.test_progress import DONE, LOOK, SAVE, Brain, finals, run, screen  # noqa: F401

STEPS = ["Read three sources", "Plan the slides", "Write the slides", "Save the file"]


def test_a_plan_can_be_written_ticked_and_changed():
    p = Plan()
    assert not p and p.doubt() == "" and p.tell() == []
    assert p.apply({"steps": STEPS}) == (True, "") and p.count == (0, 4)
    p.apply({"done": [1, "Plan the slides"], "keep": ["Sales 2025: 4,210 (report.com)", "Sales 2025: 4,210 (report.com)"]})
    assert p.count == (2, 4) and p.tell() == ["Your plan: [x] 1. Read three sources  [x] 2. Plan the slides  [ ] 3. Write the slides  [ ] 4. Save the file",
                                              "Facts you kept: Sales 2025: 4,210 (report.com)"]
    assert p.apply({"done": 9}) == (False, "there is no step 9")
    p.apply({"steps": ["Read three sources", "Write a page instead"]})
    assert p.steps == [["Read three sources", True], ["Write a page instead", False]]  # what is done stays done
    p.apply({"add": "Send it", "drop": [2]})
    assert p.open() == ["2. Send it"]


@pytest.mark.parametrize("bad", [{"steps": None}, {"steps": {"a": 1}}, {"done": True}, {"done": None}, {"keep": [None, {}]}, {}, {"drop": "all"}])
def test_a_badly_written_plan_does_no_harm(bad):
    p = Plan()
    p.apply({"steps": STEPS})
    p.apply(bad)
    assert p.count[1] in (0, 4)
    for _ in range(9):
        p.apply({"add": [f"Item {i}" for i in range(50)], "keep": [f"fact {i}" for i in range(200)]})
    assert len(p.steps) <= 40 and len(p.facts) <= 60


def test_other_tools_names_for_a_plan_are_understood():
    a = forgive.action({"action": "todo_write", "todos": ["One", "Two"]})
    assert a["do"] == "plan" and a["steps"] == ["One", "Two"]


def test_done_is_not_believed_while_parts_are_open(run):  # noqa: F811
    brain = Brain([{"do": "plan", "steps": STEPS}, SAVE, {"do": "plan", "done": [1]}, LOOK], [DONE],
                  [SAVE, {"do": "plan", "done": [2, 3]}, LOOK], [DONE])
    a, said = run(brain)
    told = next(x for x in a.history if x.startswith("CHECK before you finish"))
    assert "2. Plan the slides" in told and "4. Save the file" in told and "1. Read" not in told
    assert finals(said) == ["Finished."] and brain.asked == 4  # the last step may end together with the job
    assert finals(said, "plan")[1:] == [(0, 4), (1, 4), (3, 4)]


def test_what_was_never_ticked_is_said_once_it_insists(run):  # noqa: F811
    a, said = run(Brain([{"do": "plan", "steps": STEPS}, SAVE, LOOK], [DONE]))
    assert finals(said) == ["Finished."] and any("may still be open: 1. Read three sources" in x for x in finals(said, "info"))


def test_a_reply_that_only_repeats_the_plan_is_no_progress(run):  # noqa: F811
    from flugs.brain import BrainError
    with pytest.raises(BrainError):
        run(Brain([{"do": "plan", "steps": STEPS}]))


def test_the_plan_and_facts_are_shown_every_time(run, monkeypatch):  # noqa: F811
    seen = []

    class Watching(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]))
            return super().stream(messages, careful)
    run(Watching([{"do": "plan", "steps": STEPS, "keep": ["Founded 1998 (example.org)"]}, SAVE, LOOK], [LOOK], [{"do": "plan", "done": [1, 2, 3, 4]}, DONE]))
    assert "Your plan" not in seen[0] and all("[ ] 1. Read three sources" in s and "Founded 1998 (example.org)" in s for s in seen[1:3])


def test_a_second_request_does_not_replace_the_first(run):  # noqa: F811
    a, _ = run(Brain([DONE]), ask="put 4471 in the form")
    a._builds, a._inbox = True, ["then type 8890 in the note"]
    a._take_messages()
    assert "4471" in a._request and "8890" in a._request
    assert a.progress.slipped("4417", a._request) == ("4417", "4471")  # still checked against the first
    a._builds, a._inbox = False, ["open Excel"]
    a._take_messages()
    assert a._request == "open Excel"


def test_a_stopped_job_can_go_on_but_new_work_starts_clean(run):  # noqa: F811
    a, _ = run(Brain([DONE]))
    a.plan.apply({"steps": STEPS, "done": [1], "keep": ["Founded 1998"]})
    a._asked, a._inbox = False, ["continue"]
    a._task(Brain([LOOK], [{"do": "plan", "done": [2, 3, 4]}, DONE]))
    assert a.plan.count == (4, 4) and a.plan.facts == ["Founded 1998"]
    a._inbox = ["open Excel"]
    a._task(Brain([DONE]))
    assert not a.plan
    a.plan.apply({"steps": STEPS})
    a._asked, a._inbox = False, ["what is the time"]
    a._task(Brain([DONE]))
    assert not a.plan


@pytest.mark.parametrize("said,yes", [("continue", True), ("Please carry on.", True), ("ok go on", True), ("finish the rest", True), ("continue button is missing", True),
                                      ("open Excel", False), ("finish my report on dogs", False), ("don't continue", False)])
def test_going_on_is_recognised(said, yes):
    assert bool(GO_ON.match(said)) is yes


def test_the_model_is_told_about_plans_in_both_forms():
    from flugs.brain import system_prompt
    for short in (False, True):
        text = system_prompt(True, short=short)
        assert '"do":"plan"' in text and "do both" in text and json.loads('{"do":"plan","done":[1,2]}')
