"""Drawing through a remote connection. The pointer's place takes a moment to travel there and back, so shortly after
Flugs has moved it, it is briefly where it was before. That looked like a hand on the mouse: the drag after choosing a
shape and a colour was given up again and again."""
import re
import time

import pytest

from flugs import takeover
from tests.whole_app import App, Pc, Thing, act, running, words_of

DELAY = 0.12  # replaced in one test, for quicker and slower connections
SHAPES = 14


class Slow(Pc):
    """Every place the pointer is put comes back late, when it may be somewhere else already."""

    def __init__(self, *programs) -> None:
        self._spot, self.late, self.pressed = (500, 780), [], []
        super().__init__(*programs)

    @property
    def at(self):
        now = time.monotonic()
        while self.late and self.late[0][0] <= now:
            self._spot = self.late.pop(0)[1]
            self.touched = now
        return self._spot

    @at.setter
    def at(self, spot) -> None:
        before, self._spot = self._spot, spot
        if before != spot:
            self.late.append((time.monotonic() + DELAY, spot))

    @property
    def drawn(self) -> list[tuple]:
        """Where the button went down on the picture, and where it was let go."""
        return [(a[1], b[1]) for a, b in zip(self.pressed, self.pressed[1:]) if a[0] == "down" and b[0] == "up" and a[1][1] >= 150]

    def click(self, name: str, up: bool = False, at=None) -> None:
        self.pressed.append(("up" if up else "down", at or self._spot))
        super().click(name, up, at)


def painter(messages) -> str:
    """Chooses a shape and a colour and draws, as DeepSeek did, until there are enough."""
    seen = words_of(messages)
    drawn = len(re.findall(r"^OK drag", seen, re.M))
    if drawn >= SHAPES:
        return act({"do": "done", "text": "The house is drawn."})
    number = lambda name: int(re.findall(rf"^(\d+) button '{name}'", seen, re.M)[-1])  # noqa: E731
    return act({"do": "click", "id": number("Rectangle")}, {"do": "click", "id": number("Brown")},
               {"do": "drag", "x": 100 + 120 * (drawn % 7), "y": 200 + 250 * (drawn // 7), "to_x": 200 + 120 * (drawn % 7), "to_y": 400 + 250 * (drawn // 7)}, {"do": "look"})


@pytest.fixture
def desk(monkeypatch, tmp_path):
    paint = App(1, "Untitled - Paint", "mspaint.exe", [Thing("button", "Rectangle", (100, 40, 140, 70)), Thing("button", "Brown", (600, 40, 640, 70)),
                                                      Thing("other", "Canvas", (50, 150, 950, 740))])
    monkeypatch.setattr("flugs.executor.is_paper", lambda win: False)  # the made-up screen shows no ink
    monkeypatch.setattr(takeover.win32, "at_a_distance", lambda: True)
    with running(monkeypatch, tmp_path) as begin:
        yield begin(Slow(paint), painter, pointer_speed="visible")


@pytest.mark.parametrize("delay", [0.0, 0.06, 0.12, 0.25, 0.6])
def test_drawing_goes_on_when_the_pointer_comes_back_late(desk, delay, monkeypatch):
    monkeypatch.setattr("tests.test_over_remote.DELAY", delay)
    begun = time.monotonic()
    desk.type("draw a house")
    desk.finish(60)
    steps = desk.pc.did("click")
    print(f"\n{len(desk.pc.drawn)} shapes, {len(steps)} clicks, {len([x for x in desk.agent.history if 'INTERRUPTED' in x])} broken off, {time.monotonic() - begun:.1f} s")
    assert not [x for x in desk.agent.history if "INTERRUPTED" in x or "took over" in x]
    corners = [(100 + 120 * (i % 7), 200 + 250 * (i // 7)) for i in range(SHAPES)]
    assert desk.pc.drawn == [((x, y * 8 // 10), (x + 100, (y + 200) * 8 // 10)) for x, y in corners]  # each one, once, and in its place


def test_a_real_hand_still_wins(desk):
    desk.type("draw a house")
    desk.until(lambda: desk.pc.did("click"))
    for _ in range(12):  # they push the mouse to the lower edge
        desk.pc._spot, desk.pc.late, desk.pc.touched = (desk.pc._spot[0], min(790, desk.pc._spot[1] + 70)), [], time.monotonic()
        desk.rest(0.02)
    desk.until(lambda: any("took over" in x for x in desk.agent.history), 5)
