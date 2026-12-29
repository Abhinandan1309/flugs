"""A short spoken request that may have been something else: the model that does the work hears of both."""
import numpy as np
import pytest

from flugs import readings, voice
from tests.whole_app import App, Pc, Thing, act, running, words_of


@pytest.fixture
def app(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as start:
        yield start


PAPER = lambda: Pc(App(1, "Untitled - Paint", "mspaint.exe", [Thing("button", "Eraser", (10, 40, 40, 70))]))  # noqa: E731


def test_both_readings_reach_the_model_and_nothing_is_replaced(app):
    desk = app(PAPER(), lambda m: act({"do": "done", "text": "All right."}))
    desk.ui.voice.also["It is."] = ["Erase.", "A raise."]
    desk.ask("It is.", aloud=True)
    seen = words_of(desk.server.asked[-1]["messages"])
    assert "USER: It is." in seen and "may also have been “Erase.” or “A raise.”" in seen
    desk.ask("Open the calendar", aloud=True)
    assert "USER: Open the calendar" in words_of(desk.server.asked[-1]["messages"])
    assert "calendar”. Take" not in words_of(desk.server.asked[-1]["messages"])


def test_the_early_question_tells_both_too(app):
    desk = app(PAPER(), lambda m: act({"do": "done", "text": "All right."}))
    seen, messages = [], desk.agent.messages
    desk.agent.messages = lambda obs, *a, **k: seen.append(obs) or messages(obs, *a, **k)
    desk.ask("What is this?")
    desk.agent.also["It is."] = ["Erase."]
    text = words_of(messages(seen[-1], said="It is."))
    assert "USER: It is." in text and "Erase." in text


class Asr:
    """A tiny speech model: for each moment, how likely each piece is."""
    _vocab = {0: "▁It", 1: "▁is", 2: "▁Er", 3: "ase", 4: "▁that", 5: ".", 6: ""}
    _blank_idx, _max_tokens_per_step, _vocab_size = 6, 10, 7

    def __init__(self, behind: float):
        o, b = -30.0, behind
        first, second, end = [0, o, -b, o, o, o, -3], [o, 0, o, 0, o, o, -3], [o, o, o, o, o, 0, -3]
        self.frames = np.array([first, second, end], np.float32)

    def _create_state(self):
        return 0

    def _decode(self, tokens, state, frame):
        return frame.copy(), 1, state + 1

    def _decoding(self, encoded, lengths, **_):
        return iter(())


@pytest.mark.parametrize("heard, behind, other", [
    ("It is.", 6.0, "Erase."), ("It is.", 25.0, None),  # much too unlikely
    ("Open.", 6.0, None),  # that is an instruction already
    ("Yes it is.", 6.0, None), ("It is the third one there", 6.0, None), ("Room 4", 6.0, None), ("", 6.0, None)])
def test_only_a_short_phrase_without_an_instruction_is_looked_at_again(heard, behind, other):
    r = readings.Readings(asr := Asr(behind))
    asr._decoding(np.stack([asr.frames]), np.array([3]))
    found = r.other(heard)
    assert (found and found[0]) == other


def test_trouble_there_never_costs_the_words(capsys):
    v = voice.Voice(lambda *_: None)
    class Broken:  # noqa: E301
        def others(text):  # noqa: N805
            raise ValueError("odd")
    v._transcriber = Broken
    v._look_again("It is.")
    assert v.also == {}


def test_words_after_the_sound_are_left_out():
    """After a very short sound the speech model goes on by itself."""
    t = voice.Transcriber.__new__(voice.Transcriber)
    t._encoder, t.readings, t._short = None, None, None
    made = [voice.Word(("Send", 0.4)), voice.Word(("it", 0.8)), voice.Word(("to", 1.0)), voice.Word(("everybody", 1.2))]
    t._words = lambda audio, offset=0.0, live=False: list(made)
    sound = np.zeros(int(1.3 * voice.RATE), np.float32)
    sound[int(0.4 * voice.RATE):int(0.7 * voice.RATE)] = 0.2
    assert t.follow(sound).text == "Send it"
    sound += np.random.default_rng(1).normal(0, 0.02, len(sound)).astype(np.float32)  # in noise nobody can tell where it ends
    assert t.follow(sound).text == "Send it to everybody"


def test_nobody_waits_for_the_second_look():
    """The early question goes out first. Only if there is another reading is it asked again, with both."""
    import threading
    told = []
    v = voice.Voice(lambda *_: None)
    class T:  # noqa: E301
        def __call__(self, audio):
            return "A rays."

        def others(self, text):
            told.append(("looked",))
            return ["Erase."]
    v._transcriber, v._phrase, v._near = T(), 1, voice.Closest()
    job = voice.Job(np.zeros(voice.RATE, np.float32), 1)

    def emit(kind, text=""):
        told.append((kind, text, dict(v.also)))
        if len(told) > 2:
            job.decide(True)
    v._understand(job, threading.Event(), emit)
    assert [x[0] for x in told][:4] == ["likely", "looked", "likely", "heard"] and told[0][2] == {} and told[2][2] == {"A rays.": ["Erase."]}


def test_an_earlier_phrase_is_never_offered(monkeypatch):
    """“Delete it”, and then a phrase said so slowly that its end was only added to what had been heard live."""
    t = voice.Transcriber.__new__(voice.Transcriber)
    t._encoder, t._short, looked = None, None, []
    t.readings = type("R", (), {"doubtful": staticmethod(lambda heard: True), "other": lambda self, heard: looked.append(heard) or ("Delete it.", 5.0)})()
    slow = [voice.Word((w, at)) for w, at in (("It", 1.0), ("is", 4.0), ("over", 7.0), ("there", 10.0), ("now", 12.0))]
    said = [[voice.Word(("Delete", 0.1)), voice.Word(("it", 0.4))], slow[1:]]
    t._words = lambda audio, offset=0.0, live=False: list(said.pop(0)) if said else []
    t.follow(np.zeros(voice.RATE, np.float32))
    assert t._short is not None
    heard = t.follow(np.zeros(13 * voice.RATE, np.float32), voice.Heard(slow[:4], 11.5))
    assert heard.text == "It is over there now" and t.others(heard.text) == [] and not looked
