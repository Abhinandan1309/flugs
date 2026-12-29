"""Voice checks that never open the microphone. Speech comes from Windows' own text-to-speech."""
import subprocess
import threading
import time
import wave

import numpy as np
import pytest

from flugs import voice
from flugs.voice import BLOCK, RATE, Segmenter

LOUD, QUIET = np.ones(BLOCK, np.float32), np.zeros(BLOCK, np.float32)
TONE = (0.3 * np.sin(2 * np.pi * 250 * np.arange(BLOCK) / RATE)).astype(np.float32)  # what goes through the whole listener, which takes a constant value for a fault


def loud(block):
    return np.abs(block).max() > 0.1


def feed(cutter, blocks):
    return [a for b in blocks if (a := cutter.feed(b)) is not None]


def test_pauses_split_utterances():
    out = feed(Segmenter(lambda b: b[0] > 0), [QUIET] * 5 + [LOUD] * 10 + [QUIET] * 10 + [LOUD] * 6 + [QUIET] * 10)
    assert len(out) == 2


def test_short_gap_stays_one_utterance_and_keeps_the_start():
    out = feed(Segmenter(lambda b: b[0] > 0), [QUIET] * 9 + [LOUD] * 5 + [QUIET] * 3 + [LOUD] * 5 + [QUIET] * 9)
    assert len(out) == 1 and out[0][0] == 0 and out[0].sum() == 10 * BLOCK


def test_a_click_is_ignored_and_long_speech_is_cut():
    assert feed(Segmenter(lambda b: b[0] > 0), [LOUD] + [QUIET] * 12) == []
    assert feed(Segmenter(lambda b: True, longest=2), [LOUD] * 50)


@pytest.mark.parametrize("text,stop", [("Stop.", True), ("please stop it", True), ("Cancel that!", True),
                                       ("Stop the timer in Clock", False), ("Don't stop", False)])
def test_stop_words(text, stop):
    assert voice.is_stop(text) is stop


@pytest.mark.skipif(not voice.model_ready(), reason="speech model not downloaded")
def test_real_speech_becomes_text(tmp_path):
    path = tmp_path / "say.wav"
    script = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono');"
        f"$s.SetOutputToWaveFile('{path}', $f); $p = New-Object System.Speech.Synthesis.PromptBuilder;"
        "$p.AppendText('Open Notepad and write a shopping list.'); $p.AppendBreak([TimeSpan]::FromSeconds(1.5));"
        "$p.AppendText('Stop.'); $p.AppendBreak([TimeSpan]::FromSeconds(1.5)); $s.Speak($p); $s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, timeout=60)
    with wave.open(str(path)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    audio = np.concatenate([np.zeros(RATE, np.float32), audio, np.zeros(RATE, np.float32)])
    detector, transcribe = voice.SpeechDetector(), voice.Transcriber()
    started = time.perf_counter()
    blocks = [audio[i:i + BLOCK] for i in range(0, len(audio) - BLOCK, BLOCK)]
    parts = feed(Segmenter(detector), blocks)
    detect = time.perf_counter() - started
    texts, times = [], []
    for p in parts:
        started = time.perf_counter()
        texts.append(transcribe(p))
        times.append(round(time.perf_counter() - started, 2))
    print(f"\n{len(audio) / RATE:.1f}s audio, detection {detect:.2f}s, heard {texts}, seconds {times}")
    assert len(texts) == 2
    assert "notepad" in texts[0].lower() and "shopping list" in texts[0].lower()
    assert voice.is_stop(texts[1])
    noise = np.random.default_rng(1).normal(0, 0.01, RATE * 5).astype(np.float32)
    assert feed(Segmenter(voice.SpeechDetector()), [noise[i:i + BLOCK] for i in range(0, len(noise) - BLOCK, BLOCK)]) == []


def test_work_starts_early_and_is_dropped_if_talking_resumes():
    cutter = Segmenter(lambda b: b[0] > 0)
    feed(cutter, [LOUD] * 5 + [QUIET] * 3)
    assert cutter.draft is not None and cutter.talking
    feed(cutter, [LOUD])
    assert cutter.draft is None


def listen(monkeypatch, blocks):
    """Runs the real listening code on ready-made sound instead of the microphone."""
    import sys
    import types

    class Stream:
        def __init__(self, callback, **_):
            self.callback, self.over = callback, threading.Event()

        def __enter__(self):
            threading.Thread(target=self.play, daemon=True).start()

        def play(self):
            """As fast as it is spoken, and on with silence: a real microphone never stops, and the words are worked out in the pauses."""
            for b in blocks:
                self.callback(b[:, None])
                time.sleep(BLOCK / voice.RATE)
            played.append(time.monotonic())
            while not self.over.wait(BLOCK / voice.RATE):
                self.callback(QUIET[:, None])

        def __exit__(self, *_):
            self.over.set()

    events, heard, played = [], [], []
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(InputStream=Stream))
    monkeypatch.setattr(voice, "SpeechDetector", lambda: loud)
    v = voice.Voice(lambda k, t: events.append((k, t)))
    v._transcriber = lambda audio: heard.append(sum(map(loud, audio.reshape(-1, BLOCK)))) or f"{heard[-1]} loud"
    v.start()
    end = time.monotonic() + 20
    while time.monotonic() < (played[0] + 1.5 if played else end):
        time.sleep(0.02)
    v.stop()
    return [t for k, t in events if k == "heard"], [t for k, t in events if k == "error"]


def test_each_utterance_is_heard_once_and_whole(monkeypatch):
    said, errors = listen(monkeypatch, [TONE] * 5 + [QUIET] * 4 + [TONE] * 5 + [QUIET] * 9 + [TONE] * 6 + [QUIET] * 9)
    assert said == ["10 loud", "6 loud"] and not errors


class FakeMic:
    """Sends the blocks it's given; `stop` and `start` are what muting uses."""

    def __init__(self, callback, **_):
        self.callback, self.running, self.log = callback, True, []
        FakeMic.last = self

    def say(self, *blocks):
        for b in blocks:
            if self.running:
                self.callback(b[:, None])

    def stop(self):
        self.running = False
        self.log.append("stop")

    def start(self):
        self.running = True
        self.log.append("start")

    def __enter__(self):
        return self

    def __exit__(self, *_): ...


def until(check, seconds=3):
    end, sound = time.monotonic() + seconds, time.monotonic() + BLOCK / voice.RATE
    while not check():
        assert time.monotonic() < end, "took too long"
        time.sleep(0.01)
        if time.monotonic() > sound and getattr(FakeMic, "last", None):  # a real microphone never stops, also when nobody speaks
            FakeMic.last.say(QUIET)
            sound += BLOCK / voice.RATE


@pytest.fixture
def mic(monkeypatch):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(InputStream=FakeMic))
    monkeypatch.setattr(voice, "SpeechDetector", lambda: loud)
    said = []
    v = voice.Voice(lambda kind, text: said.append((kind, text)))
    v.said = said
    v._transcriber = lambda audio: "open notepad"
    v.start()
    until(lambda: ("listening", "") in said)
    yield v
    v.stop()


def test_mute_lets_go_of_the_microphone_and_forgets_what_was_half_said(mic):
    FakeMic.last.say(*[TONE] * 8)
    until(lambda: ("hearing", "") in mic.said)
    mic.muted = True
    FakeMic.last.say(TONE)
    until(lambda: ("muted", "") in mic.said)
    assert FakeMic.last.log == ["stop"] and mic.on
    mic.said.clear()
    mic.muted = False
    until(lambda: ("listening", "") in mic.said)
    FakeMic.last.say(*[QUIET] * 20)
    time.sleep(0.2)
    assert not any(kind == "heard" for kind, _ in mic.said)
    FakeMic.last.say(*[TONE] * 8, *[QUIET] * 20)
    until(lambda: ("heard", "open notepad") in mic.said)


def test_switching_off_while_muted_ends_listening(mic):
    mic.muted = True
    FakeMic.last.say(QUIET)  # a real microphone never goes completely silent
    until(lambda: ("muted", "") in mic.said)
    mic.stop()
    until(lambda: ("off", "") in mic.said)


def test_words_show_while_talking_but_only_the_whole_phrase_counts(mic):
    FakeMic.last.say(*[TONE] * 12)
    until(lambda: ("words", "open notepad") in mic.said)
    assert not any(kind == "heard" for kind, _ in mic.said)
    FakeMic.last.say(*[QUIET] * 20)
    until(lambda: ("heard", "open notepad") in mic.said)
    assert sum(kind == "heard" for kind, _ in mic.said) == 1


@pytest.mark.parametrize("text,more", [("Send it to", True), ("Open Notepad and", True), ("Open Notepad.", False),
                                       ("Stop", False), ("", False)])
def test_unfinished_sentences_get_more_time(text, more):
    assert voice.unfinished(text) is more


def hearing(monkeypatch, again):
    """A transcriber whose second look at the end of the phrase gives `again`."""
    t, asked = voice.Transcriber.__new__(voice.Transcriber), []
    t._encoder = None
    whole = [("whole", 0.2), ("phrase", 0.5)]
    monkeypatch.setattr(t, "_words", lambda audio, offset=0.0, live=False: asked.append(offset) or (again if offset else whole))
    return t, asked


KNOWN = voice.Heard([("Send", 0.2), ("the", 0.8), ("report", 1.2), ("to", 1.6), ("the", 1.9), ("accounts", 2.2),
                     ("tea", 2.9)], 3.0)


def test_long_phrases_continue_from_the_words_already_heard(monkeypatch):
    t, asked = hearing(monkeypatch, [("Two", 1.8), ("The", 2.1), ("accounts", 2.5), ("team", 3.0), ("today.", 3.3)])
    assert t.follow(np.zeros(4 * RATE, np.float32), KNOWN).text == "Send the report to the accounts team today."
    assert len(asked) == 1 and asked[0] > 1


@pytest.mark.parametrize("again", [[("something", 1.8), ("else", 2.1), ("entirely", 2.5)], [],
                                   [("to", 3.0), ("the", 3.4), ("accounts", 3.7)]])
def test_a_join_that_does_not_match_starts_over(monkeypatch, again):
    t, asked = hearing(monkeypatch, again)
    assert t.follow(np.zeros(4 * RATE, np.float32), KNOWN).text == "whole phrase"
    assert asked[-1] == 0


def test_nothing_carries_over_to_the_next_phrase(mic):
    seen = []

    class Follows:
        def follow(self, audio, known):
            seen.append(known)
            return voice.Heard([("hi", 0.1)], len(audio) / RATE)

    mic.stop()
    until(lambda: ("off", "") in mic.said)
    mic._transcriber = Follows()
    mic.said.clear()
    mic.start()
    until(lambda: ("listening", "") in mic.said)
    for _ in range(2):
        FakeMic.last.say(*[TONE] * 8, *[QUIET] * 20)
        until(lambda: ("heard", "hi") in mic.said)
        mic.said.clear()
        assert seen[0] is None
        seen.clear()


@pytest.mark.parametrize("text, now", [("Scroll down.", True), ("scroll up a bit", True), ("Page down", True), ("Stop.", True),
                                       ("Scroll down and click Save", False), ("Scroll down to", False), ("Copy", False),
                                       ("Delete", False), ("Send it", False), ("Click Save", False)])
def test_only_harmless_whole_commands_skip_the_pause(text, now):
    assert voice.at_once(text) is now


@pytest.mark.parametrize("text,more", [
    ("Sorry.", True), ("Oh, sorry.", True), ("Actually,", True), ("One more thing.", True), ("Send it to Priya, no sorry,", True),
    ("Tell him I'm sorry.", False), ("Click next.", False), ("Do it now.", False), ("Okay.", False), ("No.", False), ("Yes.", False)])
def test_a_word_that_only_announces_more_waits_for_it(text, more):
    assert voice.unfinished(text) is more


@pytest.mark.parametrize("text, now", [
    ("stop", True), ("Stop!", True), ("no, stop, stop!", True), ("wait", True), ("WAIT", True), ("wait wait", True), ("Oh no, cancel that please.", True), ("hold on a second", True),
    ("don’t do that", True), ("Flugs, stop right there", True), ("wait for the page to load", False), ("stop the video", False), ("cancel my 3 pm meeting", False),
    ("no, make it Friday", False), ("don't send it to Ravi", False), ("hold on to the draft", False), ("stop at row 20", False), ("wait, the other file", False), ("", False)])
def test_what_ends_the_work_at_once(text, now):
    assert voice.holds(text) is now
    assert voice.holds(text) or not voice.is_stop(text)


@pytest.mark.parametrize("text", ["uh, stop", "Just stop.", "can you stop", "Stop doing that!", "whoa", "never mind", "Forget it.", "pause", "hold it", "one second", "Um, wait, wait.",
                                  "Give me a second.", "no no, hold on", "Actually, cancel that.", "not yet", "stop what you're doing"])
def test_people_stop_it_in_their_own_words(text):
    assert voice.holds(text) and voice.refuses(text)


@pytest.mark.parametrize("text", ["no wait, the other one", "stop at the second heading", "wait for the page to load, then click save", "pause the video", "cancel the meeting with Asha",
                                  "never mind the colours, fix the title", "one second of silence at the start", "hold on to the first copy", "not now but tomorrow", "stop sharing my screen",
                                  "forget it and open Excel", "don't send it", "no", "a minute later"])
def test_what_only_starts_like_it_is_a_request(text):
    assert not voice.holds(text)


@pytest.mark.parametrize("text", ["no", "No, no, no.", "nope", "don't send it", "Don't send it yet!", "no don't", "not that", "leave it", "Uh, no.", "wrong one", "that's not right", "wait"])
def test_no_while_a_step_is_shown(text):
    assert voice.refuses(text)
    from flugs.ui import GO_ON
    assert not GO_ON.fullmatch(voice.bare(text))


@pytest.mark.parametrize("text", ["yes", "Yeah, go ahead.", "um, sure", "sounds good", "perfect", "Okay, do it.", "that's fine, send it", "keep going", "go for it", "looks good to go on"])
def test_yes_while_a_step_is_shown(text):
    from flugs.ui import GO_ON
    assert bool(GO_ON.fullmatch(voice.bare(text))) is (text != "looks good to go on") and not voice.refuses(text)
