"""Hadley: what she says, how she is cut short, and who speaks when she can't."""
import contextlib
import threading
import time
import types

import numpy as np
import pytest

from flugs import hadley, speak
from flugs.config import Settings
from tests.test_window import ui  # noqa: F401


@pytest.mark.parametrize("text, said", [
    ("It costs Rs. 1,25,000 now", "It costs 125000 rupees now"), ("₹900 each", "900 rupees each"), ("INR 12.50", "12.50 rupees"),
    ("Call 98450 12345", "Call 9 8 4 5 0, 1 2 3 4 5"), ("+91 98450 12345", "plus 9 1, 9 8 4 5 0, 1 2 3 4 5"), ("Order 4481920033", "Order 4 4 8 1 9, 2 0 0 3 3"),
    ("Press Ctrl+Shift+Esc", "Press control shift escape"), ("budget_2026 is saved", "budget 2026 is saved"),
    *((x, x) for x in ("Due 2026-12-28.", "On 28-12-2026", "From 2025-2026", "192.168.1.105", "$1,299.50 and 98.6%", "Room 1024 at 10:30", "10-20 people", "C++ and 3 + 4")),
])
def test_things_are_said_the_way_people_say_them(text, said):
    assert hadley.spoken(text) == said


class Speaker:
    """A sound card that takes its sound as fast as it comes, and keeps it."""
    kept: list = []

    def __init__(self, samplerate, callback, finished_callback, **_):
        self.play, self.done, self.over = callback, finished_callback, threading.Event()

    def start(self):
        Speaker.kept.clear()
        threading.Thread(target=self._run, daemon=True).start()

    def close(self):
        self.over.set()

    def _run(self):
        while not self.over.is_set():
            out = np.zeros((480, 1), np.float32)
            try:
                self.play(out, 480, None, None)
            except StopIteration:
                self.over.set()
            Speaker.kept.append(out[:, 0].copy())
            time.sleep(0.001)
        self.done()


class Voice:
    """Her model, with parts of sound that are given."""
    def __init__(self, parts, wait=0.0):
        self.parts, self.wait, self.closed, self.asked = parts, wait, False, []

    def stream(self, text, voice):
        self.asked.append(text)
        return self

    def __enter__(self):
        return self._all()

    def __exit__(self, *_):
        self.closed = True

    def _all(self):
        for p in self.parts:
            time.sleep(self.wait)
            yield np.asarray(p, np.float32)


@pytest.fixture
def her(monkeypatch):
    monkeypatch.setattr(Speaker, "kept", [])  # nothing left over from the test before
    monkeypatch.setitem(__import__("sys").modules, "sounddevice", types.SimpleNamespace(OutputStream=Speaker, CallbackStop=StopIteration))

    def make(parts, wait=0.0):
        h = hadley.Hadley()
        h._tts = Voice(parts, wait)
        return h
    return make


LOUD, STILL = np.full(2400, 0.3), np.zeros(2400)


def test_every_sound_is_played_once_and_the_quiet_around_it_is_cut(her):
    h = her([STILL, STILL, LOUD, STILL, LOUD * 0.5, *[STILL] * 8])
    assert h.say("Hello there.", lambda: False)
    sound = np.concatenate(Speaker.kept)
    heard = np.flatnonzero(np.abs(sound) > 0.01)
    assert len(heard) == 4800 and h.gaps == 0  # nothing lost, nothing twice
    assert heard[-1] - heard[0] == 3 * 2400 - 1  # the pause inside the sentence stays as long as it was
    assert len(sound) - heard[-1] < 0.15 * 24000 + 3 * 480  # and hardly anything comes after it


def test_she_is_quiet_at_once_when_somebody_speaks(her):
    h, stop = her([LOUD] * 200, wait=0.002), threading.Event()
    threading.Timer(0.15, stop.set).start()
    began = time.monotonic()
    assert h.say("A long story.", stop.is_set)
    assert time.monotonic() - began < 0.6 and h._tts.closed
    assert sum(map(len, h._tts.parts)) > len(np.concatenate(Speaker.kept))


def test_a_model_that_gives_nothing_ends_all_the_same(her):
    assert not her([STILL] * 3).say("Hm.", lambda: False)
    assert not her([]).say("Hm.", lambda: False)


class Fake:
    def __init__(self, does):
        self.failed, self.usable, self.why_not, self.does, self.said, self.breaks = 0, True, "", does, [], 0

    def load(self): ...

    def say(self, text, over, held=lambda: False, more=None):
        self.said.append(text)
        return self.does(over)


def talker(does):
    t, windows = speak.Talker(), []
    t.by, t.hadley = "hadley", Fake(does)
    t._with_windows = lambda text, cut: windows.append(text)
    return t, windows


def broken(over):
    raise OSError("no speakers")


def until(check):
    end = time.monotonic() + 3
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    return check()


REAL = speak.Talker.say


@pytest.mark.parametrize("does, by_windows", [(lambda over: True, []), (lambda over: False, ["One."]), (broken, ["One."])])
def test_windows_says_what_she_could_not(does, by_windows):
    t, windows = talker(does)
    REAL(t, "One.")
    assert until(lambda: t.hadley.said and t._said and t._said[-1][1])
    assert windows == by_windows and t.hadley.said == ["One."]


def test_who_was_told_to_be_quiet_is_not_followed_by_another_voice():
    t, windows = talker(lambda over: not until(over))
    REAL(t, "One.")
    assert until(lambda: t.hadley.said)
    t.hush()
    assert until(lambda: t._said[-1][1]) and windows == []


def test_whoever_chose_the_voice_of_windows_gets_it():
    t, windows = talker(lambda over: True)
    t.by = "windows"
    t.warm(), REAL(t, "One.")
    assert until(lambda: windows == ["One."]) and t.hadley.said == []


def test_she_is_loaded_only_where_she_can_run(monkeypatch, tmp_path):
    h = hadley.Hadley()
    monkeypatch.setattr(hadley, "HOME", tmp_path)
    assert not h.usable  # not on this PC
    (tmp_path / "model").mkdir(), (tmp_path / "model" / "model.q8.gguf").write_bytes(b"x")
    monkeypatch.setattr(hadley, "free_mb", lambda: 5000.0)
    can = h.usable
    monkeypatch.setattr(hadley, "free_mb", lambda: 300.0)
    assert not h.usable  # too little memory
    monkeypatch.setattr(hadley, "free_mb", lambda: 5000.0)
    h.failed = 2
    assert can and not h.usable


def test_her_own_words_are_known_in_both_spellings():
    t = speak.Talker()
    t.told("It costs Rs. 125,000 now.", time.monotonic())
    assert t.mine("it costs 125000 rupees now")


def test_the_choice_is_kept():
    assert Settings().voice_name == "hadley"


@pytest.mark.parametrize("said, heard, own", [
    ("Sent to Maya and Omar.", "Sentimaya and Omar.", True),
    ("Sent to Maya and Omar.", "Don't send it to Maya.", False), ("Sent to Maya and Omar.", "Now open the calendar.", False),
    ("Room 4 is booked for tomorrow.", "Book room five instead.", False), ("Three slides are ready.", "Add a fourth slide please.", False),
])
def test_an_echo_is_known_even_when_words_run_together(said, heard, own):
    t = speak.Talker()
    t.told(said, time.monotonic())
    assert t.mine(heard) is own
    assert not t.mine(heard, follows=0.1)  # with earphones it is always the person


def test_she_holds_on_and_goes_on_where_she_was(her):
    h = her([LOUD] * 20)
    looks = iter(range(10 ** 6))  # goes by what has been played, not by the clock, which a busy PC puts out of step

    def held():
        return any(np.abs(x).max() > 0.01 for x in Speaker.kept) and next(looks) < 60
    assert h.say("A long story.", lambda: False, held)
    sound = np.concatenate(Speaker.kept)
    heard = np.flatnonzero(np.abs(sound) > 0.01)
    assert len(heard) == 20 * 2400 and heard[-1] - heard[0] > 25 * 2400  # all of it, with a break


def test_on_a_slow_pc_she_rests_once_and_gets_more_ready_next_time(her):
    h = her([LOUD] * 20)
    begins = h.ahead
    parts = h._tts.stream

    @contextlib.contextmanager
    def slowly(*a, **k):
        with parts(*a, **k) as whole:
            yield (time.sleep(0.6 if i == 8 else 0) or p for i, p in enumerate(whole))
    h._tts.stream = slowly
    assert h.say("Twenty.", lambda: False)
    heard = np.flatnonzero(np.abs(np.concatenate(Speaker.kept)) > 0.01)
    assert len(heard) == 20 * 2400  # nothing lost
    assert h.breaks == (np.diff(heard) > 240).sum() <= 1 and (not h.breaks or h.ahead == 2 * begins)
    h.ahead, h.gaps = 1.1, 0
    h._tts.stream = parts
    assert h.say("Twenty.", lambda: False) and 0.3 <= h.ahead < 1.1  # and less again once it goes well


def test_she_begins_at_once_when_she_is_made_quickly_and_later_when_not():
    h = hadley.Hadley()
    second = h._rate
    assert h._enough(second // 2, second // 4, 0.05, 200) == h.ahead  # five times as fast as speech
    assert h._enough(second // 2, second // 4, 0.5, 200) == hadley.MOST  # half as fast, but nobody waits longer than that


def test_a_noisy_room_makes_her_wait_only_once_in_an_answer():
    t = speak.Talker()
    speaking(t, 5.0)
    t.sound()
    assert t.held
    t.nothing(), t.sound(), t.sound()
    assert not t.held
    cut = t._cut
    t.hush()  # words still silence her
    assert t._cut > cut


def speaking(t, seconds=0.0):
    """She has said this much without the microphone noticing, and speaks again."""
    t._unnoticed, t.saying = seconds, True


def test_with_earphones_the_first_sound_makes_her_hold_on():
    t = speak.Talker()
    speaking(t, 5.0)
    t.sound()
    assert t.held
    t.nothing()  # a cough
    assert not t.held
    t.sound(), t.hush()  # words came
    assert not t.held


def test_through_loudspeakers_she_does_not_interrupt_herself():
    t = speak.Talker()
    speaking(t)  # nothing is known yet
    t.sound()
    assert not t.held
    speaking(t, 5.0)
    t.nothing(own=True)  # the earphones were pulled out, and it heard her
    t.sound()
    assert not t.held


def test_nobody_waits_long_for_words_that_do_not_come(monkeypatch):
    t = speak.Talker()
    speaking(t, 5.0)
    t.sound()
    monkeypatch.setattr(speak.time, "monotonic", lambda now=time.monotonic(): now + speak.HOLDS + 0.1)
    assert not t.held


@pytest.mark.parametrize("open_, noticed, learnt", [(True, False, True), (True, True, False), (False, False, False)])
def test_it_learns_whether_the_microphone_hears_her(open_, noticed, learnt):
    t, _ = talker(lambda over: (time.sleep(0.05), noticed and t.sound(), True)[-1])
    t.open = lambda: open_
    REAL(t, "One.")
    assert until(lambda: t._said and t._said[-1][1] and not t.saying)
    time.sleep(0.02)
    assert (t._unnoticed > 0) is learnt


def test_the_window_tells_her_what_the_microphone_hears(ui):  # noqa: F811
    t = ui.talker
    ui.voice._thread = None
    speaking(t, 5.0)
    note = t.told("A long story about the budget.", time.monotonic())
    ui._on_voice("hearing", "")
    assert t.held
    ui._on_voice("listening", "")
    assert not t.held
    ui._on_voice("hearing", "")
    cut = t._cut
    ui._on_voice("words", "open the")
    assert t._cut > cut and not t.held
    ui._on_voice("overheard", "")
    assert t._unnoticed == 0.0
    note[1], t.saying = time.monotonic(), False


def test_the_sound_library_is_never_restarted_while_she_speaks(her):
    """Earphones plugged in mid-sentence: the microphone looks for devices again, and she has to let go first."""
    h, result = her([LOUD] * 300, wait=0.002), []
    t = threading.Thread(target=lambda: result.append(h.say("A long story.", lambda: False)))
    t.start()
    assert until(lambda: h._tts.asked and any(np.abs(x).max() > 0.01 for x in list(Speaker.kept)))  # the card runs before she has anything to say
    order = []
    from flugs.mic import Microphone
    m = Microphone.__new__(Microphone)
    m.sd = types.SimpleNamespace(_terminate=lambda: order.append(h._tts.closed), _initialize=lambda: order.append("again"))
    m._refresh()
    t.join(3)
    assert order == [True, "again"] and result == [True]
    assert h.say("And on.", lambda: False)  # she can speak again


def test_without_a_sound_card_windows_is_asked_instead(her, monkeypatch):
    monkeypatch.setattr(Speaker, "start", lambda self: broken(None))
    h = her([LOUD] * 5)
    with pytest.raises(OSError):
        h.say("Hello.", lambda: False)
    assert h._tts.closed and not hadley._card.locked()


def test_a_sound_card_that_never_ends_does_not_hold_her_forever(her, monkeypatch):
    monkeypatch.setattr(hadley, "LATE", 0.2)
    monkeypatch.setattr(Speaker, "_run", lambda self: None)
    began = time.monotonic()
    her([LOUD]).say("Hello.", lambda: False)
    assert time.monotonic() - began < 2


def test_they_are_told_once_why_another_voice_answers(monkeypatch):
    from flugs import overheard
    t, windows = talker(lambda over: True)
    told, sound = [], [""]
    t.tell = lambda kind, text: told.append((kind, text))
    monkeypatch.setattr(overheard, "silent", lambda: sound[0])

    def say(times=1):
        for _ in range(times):
            before = len(t._said)
            REAL(t, "One.")
            assert until(lambda: len(t._said) > before and t._said[-1][1])
    say()
    assert not told
    for free in (512, 498):  # the number changes all the time, and isn't news
        t.hadley.usable, t.hadley.why_not = False, f"this PC is short of memory ({free} MB free, and she needs 600)"
        say()
    assert windows == ["One."] * 2 and [k for k, _ in told] == ["trace"] and "not Hadley, because this PC is short of memory (512" in told[0][1]
    t.hadley.usable, t.hadley.why_not = True, ""
    sound[0] = "turned down"
    say(2)
    assert told[1:] == [("beside", "I'm answering aloud, but the sound of this PC is turned down.")] and len(windows) == 2
    sound[0] = ""
    say()
    sound[0] = "muted"
    say()
    assert len(told) == 3 and "muted" in told[-1][1]


def test_an_answer_is_said_even_if_telling_fails(monkeypatch):
    from flugs import overheard
    t, _ = talker(lambda over: True)
    monkeypatch.setattr(overheard, "silent", lambda: 1 / 0)
    REAL(t, "One.")
    assert until(lambda: t.hadley.said == ["One."])


def test_she_says_what_keeps_her(monkeypatch, tmp_path):
    h = hadley.Hadley()
    monkeypatch.setattr(hadley, "HOME", tmp_path)
    assert "files" in h.why_not
    (tmp_path / "model").mkdir(), (tmp_path / "model" / "model.q8.gguf").write_bytes(b"x")
    monkeypatch.setattr(hadley, "free_mb", lambda: 550.0)
    assert "550 MB free" in h.why_not
    monkeypatch.setattr(hadley, "free_mb", lambda: 700.0)
    assert h.usable == (not h.why_not)
    h.failed = 2
    assert "errors.txt" in h.why_not


def test_the_quiet_after_her_last_word_is_no_break(her):
    h = her([LOUD] * 4 + [STILL] * 6, wait=0.03)  # the card plays faster than this is made
    h.ahead = 0.1
    assert h.say("Done.", lambda: False)
    sound = np.concatenate(Speaker.kept)
    assert h.gaps == h.breaks == (np.diff(np.flatnonzero(np.abs(sound) > 0.01)) > 240).sum()


def test_a_card_that_runs_dry_is_given_more_in_advance(her, monkeypatch):
    late, asked = [True], []
    begin, run = Speaker.__init__, Speaker._run
    monkeypatch.setattr(Speaker, "__init__", lambda self, **k: (asked.append(k["latency"]), begin(self, **k))[1])

    def dry(self):
        play = self.play
        self.play = lambda out, n, at, _: play(out, n, at, types.SimpleNamespace(output_underflow=late[0]))
        run(self)
    monkeypatch.setattr(Speaker, "_run", dry)
    h = her([LOUD] * 5)
    for _ in range(4):
        h.say("Hello.", lambda: False)
    assert asked == [0.1, 0.2, 0.4, 0.4] and h.breaks == 4 and not h.gaps
    late[0] = False
    for _ in range(9):
        h.say("Hello.", lambda: False)
    assert asked[-1] == 0.1


def test_loudspeakers_that_went_away_are_no_fault_of_hers(her, monkeypatch):
    from flugs import mic, overheard
    monkeypatch.setattr(overheard, "loudspeakers", lambda: "one")
    there, windows, renewed = [False], [], []
    start = Speaker.start
    monkeypatch.setattr(Speaker, "start", lambda self: start(self) if there[0] else broken(None))
    t = speak.Talker()
    t.by, t.hadley, t._account = "hadley", her([LOUD] * 3), lambda: None
    t._with_windows = lambda text, cut: windows.append(text)
    t.renew = lambda: bool(renewed.append(1))
    monkeypatch.setattr(type(t.hadley), "why_not", property(lambda self: "failed" if self.failed > 1 else ""))
    for _ in range(3):
        assert not t._with_hadley("One.", t._cut)
    assert len(renewed) == 1 and not t.hadley.failed  # asked once, not at every answer
    t._asked, t.renew = -60.0, lambda: there.__setitem__(0, True) or True
    assert t._with_hadley("Two.", t._cut)  # she says that very answer herself
    monkeypatch.setattr(overheard, "loudspeakers", lambda: "earphones")
    t.renew = lambda: renewed.append("plugged in") or setattr(mic, "lists", mic.lists + 1) or True
    monkeypatch.setattr(mic, "lists", mic.lists)
    assert t._with_hadley("Three.", t._cut) and t._with_hadley("Four.", t._cut) and renewed.count("plugged in") == 1
