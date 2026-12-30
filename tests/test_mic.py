"""Microphones that are missing, unplugged or busy. No real one is opened."""
import sys
import types

import numpy as np
import pytest

from flugs import mic, voice
from flugs.mic import Microphone, NoMicrophone, Resampler

APIS = [{"name": "MME", "default_input_device": 1}, {"name": "Windows WASAPI", "default_input_device": 3}, {"name": "Windows WDM-KS", "default_input_device": 4}]


def device(name, api=0, inputs=1, rate=44100):
    return {"name": name, "hostapi": api, "max_input_channels": inputs, "default_samplerate": rate}


class Sound:
    """The sound library, with a list of devices that only changes when it is started again."""

    def __init__(self, devices, opens):
        self.devices, self.opens, self.tried, self.closed, self.fresh = devices, opens, [], 0, 0

    def _terminate(self): ...

    def _initialize(self):
        self.fresh += 1

    def query_devices(self):
        return self.devices

    def query_hostapis(self):
        return APIS

    def InputStream(self, device=None, samplerate=0, channels=1, callback=None, blocksize=0, **_):  # noqa: N802
        self.tried.append((device, samplerate, channels))
        if not self.opens(device, samplerate):
            raise OSError("Unanticipated host error [-9999]: A device ID has been used that is out of range for your system.")
        outer = self

        class Stream:
            def __enter__(self):
                self.callback, self.blocksize = callback, blocksize
                return self

            def __exit__(self, *_):
                outer.closed += 1

            def stop(self): ...

            def start(self): ...
        return Stream()


DEVICES = [device("Microsoft Sound Mapper - Input"), device("Headset"), device("Stereo Mix (Realtek)"), device("Laptop array", 1, 4, 48000),
           device("Headset", 2)]


def opened(monkeypatch, opens, devices=DEVICES):
    sound = Sound(devices, opens)
    monkeypatch.setitem(sys.modules, "sounddevice", sound)
    heard = []
    m = Microphone(heard.append, 16000, 1024)
    return sound, m, heard


def test_the_list_of_devices_is_fresh_every_time(monkeypatch):
    sound, m, _ = opened(monkeypatch, lambda d, r: True)
    m.open()
    m.open()
    assert sound.fresh == 2 and sound.closed == 1


def test_another_microphone_is_used_when_the_usual_one_wont_open(monkeypatch):
    sound, m, heard = opened(monkeypatch, lambda d, r: d == 3 and r == 48000)
    m.open()
    assert sound.tried[0] == (None, 16000, 1) and sound.tried[-1] == (3, 48000, 2)
    for _ in range(4):
        m.stream.callback(np.ones((m.stream.blocksize, 2), np.float32))
    assert heard and all(len(b) == 1024 for b in heard)


def test_other_sound_inputs_are_never_used(monkeypatch):
    sound, m, _ = opened(monkeypatch, lambda d, r: False)
    with pytest.raises(NoMicrophone, match="Privacy"):
        m.open()
    assert not {d for d, *_ in sound.tried} & {2, 4}


def test_no_microphone_at_all_says_so(monkeypatch):
    _, m, _ = opened(monkeypatch, lambda d, r: True, [device("Speakers", inputs=0), device("Stereo Mix")])
    with pytest.raises(NoMicrophone, match="No microphone was found"):
        m.open()


def test_a_silent_one_is_passed_over(monkeypatch):
    sound, m, _ = opened(monkeypatch, lambda d, r: True)
    m.open()
    m.open()  # no sound came from the first
    assert sound.tried[-1][0] == 1
    m.works()
    m.open()
    assert sound.tried[-1][0] is None


@pytest.mark.parametrize("rate", [44100, 48000, 8000])
def test_other_rates_come_out_right(rate):
    change, t = Resampler(rate, 16000), np.arange(rate) / rate
    size = round(1024 * rate / 16000)
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    out = np.concatenate([change(tone[i:i + size]) for i in range(0, len(tone) - size, size)])
    assert abs(len(out) / 16000 - (len(tone) // size) * size / rate) < 0.08
    middle = out[4000:12000]
    power = np.abs(np.fft.rfft(middle * np.hanning(len(middle))))
    assert abs(np.argmax(power) * 16000 / len(middle) - 440) < 3
    assert power[np.r_[0:200, 240:len(power)]].max() < power.max() * 0.01  # no clicks where the blocks meet


def test_it_carries_on_after_the_microphone_was_unplugged(monkeypatch):
    said, opens = [], []

    class Mic:
        name = ""

        def __init__(self, hear, *_):
            self.hear = hear

        def open(self):
            opens.append(1)
            if len(opens) == 2:
                raise NoMicrophone("gone")
            for _ in range(3):
                self.hear(np.zeros(1024, np.float32))

        def works(self): ...

        def close(self): ...

    real = voice.queue.Queue.get
    monkeypatch.setattr(voice.queue.Queue, "get", lambda self, block=True, timeout=None: real(self, block, timeout and 0.05))
    monkeypatch.setattr(mic, "Microphone", Mic)
    monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda block: False)
    v = voice.Voice(lambda kind, text: said.append(kind))
    v._transcriber = lambda audio: ""
    v.start()
    end = voice.time.monotonic() + 5
    while len(opens) < 3 and voice.time.monotonic() < end:
        voice.time.sleep(0.02)
    voice.time.sleep(0.05)
    assert v.on and "error" not in said and said.count("listening") >= 2
    v.stop()


class Plugged:
    """A listener whose microphones are only played, so that earphones can be plugged in and out."""

    def __init__(self, monkeypatch):
        self.said, self.opens, self.now, self.talking = [], [], "laptop", False
        outer, real = self, voice.queue.Queue.get

        class Mic:
            name = ""

            def __init__(self, hear, *_):
                outer.hear = hear

            def open(self):
                outer.opens.append(outer.now)
                self.name = outer.now

            def works(self): ...

            def close(self): ...
        monkeypatch.setattr(voice.queue.Queue, "get", lambda q, block=True, timeout=None: real(q, block, timeout and 0.05))
        monkeypatch.setattr(mic, "Microphone", Mic)
        monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda block: self.talking)
        self.v = voice.Voice(lambda kind, text: self.said.append((kind, text)))
        self.v._transcriber = lambda audio: "open the door"
        self.v._speakers = types.SimpleNamespace(start=lambda: None, stop=lambda: None, microphone="laptop", silenced=False, said=lambda *a: False)
        self.v.start()
        self.play(3)

    def play(self, blocks):
        for _ in range(blocks):
            if hasattr(self, "hear"):
                self.hear(np.full(1024, 0.1, np.float32))
            voice.time.sleep(0.01)

    def until(self, what, seconds=4):
        end = voice.time.monotonic() + seconds
        while not what() and voice.time.monotonic() < end:
            self.play(1)
        return what()


def test_earphones_plugged_in_are_used_from_then_on(monkeypatch):
    p = Plugged(monkeypatch)
    assert p.until(lambda: ("listening", "") in p.said) and p.opens == ["laptop"]
    p.v._near.usual = -30.0  # how loud they came through the other one
    p.now = p.v._speakers.microphone = "earphones"
    assert p.until(lambda: len(p.opens) == 2) and p.until(lambda: ("microphone", "earphones") in p.said)
    p.play(10)
    assert p.opens == ["laptop", "earphones"] and p.v.through == "earphones"  # once, and not over and over
    assert p.v._near.usual is None and p.v.on
    p.v.stop()


def test_a_phrase_is_finished_before_the_microphone_changes(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.talking = True
    assert p.until(lambda: ("hearing", "") in p.said)
    p.now = p.v._speakers.microphone = "earphones"
    p.play(20)
    assert p.opens == ["laptop"]
    p.talking = False
    assert p.until(lambda: ("heard", "open the door") in p.said) and p.until(lambda: len(p.opens) == 2)
    p.v.stop()


def test_earphones_pulled_out_are_noticed_at_once(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.now = p.v._speakers.microphone = "earphones"
    p.until(lambda: len(p.opens) == 2)
    p.now = p.v._speakers.microphone = "laptop"  # and no sound comes any more
    begun = voice.time.monotonic()
    while len(p.opens) < 3 and voice.time.monotonic() - begun < 3:
        voice.time.sleep(0.01)
    assert len(p.opens) == 3 and voice.time.monotonic() - begun < 0.5
    assert p.until(lambda: p.said.count(("microphone", "laptop")) == 1)
    p.v.stop()


def silent(p, what, seconds=4):
    """No sound comes any more."""
    end = voice.time.monotonic() + seconds
    while not what() and voice.time.monotonic() < end:
        voice.time.sleep(0.01)
    return what()


def test_what_was_said_counts_though_the_microphone_stops_right_after_it(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.talking = True
    p.until(lambda: ("hearing", "") in p.said), p.play(12)
    p.talking = False
    p.play(3)  # they are quiet, but nobody could be sure yet that this was all
    assert ("heard", "open the door") not in p.said
    assert silent(p, lambda: ("heard", "open the door") in p.said) and silent(p, lambda: len(p.opens) > 1)
    assert not any(kind == "lost" for kind, _ in p.said)
    p.v.stop()


def test_a_sentence_cut_off_by_the_microphone_is_not_acted_on_and_they_are_told(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.talking = True
    p.until(lambda: ("hearing", "") in p.said), p.play(60)
    assert silent(p, lambda: ("lost", "") in p.said) and silent(p, lambda: len(p.opens) > 1)
    assert not any(kind == "heard" for kind, _ in p.said)
    p.v.stop()


def test_a_muted_microphone_is_mentioned_once(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.v._speakers.silenced = True
    assert p.until(lambda: ("silenced", "laptop") in p.said)
    p.play(10)
    assert p.said.count(("silenced", "laptop")) == 1
    p.v.stop()


def test_the_full_name_of_the_microphone_is_told(monkeypatch):
    long = "Headset Microphone (Realtek(R) Audio)"
    _, m, _ = opened(monkeypatch, lambda d, r: True, [device("Microsoft Sound Mapper - Input"), device(long[:31]), device("Speakers", inputs=0), device(long, 1), device("Mic 1 ()", 2)])
    m.open()
    assert m.name == long
    m.open()  # nothing came from the first way into Windows
    assert m.name == long


def words(*pairs):
    out = []
    for word, sure in pairs:
        out.append(voice.Word((word, 0.0)))
        out[-1].sure = sure
    return voice.Heard(out, 1.0)


def test_only_words_that_can_be_trusted_are_shown():
    first = words(("Open", True), ("the", True), ("court.", False))
    assert voice.steady(first, None) == "Open the"
    second = words(("Open", True), ("the", False), ("quarterly", False), ("button.", False))
    assert voice.steady(second, first) == "Open the"
    assert voice.steady(words(("Open", False), ("the", False), ("quarterly", False), ("budget", True)), second) == "Open the quarterly budget"


def test_a_word_with_others_after_it_shows_a_little_sooner():
    said = words(("Open", False), ("the", False), ("court.", False))
    said.words[0].chance = said.words[1].chance = said.words[2].chance = -0.3
    assert voice.steady(said, None) == "Open the"
    said.words[1].chance = -0.6
    assert voice.steady(said, None) == "Open"


def test_foreign_letters_are_never_chosen():
    t = voice.Transcriber.__new__(voice.Transcriber)
    asr = types.SimpleNamespace(_vocab={0: "\u2581Stop", 1: "\u2581Стоп", 2: "é", 3: "’"}, _decode=lambda *a: (np.array([1.0, 9, 9, 2]), 1, "s"))
    t.model = types.SimpleNamespace(asr=asr)
    t._english_only()
    out, step, state = asr._decode()
    assert int(out.argmax()) == 3 and (step, state) == (1, "s")


# ------------------------------------------------ what comes from the microphone and not from a voice

def spoken(level, seconds=2.0, noise=-90.0, seed=1):
    """Something like speech: bursts of sound with short pauses, at this many decibels."""
    rng, n = np.random.default_rng(seed), int(seconds * voice.RATE)
    t = np.arange(n) / voice.RATE
    tones = sum(np.sin(2 * np.pi * f * t) for f in (140, 280, 560, 1100, 2300)) * (np.sin(2 * np.pi * 1.7 * t) > -0.4)
    loud = tones / np.sqrt((tones[np.abs(tones) > 0.01] ** 2).mean()) * 10 ** (level / 20)
    return (loud + rng.normal(0, 10 ** (noise / 20), n)).astype(np.float32)


def through(cleaner, sound):
    return np.concatenate([cleaner(sound[i:i + voice.BLOCK]) for i in range(0, len(sound) - voice.BLOCK + 1, voice.BLOCK)])


def decibels(sound):
    parts = sound[:len(sound) // voice.BLOCK * voice.BLOCK].reshape(-1, voice.BLOCK).astype(float)
    return 10 * np.log10(np.percentile((parts ** 2).mean(axis=1), 90) + 1e-12)


def test_a_normal_microphone_is_left_as_it_is():
    sound = spoken(-28)
    out = through(voice.Cleaner(), sound)
    assert abs(decibels(out) - decibels(sound)) < 0.5
    course = lambda x: (x[:30000].reshape(-1, 100).astype(float) ** 2).mean(axis=1)  # noqa: E731
    assert np.corrcoef(course(out), course(sound))[0, 1] > 0.97  # and nothing arrives later


def test_the_soft_beginning_of_a_normal_voice_is_not_taken_for_a_quiet_microphone():
    sound = spoken(-24, 1.5)
    sound[:voice.RATE // 4] *= np.linspace(0.01, 1, voice.RATE // 4, dtype=np.float32)
    c, most = voice.Cleaner(), 0.0
    for i in range(0, len(sound) - voice.BLOCK, voice.BLOCK):
        c(np.concatenate([np.zeros(0, np.float32), sound[i:i + voice.BLOCK]]))
        most = max(most, c.gain)
    assert most == 0


def test_a_very_quiet_microphone_is_lifted_and_its_silence_is_not():
    c = voice.Cleaner()
    out = through(c, spoken(-62, 5))
    assert decibels(out[-2 * voice.RATE:]) > -40 and c.gain <= c.MOST
    noisy = voice.Cleaner()
    through(noisy, spoken(-56, 5, noise=-66))
    assert noisy.gain == 0  # there is nothing to win, only the noise would come up


def test_offset_and_deep_hum_are_taken_out_at_once():
    n = voice.RATE
    hum = 0.05 * np.sin(2 * np.pi * 25 * np.arange(n) / voice.RATE)
    c = voice.Cleaner()
    out = through(c, (0.2 + hum).astype(np.float32))
    assert abs(c.sound.mean()) < 0.03 and voice.Cleaner()(sound := spoken(-28)[:voice.BLOCK]) is not None and len(c.sound) == len(sound)
    assert np.abs(out[voice.BLOCK * 4:]).max() < 0.004 and np.abs(out[:voice.BLOCK]).max() < 0.06


def test_somebody_else_talking_meanwhile_is_not_lifted_to_the_users_level():
    c = voice.Cleaner()
    through(c, spoken(-52, 8))
    before = c.gain
    assert before > 15
    through(c, spoken(-70, 30, seed=2))
    assert c.gain == pytest.approx(before, abs=1)
    through(c, spoken(-52, 3))
    assert c.gain == pytest.approx(before, abs=2)


def test_a_pop_from_the_plug_doesnt_keep_the_voice_quiet():
    c = voice.Cleaner()
    pop = np.zeros(voice.RATE, np.float32)
    pop[4000:6000] = 0.6 * np.random.default_rng(1).normal(0, 1, 2000)
    through(c, pop)
    through(c, spoken(-60, 6))
    assert c.gain > 20


def test_cleaning_takes_next_to_no_time():
    import time
    c, block = voice.Cleaner(), spoken(-28)[:voice.BLOCK]
    c(block)
    begun = time.perf_counter()
    for _ in range(100):
        c(block)
    assert (time.perf_counter() - begun) / 100 < 0.004  # of the 32 ms that a block lasts


def test_a_muted_microphone_is_mentioned_again_after_mute_and_unmute(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    monkeypatch.setattr(mic.Microphone, "rest", lambda self: None, raising=False)
    monkeypatch.setattr(mic.Microphone, "wake", lambda self: None, raising=False)
    p.v._speakers.silenced = True
    assert p.until(lambda: p.said.count(("silenced", "laptop")) == 1)
    p.v.muted = True
    assert p.until(lambda: ("muted", "") in p.said)
    p.v.muted = False
    assert p.until(lambda: p.said[-1] == ("silenced", "laptop"))
    p.v.stop()


def test_it_waits_for_a_microphone_that_went_away_while_muted(monkeypatch):
    p, there = Plugged(monkeypatch), [False]
    p.until(lambda: ("listening", "") in p.said)
    real = mic.Microphone.open

    def gone(self):
        if not there[0]:
            raise NoMicrophone("gone")
        real(self)
    monkeypatch.setattr(mic.Microphone, "rest", lambda self: None, raising=False)
    monkeypatch.setattr(mic.Microphone, "wake", gone, raising=False)
    monkeypatch.setattr(mic.Microphone, "open", gone)
    p.v.muted = True
    assert p.until(lambda: p.said[-1] == ("muted", ""))
    p.v.muted = False
    assert p.until(lambda: p.said[-1] == ("loading", "")) and p.v.on
    p.v.muted = True  # and Mute works while it looks for one
    assert p.until(lambda: p.said[-1] == ("muted", ""))
    p.v.muted, there[0] = False, True
    assert p.until(lambda: p.said[-1] == ("listening", "")) and p.v.on and "error" not in [k for k, _ in p.said]
    p.v.stop()


def test_a_new_session_waits_until_the_one_before_has_let_go(monkeypatch):
    using, most = [], []

    class Mic:
        name = ""

        def __init__(self, *_): ...

        def open(self):
            using.append(self)
            most.append(len(using))
            voice.time.sleep(0.1)

        def close(self):
            voice.time.sleep(0.05)
            if self in using:
                using.remove(self)

        def works(self): ...
    monkeypatch.setattr(mic, "Microphone", Mic)
    monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda block: False)
    said = []
    v = voice.Voice(lambda kind, text: said.append(kind))
    v._transcriber = lambda audio: ""
    for _ in range(3):
        v.start()
        voice.time.sleep(0.03)
        v.stop()
    v.start()
    end = voice.time.monotonic() + 5
    while "listening" not in said and voice.time.monotonic() < end:
        voice.time.sleep(0.02)
    assert v.on and "listening" in said and set(most) == {1}
    v.stop()


def test_the_devices_are_listed_again_by_whoever_has_the_microphone(monkeypatch):
    p = Plugged(monkeypatch)
    p.until(lambda: ("listening", "") in p.said)
    p.v._near.usual, done = -30.0, []
    voice.threading.Thread(target=lambda: done.append(p.v.look_again()), daemon=True).start()
    assert p.until(lambda: done == [True]) and p.opens == ["laptop"] * 2 and p.v._near.usual == -30.0  # it is the same person, on the same microphone
    p.v.stop()
    p.until(lambda: ("off", "") in p.said)
    calls = []
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(_terminate=lambda: calls.append(1), _initialize=lambda: calls.append(2)))
    assert p.v.look_again() and calls == [1, 2]
