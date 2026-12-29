"""A drag that the model wrote in a way of its own was skipped without a word, and the next steps went on: Paint got every
shape and colour chosen, and no walls."""
import pytest

from flugs import forgive
from flugs.brain import ActionParser, read_short
from flugs.executor import validate


def read(text: str):
    p = ActionParser()
    return [*p.feed(text), *p.finish()], p.broken


BOX = {"do": "drag", "x": 300, "y": 450, "to_x": 600, "to_y": 750}


@pytest.mark.parametrize("line", ["drag 300,450 600,750", "drag 300 450 600 750", "drag 300,450 to 600,750", "drag 300, 450, 600, 750", "drag (300,450) (600,750)",
                                  "drag [300,450] [600,750]", "drag [[300,450],[600,750]]", "drag 300,450 -> 600,750", "drag from 300,450 to 600,750", "drag 300,450 → 600,750"])
def test_short_drags(line):
    actions, broken = read(f"click 5\nclick 8\n{line}\nclick 6\nlook\n")
    assert [a["do"] for a in actions] == ["click", "click", "drag", "click", "look"] and actions[2] == BOX and not broken
    validate(actions[2])


@pytest.mark.parametrize("more", [{"from": [300, 450], "to": [600, 750]}, {"start": [300, 450], "end": [600, 750]}, {"x": 300, "y": 450, "to": [600, 750]},
                                  {"x": 300, "y": 450, "x2": 600, "y2": 750}, {"x1": 300, "y1": 450, "x2": 600, "y2": 750}, {"from_x": 300, "from_y": 450, "to_x": 600, "to_y": 750},
                                  {"from": {"x": 300, "y": 450}, "to": {"x": 600, "y": 750}}, {"start_coordinate": [300, 450], "coordinate": [600, 750]}])
def test_other_names_for_the_ends(more):
    action = forgive.action({"do": "drag", **more})
    validate(action)
    assert {k: action.get(k) for k in BOX} == BOX


def test_a_line_through_many_places_and_two_controls():
    assert read_short("drag 100,200 300,200 300,400 100,200") == {"do": "drag", "points": [[100, 200], [300, 200], [300, 400], [100, 200]]}
    assert read_short("drag 12 15") == {"do": "drag", "id": 12, "to_id": 15}


@pytest.mark.parametrize("line", ["drag 300,450", "drag 300,450 600", "drag 12 onto the basket 15", "move 300,450 fast", "draw [[1,2],[3,4]]", "zoom 500,300 3 more"])
def test_what_cannot_be_read_ends_the_reply_and_is_told(line):
    actions, broken = read(f"click 5\n{line}\nclick 6\n")
    assert [a["do"] for a in actions] == ["click"] and broken == line


@pytest.mark.parametrize("words", ["I'll drag the shape next.", "Drag the corner to make it bigger", "Place the roof on top, then the door.", "point by point"])
def test_ordinary_words_are_still_only_words(words):
    actions, broken = read(f"{words}\nclick 5\n")
    assert [a["do"] for a in actions] == ["click"] and not broken
