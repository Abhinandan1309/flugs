"""Replies that a real model wrote, and that were thrown away though it was clear what was meant."""
import pytest

from flugs.brain import ActionParser, right_form
from flugs.executor import validate


def read(text, size=3):
    parser, out = ActionParser(), []
    for i in range(0, len(text), size):
        out += parser.feed(text[i:i + size])
    return out + list(parser.finish()), parser.broken


CALL = "<｜DSML｜ calls>\n<｜DSML｜ invoke name=\"do\":\"drag\",\"x\":500,\"y\":660,\"to_x\":570,\"to_y\":735}</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>"
NATIVE = '<｜DSML｜calls>\n<｜DSML｜invoke name="click">\n<｜DSML｜parameter name="id" string="false">17</｜DSML｜parameter>\n</｜DSML｜invoke>\n' \
         '<｜DSML｜invoke name="type">\n<｜DSML｜parameter name="text" string="true">Hello 5</｜DSML｜parameter>\n</｜DSML｜invoke>\n</｜DSML｜calls>'


@pytest.mark.parametrize("size", [1, 7, 1000])
@pytest.mark.parametrize("text, meant", [
    ('{"do":"done":[1]}', [{"do": "plan", "done": [1]}]),
    ('{"do":"done":[3],"keep":["Tracker: 12 projects"]}', [{"do": "plan", "done": [3], "keep": ["Tracker: 12 projects"]}]),
    ('{"do":"done":[3,4],"text":"Created the deck."}', [{"do": "plan", "done": [3, 4]}, {"do": "done", "text": "Created the deck."}]),
    ('{"do":"click","id":17"}', [{"do": "click", "id": 17}]),
    ('{"do":"click","id":135"}\n{"do":"key","keys":"enter"}', [{"do": "click", "id": 135}, {"do": "key", "keys": "enter"}]),
    ('{"do":"drag","x":10","y":20", "to_x":30","to_y":40"}', [{"do": "drag", "x": 10, "y": 20, "to_x": 30, "to_y": 40}]),
    ('{"do":"click":12}', [{"do": "click", "id": 12}]),
    ('{"do":"type":"hello","enter":true}', [{"do": "type", "text": "hello", "enter": True}]),
    (CALL, [{"do": "drag", "x": 500, "y": 660, "to_x": 570, "to_y": 735}]),
    (NATIVE, [{"do": "click", "id": 17}, {"do": "type", "text": "Hello 5"}]),
])
def test_they_are_understood(text, meant, size):
    got, broken = read(text, size)
    assert got == meant and not broken
    for a in got:
        validate(dict(a))


@pytest.mark.parametrize("text", ['{"do":"type","text":"ratio 4:5"}', '{"do":"type","text":"he said \\"id\\":17\\" twice"}', '{"do":"note","text":"size: 12"}'])
def test_text_with_colons_and_quotes_is_left_alone(text):
    import json
    assert read(text)[0] == [json.loads(text)]


def test_half_an_action_is_still_refused():
    got, broken = read('{"do":"click","id":}\n{"do":"key","keys":"enter"}')
    assert got == [] and broken


def test_the_model_never_reads_numbers_in_quotes():
    from flugs.agent import _short
    assert _short({"do": "click", "id": 17, "button": None}) == "click id=17" and _short({"do": "type", "text": "17"}) == "type text='17'"


@pytest.mark.parametrize("broken, form", [
    ('{"do":"drag","x":5 0,', '{"do":"drag"'), ('{"do":"type","text":"he said "no""}', '{"do":"type","text":"hello"}'), ('{"do":"click","id":}', '{"do":"click","id":12}'),
    ('<calls> what', '{"do":"click","id":12}'), ("", '{"do":"click","id":12}')])
def test_the_model_is_shown_how_that_action_is_written(broken, form):
    assert form in right_form(broken) and "  shape" not in right_form(broken) and len(right_form(broken)) < 260


def test_the_short_way_has_its_own_form():
    assert right_form("click id= 12 ,", True).startswith("Write it like this: click ") and '"do"' not in right_form("click", True)
