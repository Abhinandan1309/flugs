"""Listening to one person: whose voice it is decides, a quieter one is judged more strictly, and nobody is cut off."""
import numpy as np
import pytest

from flugs import voice, who
from flugs.voice import Closest, Heard, Word

R = 16000


def tones(kind, seconds, level=0.1):
    """Two made-up voices: the stand-in recogniser below only looks at their pitch."""
    t = np.arange(int(seconds * R)) / R
    return (level * np.sin(2 * np.pi * {"a": 150, "b": 260}[kind] * t) * (1 + 0.3 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def recogniser(audio):
    if len(audio) < 0.6 * R:
        return None
    power = np.abs(np.fft.rfft(audio))
    peak = np.fft.rfftfreq(len(audio), 1 / R)[int(np.argmax(power))]
    return np.array([1.0, 0.0]) if peak < 200 else np.array([0.0, 1.0])


def phrase(*parts):
    """parts: (who, words, level, silence before). Each word takes 0.4 s."""
    sound, words, at = [], [], 0.0
    for kind, said, level, gap in parts:
        sound.append(np.zeros(int(gap * R), np.float32))
        at += gap
        for w in said.split():
            words.append(Word((w, at)))
            sound.append(tones(kind, 0.4, level))
            at += 0.4
    audio = np.concatenate([*sound, np.zeros(int(0.3 * R), np.float32)])
    return Heard(words, len(audio) / R), audio


def text(near, *parts, learn=True):
    return " ".join(w for w, _ in near.words(*phrase(*parts), learn))


@pytest.fixture
def near():
    c = Closest(recogniser)
    for _ in range(2):
        assert text(c, ("a", "open the monthly report", 0.1, 0.1)) == "open the monthly report"
    return c


def test_somebody_equally_loud_is_left_out(near):
    assert text(near, ("b", "what about lunch today", 0.1, 0.1)) == ""
    assert text(near, ("a", "save it on the desktop", 0.1, 0.1), ("b", "are you coming", 0.1, 0.3)) == "save it on the desktop"


def test_the_person_may_speak_softly_or_trail_off(near):
    assert text(near, ("a", "and close the window", 0.035, 0.1)) == "and close the window"
    assert text(near, ("a", "send the file", 0.1, 0.1), ("a", "to the team", 0.03, 0.2)) == "send the file to the team"


def test_far_quieter_words_need_the_persons_own_voice(near):
    assert text(near, ("a", "send the file", 0.1, 0.1), ("b", "no use at all today", 0.03, 0.0)) in ("send the file", "send the file no")  # somebody else, without any silence: at most the first word slips in
    assert text(near, ("b", "he left", 0.03, 0.1)) == ""  # too short to tell the voice, but far too quiet for them
    assert text(near, ("a", "and close the window", 0.03, 0.1)) == "and close the window"  # the person themselves, turned away
    assert text(near, ("a", "find", 0.1, 0.1), ("a", "a", 0.025, 0.0), ("a", "folder for it", 0.1, 0.0)) == "find a folder for it"  # everybody says one small word softly


def test_somebody_clearly_louder_takes_over(near):
    assert text(near, ("b", "let me try this now", 0.25, 0.1)) == "let me try this now"
    assert text(near, ("b", "open the calendar please", 0.25, 0.1)) == "open the calendar please"


def test_after_a_while_anybody_can_be_the_next(near):
    for _ in range(int(50 * R / 1024)):
        near.near(np.zeros(1024, np.float32), False, False)
    assert near.print is None and text(near, ("b", "show me the numbers", 0.08, 0.1)) == "show me the numbers"


def test_with_nobody_known_the_louder_one_counts():
    assert text(Closest(recogniser), ("a", "find the receipt from march", 0.12, 0.1), ("b", "see you later", 0.05, 0.3)) == "find the receipt from march"


def test_nothing_is_lost_without_the_model(monkeypatch, tmp_path):
    assert who.load(tmp_path / "missing.onnx") is None
    (tmp_path / "bad.onnx").write_bytes(b"no")
    assert who.load(tmp_path / "bad.onnx") is None
    c = Closest(None)
    assert text(c, ("a", "open the monthly report", 0.1, 0.1)) == "open the monthly report"


def test_words_without_times_pass_untouched(near):
    h = Heard([Word(("hello", 0.0)), Word(("there", 0.0))], 1.0)
    assert [w for w, _ in near.words(h, tones("b", 1.0))] == ["hello", "there"]


@pytest.mark.skipif(not who.FILE.is_file(), reason="the voice model isn't here")
def test_the_real_model_gives_a_direction_and_refuses_scraps():
    w = who.load()
    v = w(np.random.default_rng(1).normal(0, 0.05, 2 * R).astype(np.float32))
    assert v.ndim == 1 and np.linalg.norm(v) == pytest.approx(1, abs=1e-3) and w(np.zeros(4000, np.float32)) is None
    assert np.isfinite(w(np.zeros(2 * R, np.float32))).all()


@pytest.mark.parametrize("said,shown", [
    ("Open Nack chat.", "Open Knack Chat."), ("Message Pria Ragavan", "Message Priya Raghavan"), ("Open graphana", "Open Grafana"), ("switch to Kimmy", "switch to Kimi"),
    ("write it to the right people", "write it to the right people"), ("send it now", "send it now"), ("the lines are too long", "the lines are too long"), ("what is the weather", "what is the weather")])
def test_names_that_sound_alike_are_put_right_and_words_are_left(said, shown):
    names = voice.Names(["Knack Chat", "Priya Raghavan", "Grafana", "Kimi", "Send", "Right", "Reader", "Weather", "Lens"])
    unsure = {"Nack", "chat.", "Pria", "Ragavan", "graphana", "Kimmy"}
    words = []
    for w in said.split():
        words.append(Word((w, 0.0)))
        words[-1].sure = w not in unsure
    assert names.mend(words) == shown


def test_a_programs_name_never_replaces_an_everyday_word():
    from flugs.everyday import everyday, spoken
    names = voice.Names(["Clock", "Send", "Click to Do", "Knack Chat"])
    for said in (["Click", "send."], ["Mute", "the", "sound."], ["Clock", "in"]):
        words = [voice.Word((w, 0.0)) for w in said]
        for w in words:
            w.sure = False
        assert names.mend(words) == " ".join(said)
    assert spoken("Microsoft Edge") == ["Microsoft Edge", "Edge"] or "Microsoft Edge" in spoken("Microsoft Edge")
    assert not spoken("Clock") and not spoken("Click to Do") and spoken("Outlook (classic)") == ["Outlook"]
    assert everyday("Click the box 3") and not everyday("Grafana")


def test_help_begins_at_the_word_that_is_not_everyday():
    t = voice.Transcriber.__new__(voice.Transcriber)
    t.expect(["Tools for UWP Apps", "Send"])
    assert " too" not in t.hints and " to" not in t.hints and " uwp" in t.hints and " send" in t.hints


# ------------------------------------------------------- somebody who cuts in, in a room that echoes

def echo(audio, fades=0.55):
    """The same sound in a hard, empty room."""
    rng = np.random.default_rng(3)
    tail = rng.normal(0, 1, int(fades * R)) * np.exp(-np.arange(int(fades * R)) * 6.9 / (fades * R))
    tail[0] = 9
    size = len(audio) + len(tail)
    return np.fft.irfft(np.fft.rfft(audio, size) * np.fft.rfft(tail / 9, size))[:len(audio)].astype(np.float32)


def syllables(seconds, seed=1):
    """Noise that comes and goes the way speech does."""
    rng = np.random.default_rng(seed)
    sound = np.zeros(int(seconds * R), np.float32)
    for at in np.arange(0, seconds - 0.3, 0.3):
        i = int(at * R)
        sound[i:i + int(0.16 * R)] = rng.normal(0, 0.1, int(0.16 * R))
    return sound


@pytest.mark.parametrize("fades, hiss, echoes", [(0, 0, False), (0, 0.01, False), (0.4, 0, True), (0.55, 0, True), (0.8, 0, True), (0.55, 0.004, True)])
def test_a_room_that_echoes_is_heard_by_how_slowly_sound_dies_away(fades, hiss, echoes):
    sound = np.concatenate([np.zeros(R // 3, np.float32), syllables(3)])
    sound = echo(sound, fades) if fades else sound
    assert voice.echoing(sound + np.random.default_rng(2).normal(0, hiss, len(sound)).astype(np.float32)) is echoes


def test_silence_and_scraps_do_not_echo():
    assert not voice.echoing(np.zeros(R, np.float32)) and not voice.echoing(np.zeros(200, np.float32))


MIX = (("a", "please open the monthly report", 0.1, 0.2), ("b", "we should have lunch now okay", 0.09, 0.0))


@pytest.mark.parametrize("known", [True, False])
def test_somebody_who_cuts_in_without_a_gap_is_left_out_where_it_echoes(monkeypatch, known):
    near = Closest(recogniser)
    if known:
        text(near, ("a", "good morning to all of you", 0.1, 0.2))
    monkeypatch.setattr(voice, "echoing", lambda audio: True)
    said = text(near, *MIX)
    assert said.startswith("please open the monthly") and "lunch" not in said and "okay" not in said


def test_one_person_in_a_room_that_echoes_loses_nothing(monkeypatch):
    monkeypatch.setattr(voice, "echoing", lambda audio: True)
    near = Closest(recogniser)
    for _ in range(3):
        assert text(near, ("a", "please open the monthly report and print it twice", 0.1, 0.2)) == "please open the monthly report and print it twice"


def test_a_quiet_room_is_judged_as_before(monkeypatch):
    monkeypatch.setattr(Closest, "_cut_in", lambda *a: pytest.fail("only for rooms that echo"))
    near = Closest(recogniser)
    text(near, ("a", "good morning to all of you", 0.1, 0.2))
    text(near, *MIX)


@pytest.mark.parametrize("heard, meant", [
    ("Open itch.", "Open Edge."), ("Please open etch.", "Please open Edge."), ("Restart engine x.", "Restart nginx."), ("Close itch", "Close Edge"),
    ("Open Twitter.", "Open Twitter."), ("Open a ticket.", "Open a ticket."), ("My arms itch.", "My arms itch."), ("Open the clock.", "Open the clock."),
    ("Start the engine.", "Start the engine."), ("Go to page two.", "Go to page two."), ("Open Edge.", "Open Edge.")])
def test_a_poorly_heard_program_is_known_from_the_word_open(heard, meant):
    names = voice.Names(["Edge", "nginx", "Excel", "Teams", "Knack Chat", "Slack", "Clock"])
    assert names.mend([Word((w, 0.0)) for w in heard.split()]) == meant


def test_two_programs_that_would_both_fit_are_left_alone():
    assert voice.Names(["Edge", "Adge"]).mend([Word(("Open", 0.0)), Word(("itch.", 0.4))]) == "Open itch."


@pytest.mark.parametrize("alike", [0.15, 0.35, 0.6])
def test_a_hesitant_start_does_not_cost_the_rest_of_the_request(alike):
    """“Um … can you, uh … open the budget file”: an “um” says little about a voice, so nothing is turned away because of it."""
    r = np.random.default_rng(5)
    um, other = (v / np.linalg.norm(v) for v in r.normal(size=(2, 512)))
    rest = alike * um + (1 - alike ** 2) ** 0.5 * other
    near = voice.Closest(lambda a: (um if len(a) < 1.2 * voice.RATE else rest).astype(np.float32))
    words = [("Um", 0.1), ("can", 1.0), ("you", 1.25), ("uh", 1.5), ("open", 2.6), ("the", 3.0), ("budget", 3.2), ("file", 3.7)]
    long = [0.3, 0.25, 0.25, 0.3, 0.4, 0.2, 0.5, 0.4]  # each up to the next word, but for the two pauses
    sound = r.normal(0, 0.0005, int(4.3 * voice.RATE))
    for i, (_, at) in enumerate(words):
        a, n = int(at * voice.RATE), int(long[i] * voice.RATE)
        sound[a:a + n] += np.sin(np.arange(n) * 0.05) * (0.3 if i == 0 else 0.2)
    kept = near.words(voice.Heard(words, 4.3), sound.astype(np.float32), True)
    assert [w for w, _ in kept] == [w for w, _ in words]


class Turns:
    """Phrases at the microphone, one after the other, by voices that are given."""

    def __init__(self, mine=None):
        r = np.random.default_rng(1)
        self.noise, self.now = r, None
        self.near = voice.Closest(lambda a: self.now if len(a) >= 0.6 * voice.RATE else None, mine)

    def say(self, who_, level=-30.0, quiet=10.0):
        """How many words of a phrase are taken for the person's, with silence after it."""
        t = np.arange(int(2.4 * voice.RATE)) / voice.RATE
        sound = ((0.15 + np.abs(np.sin(2 * np.pi * 1.25 * t))) * self.noise.normal(0, 1, len(t)) * 10 ** (level / 20) * 1.4).astype(np.float32)
        said, near = voice.Heard([voice.Word((w, 0.05 + 0.4 * i)) for i, w in enumerate("please open the budget for march".split())], 2.4), self.near
        self.now = who_
        near.begin()
        for i in range(0, len(sound) - voice.BLOCK, voice.BLOCK):
            near.near(sound[i:i + voice.BLOCK], True, True)
        near.ended(), near.prepare(sound)
        if got := near.words(said, sound):
            near.words(said, sound, learn=True)
        for _ in range(int(quiet * voice.RATE / voice.BLOCK)):
            near.near(np.zeros(voice.BLOCK, np.float32), False, False)
        return len(got)


ONE, TWO = np.eye(512, dtype=np.float32)[:2]


def test_somebody_who_takes_the_seat_is_followed_even_if_they_never_pause():
    t = Turns()
    assert [t.say(ONE, quiet=3) for _ in range(5)] == [6] * 5
    took = [t.say(TWO) for _ in range(8)]
    assert took[:3] == [0] * 3 and took[-2:] == [6] * 2 and t.near.close_by  # not at once, and not never


def test_a_colleague_further_away_or_a_learnt_voice_never_gives_up_the_seat():
    t = Turns()
    [t.say(ONE, quiet=3) for _ in range(5)]
    assert not any(t.say(TWO, level=-39.0) for _ in range(8)) and not t.near.close_by
    t = Turns((ONE, 1.0))
    [t.say(ONE, quiet=3) for _ in range(5)]
    assert not any(t.say(TWO) for _ in range(8))


def test_the_person_is_kept_while_they_go_on_speaking_between_others():
    t = Turns()
    [t.say(ONE, quiet=3) for _ in range(5)]
    assert [t.say(TWO if i % 3 else ONE, quiet=5) for i in range(12)] == [0 if i % 3 else 6 for i in range(12)]


def soft(near, level, seconds=1.5):
    """Speech that nobody was in the middle of, at this loudness: seconds until it is listened to, or None."""
    noise = np.random.default_rng(3)
    for _ in range(12):
        near.near(np.zeros(voice.BLOCK, np.float32), False, False)
    for i in range(int(seconds * voice.RATE / voice.BLOCK)):
        if near.near((noise.normal(0, 1, voice.BLOCK) * 10 ** (level / 20)).astype(np.float32), True, False):
            return (i + 1) * voice.BLOCK / voice.RATE
    return None


def test_the_person_is_never_unheard_because_they_speak_more_quietly_than_before():
    t = Turns()
    [t.say(ONE, quiet=3) for _ in range(5)]
    assert soft(t.near, -30) < 0.1 and not t.near.soft
    t.near.ended()
    assert 0.4 < soft(t.near, -54) < 0.7 and t.near.soft  # not at once: it may be somebody further away, so the voice decides
    t.near.ended()
    assert not t.near.soft and t.near.usual > -40


def test_nothing_quieter_is_listened_to_when_voices_cannot_be_told_apart():
    near = Closest(None)
    near.usual = -30.0
    assert soft(near, -54) is None


def test_somebody_who_goes_on_speaking_quietly_is_heard_at_once_again():
    t = Turns()
    [t.say(ONE, quiet=3) for _ in range(5)]
    before = t.near.usual
    assert t.say(ONE, level=-50.0, quiet=1) == 6 and abs(t.near.usual - before) < 4  # one quiet phrase says little
    assert t.say(ONE, level=-50.0, quiet=1) == 6 and t.near.usual < before - 10
    assert soft(t.near, -50) < 0.1


def test_a_colleague_who_speaks_quietly_is_still_left_out():
    t = Turns()
    [t.say(ONE, quiet=3) for _ in range(5)]
    before = t.near.usual
    assert [t.say(TWO, level=-50.0, quiet=1) for _ in range(4)] == [0] * 4 and t.near.usual == before
