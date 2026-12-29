"""What comes in damaged: a settings file that somebody edited by hand or that broke, and replies with bits missing.
Nothing may break on it. The seeds are fixed, and the text that broke something is shown."""
import json
import random

import pytest

from flugs import executor
from flugs.brain import ActionParser
from flugs.config import Settings
from flugs.ui import SettingsDialog
from tests.whole_app import QUICK, App, Pc, Thing, act, running


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


NONSENSE = {
    "servers": [[1, None, "x"], [{}], [{"model": 5, "server_url": None}], [{"server_url": "http://127.0.0.1:1/v1"}]], "click_shift": [[], [1], ["a", "b"], [None, 3], [1, 2, 3]],
    "memory": [[1, None], [{"a": 1}]], "extra_body": [{"chat_template_kwargs": 7}, {"": None}], "review_seconds": [-5.0], "max_tokens": [0, -1], "max_steps": [0], "frame_width": [0, -40],
    "card_background": ["banana", ""], "card_text": ["#12"], "pointer_speed": ["warp"], "speak": ["loudly"], "shortcut": ["ctrl+", "🙂"], "model_speed": [""], "temperature": [-1.0], "model": [""],
}


@pytest.mark.parametrize("name, value", [(k, v) for k, values in NONSENSE.items() for v in values], ids=lambda x: x if isinstance(x, str) and x.isascii() else json.dumps(x)[:30])
def test_the_app_starts_and_works_with_nonsense_in_the_settings_file(start, tmp_path, name, value):
    file = tmp_path / "damaged.json"
    file.write_text(json.dumps({**QUICK, name: value}), "utf-8")
    notes = App(0x7F000001, "Notes", "notes.exe", [Thing("button", "Save", (100, 100, 200, 140))])
    desk = start(Pc(notes), [act({"do": "click", "x": 150, "y": 150}, {"do": "look"})], loaded=Settings.load(file))
    desk.ui._menu()
    for menu in desk.ui._menu().children():
        getattr(menu, "aboutToShow", None) and menu.aboutToShow.emit()
    SettingsDialog(desk.ui.settings).deleteLater()
    if value != "":  # without a model it can only say so
        desk.ask("keep what is written there")
        assert desk.pc.did("click") == ["Save"], desk.told("error", "info")


WRITTEN = ['{"do":"click","id":3}', '{"do":"type","text":"hello {x} [y] \\"q\\""}', "click 12 right", 'type "a\\nb"', "scroll -5 12", "key down x3", '{"do":"drag","points":[[1,2],[3,4]]}', 'done "ok"',
           "```json", "<think>hm</think>", '{"do":"wait","for":"Save"}', "{'do': 'click', 'id': 4}", "click(5)", '{"action":"click","coordinate":[1,2]}', '[{"do":"look"},{"do":"done","text":"x"}]',
           '{"do":"plan","steps":["Open it","Read it"]}', "I will click it now.", '<tool_call>{"name":"type","arguments":{"text":"x"}}</tool_call>']
LETTERS = '{}[]",:\\\n \'0159-.<>()|`“”é\u200b\x00ndoclktype'


def damaged(r: random.Random) -> str:
    out = []
    for _ in range(r.randint(1, 4)):
        s = list(r.choice(WRITTEN))
        for _ in range(r.randint(0, 5)):
            i, how = r.randrange(len(s) + 1), r.random()
            if how < 0.35:
                s.insert(i, r.choice(LETTERS))
            elif how < 0.7 and s:
                del s[min(i, len(s) - 1)]
            elif s:
                j = r.randrange(len(s))
                s[i:i] = s[j:j + r.randint(1, 9)]
        out.append("".join(s))
    return "\n".join(out)


def understood(pieces) -> list[dict]:
    parser = ActionParser()
    return [a for piece in pieces for a in parser.feed(piece)] + list(parser.finish())


@pytest.mark.filterwarnings("ignore::SyntaxWarning")
@pytest.mark.parametrize("block", range(4))
def test_a_damaged_reply_means_the_same_however_it_arrives_and_never_breaks_anything(block):
    for seed in range(block * 400, block * 400 + 400):
        r = random.Random(seed)
        text, pieces, i = damaged(r), [], 0
        while i < len(text):
            pieces.append(text[i:i + (n := r.randint(1, 7))])
            i += n
        try:
            whole = understood([text])
            assert understood(pieces) == whole, "it depends on how the pieces fall"
            for action in whole:
                try:
                    executor.validate(action)
                except (ValueError, executor.ActionFailed):
                    pass  # the model is told what is wrong
        except Exception as wrong:
            raise AssertionError(f"seed {seed}, reply {text!r}: {type(wrong).__name__}: {wrong}") from wrong


@pytest.mark.parametrize("reply", ['{{"name""type"}}', '[{[1]: 2}]'])
def test_a_reply_that_looks_like_python_but_is_nothing_is_passed_over(reply):
    assert understood([reply + "\n", 'done "ok"\n'])[-1] == {"do": "done", "text": "ok"}
