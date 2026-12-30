"""An answer is said while the model still writes it, without a gap and without saying what turns out to be wrong."""
import time

import numpy as np
import pytest

from flugs import hadley, speak
from flugs.brain import ActionParser
from tests.test_hadley import Speaker, her  # noqa: F401


SAY = speak.Talker.say  # other tests get one that is silent


@pytest.mark.parametrize("text, said", [
    ("The West sold the most, with 93. The South", "The West sold the most, with 93."), ("The West sold the most, with 93.", ""),
    ("Dr. Rao wrote to you about the budget. She", "Dr. Rao wrote to you about the budget."), ("It costs about 3.5 million. That", "It costs about 3.5 million."),
    ("Yes. It is", ""), ("Yes. It is on the second page. And", "Yes. It is on the second page."), ("See No. 5 in the long list of", ""),
    ("First line is a title\nThe second one ends. And", ""), ("", ""), ("He said “it is finished.” Then", "He said “it is finished.”"),
])
def test_only_finished_sentences_are_said(text, said):
    assert speak.whole_sentences(text) == said


@pytest.mark.parametrize("reply", ['{"do":"done","text":"The \\"West\\" sold most. The South is next."}', 'done "The \\"West\\" sold most. The South is next."\n'])
@pytest.mark.parametrize("size", [1, 5, 200])
def test_an_answer_comes_in_pieces_and_then_whole(reply, size):
    parser, got = ActionParser(early=True), []
    for i in range(0, len(reply), size):
        got += parser.feed(reply[i:i + size])
    got += parser.finish()
    assert got[-1] == {"do": "done", "text": 'The "West" sold most. The South is next.'}
    assert got[:-1] and all(x["more"] and got[-1]["text"].startswith(x["text"]) for x in got[:-1])


def test_typing_is_not_taken_for_an_answer():
    parser = ActionParser(early=True)
    got = [x for ch in '{"do":"type","text":"done well. This is a longer text to be typed"}{"do":"done","text":"It is typed now. Good."}' for x in parser.feed(ch)]
    assert [x["do"] for x in got if not x.get("more")] == ["type", "done"]
    assert "so_far" not in got[-1] and got[-1]["text"] == "It is typed now. Good."


class Sentences:
    """Her model: a second of quiet around each sentence, as it comes."""
    def __init__(self):
        self.asked = []

    def stream(self, text, voice):
        self.asked.append((text, time.monotonic()))
        return self

    def __enter__(self):
        return iter([np.zeros(12000, np.float32), np.full(24000, 0.5, np.float32), np.zeros(24000, np.float32)])

    def __exit__(self, *_): ...


def test_sentences_follow_each_other_with_a_short_rest(her):  # noqa: F811
    her = her([])
    her._tts, rest = Sentences(), iter(["", "", "And the second.", None])
    assert her.say("The first.", lambda: False, more=lambda: next(rest))
    heard = np.concatenate(Speaker.kept)
    loud = np.flatnonzero(heard > 0.4)
    assert len(loud) == 48000 and [t for t, _ in her._tts.asked] == ["The first.", "And the second."]
    assert np.diff(loud).max() / 24000 == pytest.approx(hadley.BETWEEN, abs=0.12)
    assert not her.breaks and her.ahead == hadley.AHEAD


def test_waiting_for_words_is_no_fault_of_the_pc(her):  # noqa: F811
    her = her([])
    her._tts, until = Sentences(), time.monotonic() + 0.6
    words = iter(["And the second.", None])
    assert her.say("The first.", lambda: False, more=lambda: "" if time.monotonic() < until else next(words))
    assert not her.gaps and not her.breaks and her.ahead == hadley.AHEAD


@pytest.fixture
def talker(monkeypatch):
    monkeypatch.setattr(speak.Talker, "say", SAY)
    t = speak.Talker()
    t.by, t.heard = "hadley", []
    monkeypatch.setattr(hadley.Hadley, "usable", True)

    def say(text, over, held=None, more=lambda: None):
        while text is not None and not over():
            if text:
                t.heard.append(text)
            time.sleep(0.005)
            text = more()
        return True
    monkeypatch.setattr(t.hadley, "say", say)
    monkeypatch.setattr(t, "_same_loudspeakers", lambda: True)
    return t


def wait(what):
    end = time.monotonic() + 5
    while not what():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.005)


def test_nothing_is_said_twice_or_left_out(talker):
    whole = "The West sold the most, with 93. The South comes next with 81. The North has 64."
    for i in range(0, len(whole), 6):
        talker.going(whole[:i])
        if i == 60:
            wait(lambda: talker.heard)
    talker.say(whole)
    wait(lambda: not talker.saying and talker._queue.empty())
    assert " ".join(talker.heard) == whole and len(talker.heard) >= 2
    assert talker.mine("the south comes next") and talker.mine("the north has 64")


def test_what_was_taken_back_is_silent_and_the_next_answer_is_whole(talker):
    talker.going("The West sold the most, with 93. The")
    wait(lambda: talker.heard)
    talker.hush()
    wait(lambda: not talker.saying)
    talker.say("The East sold the most.")
    wait(lambda: len(talker.heard) == 2)
    assert talker.heard[-1] == "The East sold the most."


def test_an_error_in_the_middle_of_an_answer_is_said(talker):
    talker.going("The West sold the most, with 93. The")
    talker.say("The model server doesn't answer.")
    wait(lambda: len(talker.heard) == 2)
    assert talker.heard[-1] == "The model server doesn't answer."


def test_she_does_not_wait_forever_for_the_rest(talker, monkeypatch):
    monkeypatch.setattr(speak, "UNWRITTEN", 0.1)
    talker.going("The West sold the most, with 93. The")
    wait(lambda: talker.heard)
    wait(lambda: not talker.saying)
