"""Jobs that go on for hundreds of steps, through a locked PC, a server that goes away, and a program's own habits."""
import dataclasses
import time

import pytest

from flugs import agent as agent_module
from flugs import safety
from flugs.agent import HISTORY_LIMIT, Agent
from flugs.brain import BrainError, TooLong, Unreachable
from flugs.config import Settings
from flugs.executor import own_words
from flugs.learned import tips
from flugs.uia import Element
from flugs.win32 import Window
from tests.test_progress import DONE, LOOK, SAVE, Brain, finals, run, screen  # noqa: F401

ASK = "build the solar report with order number 48213 and save it as Solar"
PLAN = {"do": "plan", "steps": ["Collect", "Write", "Save"], "keep": ["A system costs 6,150 euros (survey)"]}


class Long(Brain):
    """Works for `turns` turns, and keeps what it was shown."""
    def __init__(self, turns, wrong=()):
        self.turns, self.sizes, self.last, self.wrong, self.asked = turns, [], "", dict(wrong), 0

    def stream(self, messages, careful=False):
        import json
        self.asked += 1
        if error := self.wrong.pop(self.asked, None):
            raise error
        self.last = "\n".join(str(m["content"]) for m in messages[1:])
        self.sizes.append(len(self.last))
        n = len(self.sizes)
        acts = [PLAN, SAVE, LOOK] if n == 1 else [{"do": "plan", "done": [1, 2, 3]}, DONE] if n > self.turns else \
            [{"do": "type", "text": f"row {n}"}, SAVE, {"do": "scroll", "amount": n % 5 + 1}, LOOK]
        yield "\n".join(json.dumps(a) for a in acts)


def pages(n):
    return [screen(f"Sheet {i}") for i in range(n + 9)]


def test_a_long_job_may_leave_several_dead_ends_by_itself():
    from flugs.progress import Progress
    p = Progress()
    assert p.another_go() and not p.another_go()
    for _ in range(9):
        p.done += 25
        p.another_go()
    assert p.ways_out == 5 and not p.another_go()


def test_three_hundred_turns_keep_the_request_and_stay_small(run):  # noqa: F811
    brain = Long(300)
    a, said = run(brain, pages(300), ask=ASK)
    assert finals(said) == ["Finished."] and brain.asked >= 300
    assert "USER: " + ASK in brain.last and "6,150 euros" in brain.last and "2. Write" in brain.last
    assert "earlier steps of this job are left out" in brain.last and len(a.history) < HISTORY_LIMIT + 10
    assert max(brain.sizes[150:]) < 1.3 * max(brain.sizes[40:150])  # it doesn't keep growing


def test_what_is_added_midway_stays_too(run):  # noqa: F811
    a = Agent(Settings(), lambda *_: None)
    a.history, a._job = ["USER: old, unrelated", "OK click"], 2
    a.history += ["USER: first part"] + [f"OK click {i}" for i in range(100)] + ["YOU (ask): which year?", "USER: 2025"] + [f"OK click {i}" for i in range(100)]
    a._trim()
    head = a.history[:4]
    assert head[:3] == ["USER: first part", "YOU (ask): which year?", "USER: 2025"] and "130 earlier steps" in head[3]
    assert a._job == 0 and "old, unrelated" not in str(a.history)
    a.history += [f"OK type text='row {i}': typed" for i in range(150)]
    a._trim()
    assert a.history[:3] == head[:3] and "280 earlier steps" in a.history[3] and "row 79" in a.history[3]


def test_an_older_job_is_dropped_from_the_history_first():
    a = Agent(Settings(), lambda *_: None)
    a.history = [f"OK click {i}" for i in range(150)] + ["USER: new job", "OK click"]
    a._job = 150
    a._trim()
    assert a.history[a._job] == "USER: new job" and not any("left out" in x for x in a.history)


def test_continue_brings_back_the_request_as_well(run):  # noqa: F811
    a, _ = run(Brain([PLAN, SAVE, LOOK], [LOOK], [{"do": "plan", "done": [1]}, SAVE, LOOK], [DONE], [DONE]), ask=ASK)
    a._asked, a._inbox = False, ["what time is it"]
    a._task(Brain([DONE]))
    a._inbox = ["continue"]
    a._task(brain := Long(0))
    assert "48213" in a._request and "USER: " + ASK in brain.last and "6,150 euros" in brain.last
    assert a.progress.slipped("48231", a._known()) == ("48231", "48213")


@pytest.mark.parametrize("said, same", [("The other one.", True), ("no, make it Friday", True), ("on Tuesday instead", True), ("48213, not 48231", True), ("open Excel", False),
                                        ("what time is it", False), ("write a new note about lunch", False)])
def test_what_follows_a_stop_belongs_to_the_job_that_was_stopped(run, said, same):  # noqa: F811
    """“Wait … the other one.” The words after the pause say nothing without the job they are about."""
    a, _ = run(Brain([PLAN, SAVE, LOOK], [LOOK], [DONE], [DONE], [DONE]), ask=ASK)
    a._asked, a._halted, a._inbox = False, time.monotonic(), [said]
    a._task(Brain([DONE], [DONE], [DONE]))
    assert (ASK in a._request) is same and said in a._request
    a._asked, a._inbox = False, ["the third one"]  # long after, or after something else, it stands on its own
    a._task(Brain([DONE], [DONE], [DONE]))
    assert ASK not in a._request


def test_typed_values_are_compared_with_facts_too(run):  # noqa: F811
    a, _ = run(Brain([DONE]))
    a.plan.apply({"keep": ["Cost 6,150 euros in 2025 (survey)"]})
    assert a.progress.slipped("Cost: 6,510", a._known()) == ("6,510", "6,150")
    assert a.progress.slipped("Forecast 2026", a._known()) is None  # another year is no slip


def test_a_server_that_goes_away_midway_is_waited_for(run, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Agent, "_hold_on", lambda self, why, over, limit=0: self.emit("info", why) or True)
    brain = Long(6, {3: Unreachable("gone"), 4: Unreachable("gone"), 5: Unreachable("gone")})
    _, said = run(brain)
    assert finals(said) == ["Finished."] and sum("isn't answering" in x for x in finals(said, "info")) == 1  # said once, not every five seconds
    with pytest.raises(Unreachable):  # before anything was done there is nothing to save
        run(Long(6, {1: Unreachable("gone")}))


def test_a_request_that_is_too_long_is_made_shorter(run):  # noqa: F811
    brain = Long(60, {50: TooLong("too long")})
    a, said = run(brain, pages(60), ask=ASK)
    assert finals(said) == ["Finished."] and "USER: " + ASK in brain.last
    with pytest.raises(BrainError):
        run(Long(60, {i: TooLong("too long") for i in range(50, 60)}), pages(60))


def test_a_locked_pc_midway_is_waited_for(run, monkeypatch):  # noqa: F811
    left = [False, False, True, True, True]
    a, said = None, None

    class Locking(Long):
        def stream(self, messages, careful=False):
            if self.asked == 1:
                monkeypatch.setattr(agent_module.win32, "locked", lambda: bool(left and left.pop()))
            return super().stream(messages, careful)
    a, said = run(Locking(5))
    assert finals(said) == ["Finished."] and any("carry on once" in x for x in finals(said, "info"))


def test_stop_works_while_it_waits():
    a = Agent(Settings(), lambda *_: None)
    a._stop = True
    begun = time.monotonic()
    assert a._hold_on("waiting", lambda: False) and time.monotonic() - begun < 1
    a._stop = False
    assert not a._hold_on("waiting", lambda: False, limit=0.3)


@pytest.mark.parametrize("code,detail,kind", [(400, "This model's maximum context length is 65536 tokens", TooLong), (413, "prompt is too long", TooLong), (503, "loading", Unreachable)])
def test_refusals_are_told_apart(code, detail, kind, monkeypatch):
    from flugs import brain as b
    monkeypatch.setattr(b, "PAUSES", ())
    server = b.Brain(Settings(server_url="http://127.0.0.1:9"))

    def refuse(body):
        raise b._Refused(code, detail, 0)
        yield
    monkeypatch.setattr(server, "_once", refuse)
    with pytest.raises(kind):
        list(server.pieces([]))


# ---------------------------------------------------------------- spreadsheets

@pytest.mark.parametrize("text,sent", [("Taxi\t1240\n", "Taxi\x7f\t1240\n"), ("Total\t=SUM(B2:B5)\n", "Total\x7f\t=SUM(B2:B5)\n"), ("\t\n", "\t\n"),
                                       ("3.5", "3.5"), ("Taxi", "Taxi\x7f"), ("A1 b\nC", "A1 b\x7f\nC\x7f")])
def test_excel_cannot_complete_words_by_itself(text, sent):
    assert own_words(text) == sent


def test_only_a_fresh_cell_gets_that(monkeypatch):
    from flugs import executor as x
    from flugs.executor import Executor, Observation
    sheet = Window(7, "Costs - Excel", "XLMAIN", 1, "excel.exe")
    sent, at = [], [Element(1, "cell", "A2", (0, 0, 50, 20))]
    e = Executor.__new__(Executor)
    a = Agent(Settings(), lambda *_: None)
    e = a.executor
    monkeypatch.setattr(e, "_front", lambda obs: sheet)
    monkeypatch.setattr(e.inspector, "focused", lambda: at)
    for name, value in (("foreground", lambda: 7), ("is_browser", lambda h: False), ("text_box", lambda: 0), ("held_keys", lambda: []),
                        ("type_chunk", sent.append), ("press", lambda k: sent.append(f"<{k}>")), ("is_own", lambda h: False)):
        monkeypatch.setattr(x.win32, name, value)
    obs = Observation(sheet, [], at, (0, 0), (1000, 1000), None, 1, 0.0)

    def do(*actions):
        sent.clear()
        for act in actions:
            result = e.run(act, obs)
        return "".join(sent), result
    say = lambda t: {"do": "type", "text": t}  # noqa: E731
    assert do(say("Taxi\t5"), say("0\nBus")) == ("Taxi\x7f\t50\nBus\x7f", "typed 5 characters")
    assert do({"do": "key", "keys": "f2"}, {"do": "key", "keys": "home"}, say("New "))[0] == "<f2><home>New "  # Delete would eat a letter here
    assert do({"do": "key", "keys": "esc"}, say("New"))[0] == "<esc>New\x7f"
    at[0] = dataclasses.replace(at[0], kind="edit", name="File name")
    assert do({"do": "key", "keys": "f12"}, say("Solar"))[0] == "<f12>Solar"


def test_a_formula_error_holds_up_done(run):  # noqa: F811
    bad = screen("Costs - Excel")
    bad.elements.append(Element(9, "cell", "B6", (0, 200, 50, 220), value="#NAME?"))
    a, said = run(Brain([SAVE, LOOK], [DONE], [DONE]), (bad,))
    assert any("B6 (#NAME?)" in x for x in a.history) and finals(said) == ["Finished."]


def test_steps_that_can_and_cannot_be_undone():
    sheet, mail = Window(1, "Costs - Excel", "XLMAIN", 1, "excel.exe"), Window(2, "Inbox", "x", 2, "outlook.exe")
    button = [Element(1, "button", "Enable Content", (0, 0, 9, 9))]
    assert safety.check_click(button, sheet).kind == "run"
    assert safety.check_click([dataclasses.replace(button[0], name="Enable Editing")], sheet) is None
    assert safety.check_key("shift+delete", sheet, None) is None and safety.check_key("shift+delete", mail, None).kind == "delete"


def test_a_painter_who_is_never_finished_is_stopped_in_the_end(run):  # noqa: F811
    """“Paint something like Van Gogh”: every stroke works and the picture keeps changing, so nothing looks stuck."""
    class Painter(Brain):
        asked = 0

        def __init__(self):
            pass

        def stream(self, messages, careful=False):
            import json
            self.asked += 1
            n = self.asked
            for i in range(6):
                yield json.dumps({"do": "drag", "points": [[100 + (n * 37 + i * 50) % 700, 200 + (n * 53) % 500], [150 + n % 90, 300 + i * 20]]}) + "\n"
            yield json.dumps(LOOK)

    brain = Painter()
    a, said = run(brain, [screen(f"Paint {i}") for i in range(80)], ask="open paint and draw something like van gogh", max_steps=60)
    assert brain.asked <= 60 and len(a.history) < HISTORY_LIMIT + 20
    assert any(k == "info" and "stopped after 60 steps" in str(v) for k, v in said) or finals(said) or finals(said, "ask")
