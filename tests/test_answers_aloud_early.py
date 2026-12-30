"""In the whole app: what is said while the model still writes, and what has to wait until it was checked."""
import time

import pytest

from flugs import speak
from tests.whole_app import App, Pc, Thing, act, running

LONG = "The West sold the most, with 93. The South comes next with 81. The North has 64, and the East is last."


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as start:
        yield start


@pytest.fixture
def heard(monkeypatch):
    out = []
    monkeypatch.setattr(speak.Talker, "going", lambda self, text: out.append(("going", text, time.monotonic())))
    monkeypatch.setattr(speak.Talker, "say", lambda self, text, voice="": out.append(("say", text, time.monotonic())))
    hush = speak.Talker.hush
    monkeypatch.setattr(speak.Talker, "hush", lambda self: (out.append(("hush", "", time.monotonic())), hush(self)))
    return out


def sheet():
    return Pc(App(1, "Sales - Excel", "excel.exe", [Thing("text", "Total 296", (40, 100, 200, 130)), Thing("button", "Save", (40, 200, 120, 230))]))


def slowly(desk):
    desk.server.size, desk.server.pause = 8, 0.04


def test_the_answer_to_a_question_is_said_while_it_is_written(start, heard):
    desk = start(sheet(), lambda _: act({"do": "done", "text": LONG}), speak="voice")
    slowly(desk)
    desk.ask("Which region sold the most?", aloud=True)
    kinds = [k for k, *_ in heard if k != "hush"]
    assert kinds[0] == "going" and kinds[-1] == "say" and heard[-1][1] == LONG
    first = next(t for k, x, t in heard if k == "going" and speak.whole_sentences(x))
    assert heard[-1][2] - first > 0.2


def test_whoever_types_hears_nothing(start, heard):
    desk = start(sheet(), lambda _: act({"do": "done", "text": LONG}), speak="voice")
    slowly(desk)
    desk.ask("Which region sold the most?")
    assert not [x for x in heard if x[0] != "hush"]


def test_after_work_the_answer_waits_until_it_is_whole(start, heard):
    desk = start(sheet(), [act({"do": "click", "id": 1}, {"do": "done", "text": LONG}), act({"do": "done", "text": LONG}), act({"do": "done", "text": LONG})], speak="voice")
    slowly(desk)
    desk.ask("Save it and tell me which region sold the most", aloud=True)
    assert not [x for x in heard if x[0] == "going"] and [x for x in heard if x[0] == "say"]


def test_a_stop_in_the_middle_of_it_makes_her_quiet(start, heard):
    desk = start(sheet(), lambda _: act({"do": "done", "text": LONG}), speak="voice")
    slowly(desk)
    desk.say("Which region sold the most?")
    desk.until(lambda: any(k == "going" for k, *_ in heard))
    desk.agent.stop()
    desk.finish()
    last = max(i for i, x in enumerate(heard) if x[0] == "going")
    assert any(k == "hush" for k, *_ in heard[last:]) and not [x for x in heard if x[0] == "say" and x[1] == LONG]
