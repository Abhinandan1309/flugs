"""A request that comes later, while an older one is still open, is what they want now. Once it is done, the older one waits
for “continue”, unless the model says that both are wanted. Whatever was said in one breath is all done, as before."""
import pytest

from flugs import agent as module
from tests.whole_app import App, Pc, Thing, act, running

HOUSE, SEATS = "draw a house with mountains in paint", "book two tickets for the late show"


def play(monkeypatch, tmp_path, wait, newer=SEATS, sorts="", numbered=True, then=None, third=""):
    """The newer request comes while the first is worked on. The model does what it is told: it goes back if it is sent back."""
    monkeypatch.setattr(module, "TOGETHER", 0.0 if wait else 60.0)
    with running(monkeypatch, tmp_path) as start:
        seen, back = [], []

        def model(messages):
            words = "\n".join(desk.agent.history)
            seen.append(str(messages[-1]["content"]))
            if len(seen) == 1:
                desk.agent.submit(newer)
                if third:
                    desk.agent.submit(third)
                return act({"do": "look"})
            sort = [{"do": "sort", "as": sorts}] if sorts and "how it is meant" in seen[-1] else []
            asked = desk.agent.plan.requests
            if "Booked." in words:
                back.append(asked.next())
                return act({"do": "done", "text": "The house is drawn.", **({"for": asked.open()[0]} if len(asked) > 1 else {})})
            n = next((i for i, (t, _) in enumerate(asked.items, 1) if t.startswith(newer)), len(asked) + 1)
            return act(*sort, {"do": "done", "text": "Booked.", **({"for": n} if numbered and (len(asked) > 1 or sorts == "new") else {})})
        desk = start(Pc(App(1, "Untitled - Paint", "mspaint.exe", [Thing("button", "Pencil", (10, 40, 40, 70))])), model)
        desk.type(HOUSE)
        desk.finish()
        if then:
            then(desk, seen, back)
        return desk, seen, back


def test_the_older_one_waits_and_they_are_told(monkeypatch, tmp_path):
    desk, seen, back = play(monkeypatch, tmp_path, wait=True)
    assert not back and [str(x) for x in desk.told("done")] == ["Booked."]
    assert any(HOUSE in str(x) and "continue" in str(x) for x in desk.told("info"))
    assert 'guess is "instead"' in "".join(seen) and desk.agent._left.requests.open() == [1]


def test_continue_brings_it_back(monkeypatch, tmp_path):
    def go_on(desk, seen, back):
        desk.type("continue")
        desk.finish()
        assert desk.agent.plan.requests.items[0][0] == HOUSE and "The house is drawn." in str(desk.told("done")[-1])
        assert not any("Booked." in str(x) for x in desk.told("done")[1:])  # what was finished isn't reported again
    play(monkeypatch, tmp_path, wait=True, then=go_on)


def test_a_done_without_a_number_does_not_send_it_back_either(monkeypatch, tmp_path):
    desk, seen, back = play(monkeypatch, tmp_path, wait=True, numbered=False)
    assert "leave the older ones" in "\n".join(desk.agent.history) and not any("Finish each one" in x for x in desk.agent.history)


@pytest.mark.parametrize("wait, newer, sorts", [(False, SEATS, ""), (True, SEATS, "new"), (True, "what time is my next meeting?", "")])
def test_both_are_done_when_both_are_wanted(monkeypatch, tmp_path, wait, newer, sorts):
    desk, seen, back = play(monkeypatch, tmp_path, wait, newer, sorts)
    assert back and "The house is drawn." in str(desk.told("done")[-1]) and "Booked." in str(desk.told("part"))
    assert not any("continue" in str(x) for x in desk.told("info"))
