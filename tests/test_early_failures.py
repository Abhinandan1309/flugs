"""What failed early in a long job isn't forgotten when its first steps are left out, nor over a stop or a restart."""
import pytest

from flugs import unfinished
from flugs.agent import MAX_SLIPS, Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.uia import Element
from flugs.win32 import Window
from tests.test_long_jobs import ASK, Long, pages
from tests.test_progress import finals, run  # noqa: F401

ORDERS = Window(5, "Orders", "x", 1, "orders.exe")
CLICK = {"do": "click", "id": 1}


def seen(*names):
    """The buttons get new numbers at every look."""
    return Observation(ORDERS, [ORDERS], [Element(i + 1, "button", n, (0, 40 * i, 90, 40 * i + 30)) for i, n in enumerate(names)], (0, 0), (1000, 800))


@pytest.fixture
def agent(monkeypatch, tmp_path):
    monkeypatch.setattr(unfinished, "FILE", tmp_path / "unfinished.json")
    a = Agent(Settings(), lambda *_: None)
    a.history = ["USER: enter the forty orders"]
    return a


def work(a, steps=200):
    a.history += [f"OK scroll amount={i}: scrolled" for i in range(steps)]
    a._trim()
    return "\n".join(a.history)


def test_an_early_failure_is_still_told_by_name(agent):
    agent._failed_step(CLICK, seen("Import"), "the file is too large")
    assert "FAILED click id=1" in "\n".join(agent.history)
    for _ in range(3):  # and it survives being shortened again and again
        told = work(agent)
        assert told.count("the file is too large") == 1 and "Import" in told and "id=1" not in told
        assert "Don't try them the same way again" in told


def test_it_is_not_told_twice_while_its_line_is_still_there(agent):
    work(agent)
    agent._failed_step(CLICK, seen("Import"), "the file is too large")
    assert work(agent, 40).count("the file is too large") == 1


def test_what_worked_later_is_no_longer_told(agent):
    agent._failed_step(CLICK, seen("Import"), "the file is too large")
    work(agent)
    agent._worked_now({"do": "click", "id": 2}, seen("New", "Import"))  # the same button under another number
    assert "too large" not in work(agent)


def test_another_button_with_that_number_settles_nothing(agent):
    agent._failed_step(CLICK, seen("Import"), "the file is too large")
    agent._worked_now(CLICK, seen("New", "Import"))
    assert "too large" in work(agent)


def test_many_failures_stay_short_and_keep_the_first_and_the_newest(agent):
    for i in range(200):
        agent._failed_step(CLICK, seen(f"Row {i:03}"), "nothing happened " * 40)
    told = work(agent)
    line = next(x for x in agent.history if "failed and haven't worked" in x)
    assert "Row 000" in told and "Row 199" in told and "Row 100" not in told
    assert line.count(" | ") == MAX_SLIPS - 1 and len(line) < 3200 and len(agent._slips) <= 4 * MAX_SLIPS


def test_it_outlives_a_restart(agent):
    agent._request = "enter the forty orders"
    agent._failed_step(CLICK, seen("Import"), "the file is too large")
    work(agent)
    agent._keep(30)
    new = Agent(Settings(), lambda *_: None)
    new.bring_back()
    assert "too large" in work(new)
    new._worked_now({"do": "click", "id": 2}, seen("New", "Import"))
    assert "too large" not in work(new)


def test_a_file_from_before_this_is_still_read(agent):
    import json
    agent._request = "enter the forty orders"
    agent._keep(30)
    data = json.loads(unfinished.FILE.read_text("utf-8"))
    del data["failed"]
    unfinished.FILE.write_text(json.dumps(data), "utf-8")
    new = Agent(Settings(), lambda *_: None)
    new.bring_back()
    assert new.history and new._slips == {}


# ------------------------------------------------------------ through the whole loop

class Early(Long):
    """In its second reply it tries something that can't work, and then goes on for a long time."""
    def stream(self, messages, careful=False):
        if self.asked == 1:
            self.asked += 1
            yield '{"do":"click","id":2}\n'
            return
        yield from super().stream(messages, careful)


def cannot(action):
    return ActionFailed("the archive is read-only") if action["do"] == "click" and action.get("id") == 2 else "ok"


def test_two_hundred_rounds_later_it_still_knows(run):  # noqa: F811
    brain = Early(200)
    a, said = run(brain, pages(200), cannot, ask=ASK)
    assert finals(said) == ["Finished."] and "FAILED click id=2" not in brain.last
    assert brain.last.count("the archive is read-only") == 1 and "Close" in brain.last
    assert max(brain.sizes[150:]) < 1.3 * max(brain.sizes[40:150])


def test_stopped_and_continued_it_still_knows(run):  # noqa: F811
    from flugs.brain import BrainError
    first = {}

    class Breaks(Early):
        def stream(self, messages, careful=False):
            if self.asked == 90:
                raise BrainError("stopped here")
            yield from super().stream(messages, careful)
    make = Agent.__init__

    def keep(self, *a, **k):
        make(self, *a, **k)
        first["agent"] = self
    with pytest.MonkeyPatch.context() as patch, pytest.raises(BrainError):
        patch.setattr(Agent, "__init__", keep)
        run(Breaks(200), pages(200), cannot, ask=ASK)
    a = first["agent"]
    a._asked, a._inbox = False, ["continue"]
    a._task(brain := Long(80))
    assert "the archive is read-only" in brain.last and "USER: " + ASK in brain.last
