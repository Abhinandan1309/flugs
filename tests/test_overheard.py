"""What the PC's own speakers say must not count as the person speaking."""
import threading

import numpy as np
import pytest

from flugs import overheard as o
from flugs import voice

R = voice.RATE


def talk(seconds, seed):
    """Sound that comes and goes like syllables."""
    rng = np.random.default_rng(seed)
    n = int(seconds * R)
    beats = np.repeat(rng.choice([0.02, 0.15, 0.5, 1.0], int(seconds * 7) + 1), R // 7)[:n]
    soft = np.convolve(beats, np.ones(R // 40) / (R // 40), "same")
    return (soft * rng.normal(size=n) * 0.2).astype(np.float32)


def playing(sound, start=100.0):
    s = o.Speakers()
    n = int(o.STEP * R)
    for i in range(n, len(sound), n):
        s.levels.append((start + i / R, float(np.abs(sound[i - n:i]).max())))
    return s, start + len(sound) / R


def quiet(seconds):
    return np.zeros(int(seconds * R), np.float32)


def test_the_speakers_are_recognised():
    said = talk(3, 1)
    s, end = playing(np.concatenate([quiet(1), said, quiet(1)]))
    late = int(0.08 * R)
    mic = np.concatenate([quiet(1), quiet(0.08), said, quiet(1)])[:len(said) + 2 * R] * 0.2 + np.random.default_rng(3).normal(size=len(said) + 2 * R) * 0.001
    assert late and s.said(mic[int(0.8 * R):int(4.3 * R)], R, end - 0.7)


@pytest.mark.parametrize("leak", [0.0, 0.3])
def test_a_person_talking_over_the_speakers_is_not(leak):
    hits = 0
    for i in range(12):
        film, me = talk(5, 50 + i), talk(5, 90 + i)
        s, end = playing(film)
        hits += s.said(me + leak * film, R, end)
    assert hits == 0


def test_with_nothing_playing_or_no_speakers_nothing_is_ignored():
    s, end = playing(quiet(4))
    assert not s.said(talk(4, 5), R, end) and not o.Speakers().said(talk(4, 5), R, end)
    assert not playing(talk(4, 5))[0].said(quiet(0.05), R, end)


@pytest.mark.parametrize("text,expected", [("delete the report", "overheard"), ("stop", "heard")])
def test_overheard_words_are_dropped_but_stop_always_works(text, expected):
    said = []
    v = voice.Voice(lambda kind, words: said.append((kind, words)))
    v._transcriber = lambda audio: text
    v._speakers.said = lambda *a: True
    import queue
    jobs = queue.Queue()
    live, job = voice.Job(quiet(1), 1, live=True), voice.Job(quiet(1), 1)
    job.decide(True)
    for j in (live, job, None):
        jobs.put(j)
    v._transcribe(jobs, threading.Event())
    kinds = [k for k, _ in said]
    assert expected in kinds and ("words" in kinds) == (text == "stop") and "likely" not in kinds
    assert (expected, "" if expected == "overheard" else text) in said
