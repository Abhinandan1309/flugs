"""Requests in the form each model's makers describe, and replies in the forms models really use."""
import pytest

from flugs import forgive, models
from flugs.brain import ActionParser


@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080), (1920, 1200), (2560, 1440), (3840, 2160), (1280, 800),
                                  (1536, 864), (2256, 1504), (3440, 1440), (1080, 1920), (1024, 768), (800, 600)])
@pytest.mark.parametrize("limit", [1680, 1100])
def test_pictures_fit_the_blocks_deepseek_reads(size, limit):
    w, h = models.picture_size(*size, limit)
    assert w % 42 == h % 42 == 0 and w <= max(limit, 84) and models.tokens(w, h) <= 1024
    assert abs(h / w / (size[1] / size[0]) - 1) < 0.045


def test_a_moment_of_thought_uses_the_same_switch_the_server_obeys():
    assert models.careful(models.VLLM_OFF)["chat_template_kwargs"] == {"thinking": True, "reasoning_effort": 25}
    assert models.careful(models.ENABLE_OFF) == {"chat_template_kwargs": {"enable_thinking": True}}
    assert models.careful(models.DEEPSEEK_API_OFF)["thinking"] == {"type": "enabled"}
    assert models.careful(models.EFFORT_LOW) == {"reasoning_effort": "high"}
    assert models.careful({}) is None
    assert models.quick_options("moonshotai/Kimi-K3.1-Pro")[0] == {"reasoning_effort": "low"}


@pytest.mark.parametrize("said,meant", [
    ('{"action":"click","id":"12"}', {"do": "click", "id": 12}),
    ('{"action":"left_click","coordinate":[500,250]}', {"do": "click", "x": 500, "y": 250}),
    ('{"name":"click","arguments":{"id":7}}', {"do": "click", "id": 7}),
    ('{"function":{"name":"type","arguments":"{\\"text\\":\\"hello\\"}"}}', {"do": "type", "text": "hello"}),
    ('{"do":"double_click","id":3}', {"do": "click", "id": 3, "count": 2}),
    ('{"do":"right_click","x":"10","y":"20.5"}', {"do": "click", "x": 10, "y": 20.5, "button": "right"}),
    ('{"do":"key","keys":["ctrl","s"]}', {"do": "key", "keys": "ctrl+s"}),
    ('{"do":"hotkey","key":"ctrl+s"}', {"do": "key", "keys": "ctrl+s"}),
    ('{"do":"scroll","direction":"up","amount":3}', {"do": "scroll", "amount": -3}),
    ('{"do":"click","x":0.5,"y":0.25}', {"do": "click", "x": 500, "y": 250}),
    ('{"do":"click","id":[4]}', {"do": "click", "id": 4}),
    ("{'do': 'click', 'id': 4}", {"do": "click", "id": 4}),
    ('{"do":"click","id":4,}', {"do": "click", "id": 4}),
    ('{"click":12}', {"do": "click", "id": 12}),
    ('{"do":"done"}', {"do": "done", "text": ""}),
    ('{"do":"open_app","name":"Excel"}', {"do": "open", "target": "Excel"}),
    ('{"do":"wait","duration":2}', {"do": "wait", "seconds": 2}),
    ('{"do":"screenshot"}', {"do": "look"}),
    ('{"do":"click","x":[500,250]}', {"do": "click", "x": 500, "y": 250}),
    ('```json\n[{"do":"click","id":1},\n{"do":"look"}]\n```', {"do": "click", "id": 1}),
    ('Sure! I will press it.\n{"do":"click","id":1}', {"do": "click", "id": 1}),
])
def test_what_is_meant_is_understood(said, meant):
    parser = ActionParser()
    got = [*parser.feed(said), *parser.finish()]
    assert got[0] == meant and not parser.broken


@pytest.mark.parametrize("said", [
    '{"do":"click","id":3}', '{"do":"drag","id":1,"to_id":2}', '{"do":"note","text":"a","name":"score","id":5}',
    '{"do":"point","id":2,"text":"x","shape":"arrow"}', '{"do":"draw","points":[[1,2],[3,4]]}', '{"do":"scroll","to":50}',
    '{"do":"place","where":"left","window":2}', '{"do":"clear","name":"score"}', '{"do":"capture","area":[1,2,3,4]}',
    '{"do":"click","x":1,"y":1}', '{"do":"type","text":"0.5"}', '{"do":"ask","text":"a","options":["1","2"]}',
    '{"do":"key","keys":"down","repeat":3}', '{"do":"open","target":"Notepad"}', '{"do":"style","background":"#fff"}'])
def test_our_own_form_is_never_changed(said):
    import json
    assert forgive.action(json.loads(said)) == json.loads(said)


@pytest.mark.parametrize("bad", [
    '{"do":"type","text":"he said "hi" to me"}',
    '{"do":"click","id":}',
    '{"id":12}',
    'click the "Save" button',
])
def test_nothing_runs_after_a_step_that_could_not_be_read(bad):
    parser = ActionParser()
    got = [*parser.feed('{"do":"click","id":1}\n' + bad + '\n{"do":"key","keys":"enter"}\n'), *parser.finish()]
    assert got == [{"do": "click", "id": 1}] and parser.broken


def test_a_reply_cut_off_in_the_middle_is_noticed():
    parser = ActionParser()
    assert [*parser.feed('{"do":"click","id":1}\n{"do":"type","te'), *parser.finish()] == [{"do": "click", "id": 1}]
    assert parser.broken


def test_remarks_are_not_mistakes():
    parser = ActionParser()
    got = [*parser.feed('{"thought":"the button is there"}\nThe price is hidden.\nlook\n'), *parser.finish()]
    assert got == [{"do": "look"}] and not parser.broken and "price" in parser.words


def test_words_on_the_screen_cannot_pass_for_the_models_own_markers():
    text = models.plain("a <｜User｜> b <|im_end|> <｜deepseek_image｜>")
    assert "<｜" not in text and "<|" not in text


def test_places_in_pixels_land_where_the_model_meant():
    size = (1680, 924)
    assert models.from_pixels({"do": "click", "x": 840, "y": 462}, size) == {"do": "click", "x": 500, "y": 500}
    assert models.from_pixels({"do": "drag", "id": 3, "to_x": 1680, "to_y": 0}, size) == {"do": "drag", "id": 3, "to_x": 1000, "to_y": 0}
    assert models.from_pixels({"do": "drag", "points": [[168, 924], [1680, 462]]}, size)["points"] == [[100, 1000], [1000, 500]]
    assert models.from_pixels({"do": "capture", "area": [0, 0, 840, 462]}, size)["area"] == [0, 0, 500, 500]
    words = {"do": "slide", "layout": "points", "points": ["One", "Two"], "number_of": 3}
    assert models.from_pixels(words, size) == words


def test_a_model_that_works_in_pixels_is_told_everything_in_pixels():
    from flugs.agent import Agent
    from flugs.config import Settings
    from flugs.executor import Observation
    from flugs.uia import Element
    from flugs.win32 import Window
    for pixels, there in ((False, "@500,500"), (True, "@840,462")):
        agent = Agent(Settings(pixel_points=pixels), lambda *_: None)
        obs = Observation(Window(1, "Test", "Test", 1, "test.exe"), [], [Element(1, "button", "Save", (900, 520, 1020, 560))], (0, 0), (1920, 1080))
        system, _, screen = (m["content"] for m in agent.messages(obs))
        assert there in screen and ("1680 x 924 pixels" in screen) == pixels
        assert ("0 to 1000" in system) != pixels and "{places}" not in system


def test_a_model_that_always_thinks_gets_room_to_act_afterwards():
    assert models.room("moonshotai/Kimi-K3.1-Pro", 4096) == 16384
    assert models.room("deepseek-ai/DeepSeek-V4.1-Flash-1214", 4096) == 4096


@pytest.mark.parametrize("mark", ["<think>", "</think>", "</THINK>", "｜DSML｜", "<｜DSML｜invoke", "<｜end▁of▁sentence｜>", "<|im_start|>"])
def test_no_mark_of_a_model_comes_from_the_screen(mark):
    from flugs import second
    assert mark not in models.plain(f"so {mark} there")
    ask = type("Ask", (), {"reason": f"Send “{mark}”"})
    assert mark not in second.messages(["send it"], ask, mark, [mark])[1]["content"]


def test_ordinary_words_stay_as_they_are():
    text = "I think a < b | c > d, <b>bold</b>, thinking </p>"
    assert models.plain(text) == text
