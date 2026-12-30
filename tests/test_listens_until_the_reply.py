"""People stop to think in the middle of a sentence. While the reply is still being made, listening on costs them nothing."""
import threading
import time

import numpy as np

from flugs import agent, voice
from flugs.voice import BLOCK, RATE, Segmenter, Voice

SOUND, QUIET = np.ones(BLOCK, np.float32), np.zeros(BLOCK, np.float32)


def ends_after(free, patient=0):
    """Seconds of quiet after which the phrase is over. `free(quiet)`: whether the reply is still being made."""
    cutter = Segmenter(lambda block: bool(block[0]))
    for _ in range(40): cutter.feed(SOUND)
    for n in range(1, 200):
        cutter.free, cutter.patient = free(n * BLOCK / RATE), patient
        if cutter.feed(QUIET) is not None:
            return n * BLOCK / RATE


def test_a_phrase_ends_as_soon_as_the_reply_begins():
    assert abs(ends_after(lambda quiet: quiet < 0.8) - 0.8) < 0.07


def test_without_an_early_reply_nothing_takes_longer():
    assert abs(ends_after(lambda quiet: False) - 0.38) < 0.05


def test_a_slow_model_does_not_keep_the_microphone_waiting():
    assert abs(ends_after(lambda quiet: True) - voice.FREE) < 0.05


def test_an_unfinished_sentence_still_gets_its_longer_pause():
    assert abs(ends_after(lambda quiet: False, patient=1) - 0.9) < 0.05


def test_whoever_goes_on_in_time_says_one_sentence():
    cutter = Segmenter(lambda block: bool(block[0]))
    for _ in range(40): cutter.feed(SOUND)
    for _ in range(round(0.7 * RATE / BLOCK)):
        cutter.free = True
        assert cutter.feed(QUIET) is None
    assert cutter.feed(SOUND) is None and not cutter.free and cutter.count == 1


class Slow:
    """A model that begins its reply when it's told to."""
    def __init__(self, reply=True): self.go, self.reply = threading.Event(), reply
    def stream(self, messages, **_):
        yield ""  # it thinks
        self.go.wait(5)
        if not self.reply: raise OSError("gone")
        yield '{"do":'


def early(brain, text="open the report"):
    it = agent.Agent.__new__(agent.Agent)
    it._unasked, it.state = "", agent.IDLE
    it._guess = agent.Guess(brain, text, None, [{"content": ""}])
    return it


def test_the_reply_counts_as_begun_with_its_first_words():
    brain = Slow(); it = early(brain)
    time.sleep(0.05)
    assert it.making("open the report") is True
    brain.go.set(); time.sleep(0.1)
    assert it.making("open the report") is False


def test_a_broken_connection_does_not_keep_anyone_waiting():
    brain = Slow(reply=False); it = early(brain); brain.go.set(); time.sleep(0.1)
    assert it.making("open the report") is False


def test_other_words_are_not_being_answered():
    brain = Slow(); it = early(brain)
    assert it.making("open the letter") is None
    it.no_guess("open the letter")
    assert it.making("open the letter") is False
    it.state = agent.WORKING
    assert it.making("close it") is False
    brain.go.set()


def test_the_question_may_still_be_on_its_way_for_a_moment():
    ear = Voice(lambda *_: None); ear.answering = lambda text: None
    ear._likely = "save it", time.monotonic()
    assert ear._being_answered("save it") and not ear._being_answered("save")
    ear._likely = "save it", time.monotonic() - 0.2
    assert not ear._being_answered("save it")


def test_a_button_named_as_it_is_on_the_screen_is_never_asked_about(monkeypatch):
    from flugs import instant
    from flugs.uia import Element
    from types import SimpleNamespace as N
    it = agent.Agent.__new__(agent.Agent)
    it._repeat, it.index = (None, 0.0), N(sure=lambda name: "Calculator" if name == "calculator" else None)
    monkeypatch.setattr(agent.Agent, "_moves", lambda *_: None)
    obs = N(window=N(process="x.exe", title="X", hwnd=1, cls=""), monitors=(), elements=[Element(1, "button", "Save", (0, 0, 9, 9)), Element(2, "button", "Next", (0, 0, 9, 9)), Element(3, "button", "Next", (9, 9, 19, 19))])
    asks = lambda text: not it._needs_no_model(text, obs)
    assert not asks("click the save button") and not asks("open calculator") and not asks("scroll down")
    assert asks("click the next button") and asks("click the send button") and asks("open the letter from Ben") and asks("save this page and tell me")
