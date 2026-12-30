"""Listens to the microphone and turns speech into text, entirely on this PC.

Audio stays in memory and is dropped as soon as it has been transcribed.
"""
from __future__ import annotations

import collections
import queue
import re
import threading
import time
import traceback
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, wait
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, NamedTuple

import numpy as np

from . import address
from . import who as whose
from .everyday import everyday
from . import fetch
from .overheard import Speakers
from .readings import Readings

RATE = 16000
BLOCK = 1024  # 64 ms
MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "parakeet-v3"
MODEL_FILES = ("encoder-model.int8.onnx", "decoder_joint-model.int8.onnx", "nemo128.onnx", "vocab.txt", "config.json")
STOP_WORDS = re.compile(r"(please )?(stop|cancel)( it| that| now| please)?", re.I)
# What people really say when something goes wrong. Only from the person themselves: somebody else's “wait” isn't meant for the PC.
HOLD_IT = re.compile(r"(?:(?:no|oh|ok|okay|hey|please|flugs|just|well|sorry|actually|can you|could you|will you|you can|i said|you need to) )*"
                     r"(?:stop|cancel|wait|hold on|hang on|hold it|hold up|halt|abort|whoa|woah|pause|never ?mind|forget (?:it|about it|that)|not (?:yet|now)"
                     r"|(?:just )?(?:a|one) (?:second|sec|moment|minute)|give me a (?:second|sec|moment|minute)|don't do (?:it|that)|do not do (?:it|that))"
                     r"(?: (?:stop|stopping|wait|it|that|this|now|please|there|right there|right now|everything|no|flugs|doing (?:it|that|this)|what you're doing|(?:a|one) (?:second|moment|minute|sec)|for a (?:second|moment|minute|sec)|thanks|thank you))*", re.I)
# While a step is being shown before it is done, these mean no.
NOPE = re.compile(r"(?:(?:no|nope|nah|oh|sorry|please|actually) )*(?:no|nope|nah|don't|do not|not yet|not now|not that|leave it|skip (?:it|that|this)|wrong(?: one)?|that's (?:wrong|not right|the wrong one)"
                  r"|(?:don't|do not) (?:do|send|submit|click|press|post|pay|buy|delete|save|close|share|confirm|book)(?: (?:it|that|this|yet|now|anything))*)(?: (?:yet|please|now|thanks))*", re.I)
# What people say while they think. It changes nothing.
THINKING = re.compile(r"\b(?:u+m+|u+h+|e+r+m?|h+m+|mhm|a+h+)\b[,.]?\s*", re.I)


def model_ready() -> bool:
    return all((MODEL_DIR / f).exists() for f in MODEL_FILES)


def download_model(told: Callable[[int, int], None] = lambda done, whole: None) -> None:
    fetch.get(fetch.LISTENS, told)


# Ending on one of these means there is more to come, so it's worth waiting a little longer.
JOINING = set("""a an the and or but so then to of in on at for from with by into about than that which who if when
while because as say saying called named is are was my your his her their our this these um uh er hmm like please whether until between without can could would should i'm i'll we'll it's there's""".split())


# Said on their own, these only announce what comes next: “Sorry, make that Tuesday”. Or the sentence is being taken back.
OPENING = re.compile(r"(?:(?:oh|no|ah|and|but|hey|ok|okay|um+|uh+|erm?|hmm*) )*(?:sorry|actually|well|now|next|also|hey flugs|one more thing|by the way|i mean"
                     r"|(?:can|could|will|would) you(?: please| just)?|(?:so )?i(?:'d like| want| need)(?: you)?|let's|let me|let me see|how about|what about|let me think)"
                     r"|.+ (?:i mean|or rather|no sorry|sorry no|no actually|actually no)", re.I)


def _complain(task) -> None:
    """Something done on the side went wrong. Speech goes on without it, but it must not go unnoticed."""
    if not task.cancelled() and (wrong := task.exception()):
        traceback.print_exception(wrong)


def is_stop(text: str) -> bool:
    return bool(STOP_WORDS.fullmatch(text.strip(" .,!?")))


def holds(text: str) -> bool:
    """“Wait!”, “no, stop, stop”: whatever is being done has to end now. The model isn't asked first; “continue” goes on."""
    return bool(HOLD_IT.fullmatch(bare(text))) or broken_off(text)


def broken_off(text: str) -> bool:
    """“Send it to … Stop.” in one breath: the sentence was never finished, so only the end of it counts."""
    return any(HOLD_IT.fullmatch(bare(text[m.end():])) and unfinished(text[:m.start()]) for m in re.finditer(r"(?<=\w)\s*[.,;:!?…-]+\s+(?=\S)", text.strip()))


def declines(text: str) -> bool:
    """The same as the Cancel button on a card: not this step. “Stop” ends the whole job."""
    said = bare(text)
    return bool(NOPE.fullmatch(said) or re.fullmatch(r"(?:(?:no|please|oh|sorry) )*(?:cancel(?: (?:it|that|this|the step|this step))?|don't do (?:it|that)|do not do (?:it|that))(?: please| now)*", said, re.I))


def settles(text: str) -> bool:
    """Said after a stop, this only confirms it."""
    return holds(text) or declines(text) or bool(re.fullmatch(
        r"(?:(?:ok|okay|no|nope|fine|good|great|perfect|cool|thanks|thank you|all right|alright|that's|that is|it's|enough|leave it(?: there)?|for now|all|it)(?: |$))+", bare(text), re.I))


def asks_for_time(text: str) -> bool:
    """“One moment” to a question: they are still thinking."""
    return bool(re.fullmatch(r"(?:(?:ok|okay|please|just|um|well|wait|hold on|hang on|hold it|give me|let me think|let me see|let me check|a|one|second|sec|moment|minute)(?: |$))+", bare(text), re.I))


def refuses(text: str) -> bool:
    return bool(NOPE.fullmatch(bare(text))) or holds(text)


def bare(text: str) -> str:
    """Only the words, without the sounds of thinking."""
    return " ".join(re.sub(r"[^\w' ]+", " ", THINKING.sub("", text.replace("’", "'"))).split())


# Complete in themselves, and harmless if there was more to come, so they needn't wait out the whole pause.
AT_ONCE = re.compile(r"(?:please )?(?:scroll|page) (?:up|down)(?: (?:a (?:bit|little)|again|more|please))?", re.I)


def at_once(text: str) -> bool:
    return is_stop(text) or bool(AT_ONCE.fullmatch(text.strip(" .,!?")))


def breath(text: str) -> int:
    """0 if it may be complete, 1 if there is more to come, 2 if they are in the middle of an address, where people take longer breaths."""
    if address.goes_on(text):
        return 2
    words = re.findall(r"[\w']+", text.lower())
    return int(bool(words) and (words[-1] in JOINING or bool(OPENING.fullmatch(" ".join(words)))))


def unfinished(text: str) -> bool:
    return breath(text) > 0


class Closest:
    """Listens to whoever is closest to the microphone. Someone further away arrives much quieter, so what is clearly
    quieter than the person who has been speaking isn't taken as speech at all. The level is learnt from what was said."""

    BELOW = 8.0  # decibels. The same person varies by about 6 from phrase to phrase
    SMOOTH = 5  # blocks, 0.3 s, so that quiet consonants and word endings still belong to their word
    # How different a voice must be to be somebody else, for so many seconds of it: what 1 in 100 phrases of the same
    # person exceed, and 5 in 100, which is enough if the pitch differs too. It is only asked when the voice is quieter.
    LENGTHS, ALONE, WITH_PITCH = (0.8, 1.2, 1.8, 2.6), (3.70, 2.99, 2.36, 2.02), (2.94, 2.47, 1.94, 1.69)
    # How alike a person's own voice comes out in a quiet room: against what is known of it, for so many seconds of sound,
    # and the first half of a phrase against the second. An echo or a poor microphone blurs it by a quarter to a third, and
    # then the limits have to give way by as much. The very first phrase already shows it.
    KNOWN, HALVES = ((0.7, 1.0, 1.5, 2.2, 3.0), (0.52, 0.64, 0.73, 0.79, 0.82)), ((0.9, 1.3, 1.8), (0.49, 0.61, 0.66))
    HEARD, TRUST = (1.0, 3.0, 6.0, 12.0), (0.5, 0.8, 0.93, 1.0)  # with so many seconds heard, how strict the limits can be
    _sample = HEARD[-1]  # seconds of speech the others in a first phrase are compared with
    FIRST = 5.0  # decibels louder somebody must be than whoever spoke first, to be the one to listen to
    TAIL = 1.5  # seconds at the end of a phrase that are looked at on their own, as somebody may have cut in without a gap
    FAR = 9.0  # decibels below their usual level. Hardly a word of theirs is that quiet, and no two in a row
    BRIEF = 14.0  # decibels a word or two must be quieter to be somebody else's, as they're too short to tell the voice
    KEEPS = 45.0  # seconds without a word from them, after which somebody else may be the one
    SOFTLY = 0.5  # seconds of speech below the line, after which it is listened to all the same, and the voice tells whose it is
    SEAT = 4.0  # decibels below their usual level that somebody in their place may be

    def __init__(self, who: Callable | None = None, mine: tuple | None = None) -> None:
        self.who = who  # tells voices apart, if its model is there
        self.mine = mine if who else None  # the only voice to listen to, as it was learnt before, and how clearly it comes through
        self.strangers = 0  # phrases in a row that were somebody else's
        self.print: np.ndarray | None = None  # what it makes of their voice
        self._whole: tuple | None = None  # the length of a phrase, and what it makes of all of that
        self.usual: float | None = None  # how loud the person usually is
        self.pitch: float | None = None  # and how high their voice is
        self.tone: np.ndarray | None = None  # the colour of their voice
        self.known = 0  # phrases it is learnt from
        self.heard_for = 0.0  # seconds of their voice that are known
        self.clear = 1.0  # how much like itself their voice comes through here, 1 in a quiet room
        self._tail: tuple | None = None  # the length of a phrase, and what it makes of its last moments
        self.looked = 0  # the phrase whose voice has been looked at while it is being said
        self.ignored = 0.0  # seconds of speech from further away since they last spoke
        self._levels: collections.deque = collections.deque(maxlen=self.SMOOTH)
        self._phrase: list[float] = []
        self._turned_away: np.ndarray | None = None  # the last voice that wasn't taken for theirs, while theirs is hardly known
        self._barely = False  # whether anything in this phrase was only just taken for their voice
        self._since = self._without = 0.0  # seconds since something close was heard, and since something of theirs was
        self._which, self._turned_in = 0, 0  # phrases begun, and the one in which another voice was turned away last
        self.soft, self._afar = False, 0.0  # whether this phrase began below the line, and how long there has been speech there
        self._softly = 0  # phrases of theirs in a row that did
        self.close_by = False  # whether what was left out last was as loud as they usually are
        self.forget()

    @staticmethod
    def level(block: np.ndarray) -> float:
        return 10 * float(np.log10(np.mean(np.square(block, dtype=np.float64)) + 1e-10))

    def line(self) -> float:
        """Quieter than this is somebody else."""
        now = float(np.percentile(self._phrase, 85)) if len(self._phrase) >= 5 else -200.0
        return (now if self.soft else max(now, self._floor())) - self._below()

    def _floor(self) -> float:
        return self.usual if self.usual is not None else -200.0

    def _below(self) -> float:
        return self.BELOW + 4 * bool(self.who)  # it decides by the voice, so the person may also speak softly

    def near(self, block: np.ndarray, speech: bool, talking: bool) -> bool:
        """Whether speech in this block is theirs."""
        seconds = len(block) / RATE
        self._levels.append(self.level(block))
        self._without += seconds
        if not speech:
            self._since += seconds
            self._afar = max(0.0, self._afar - seconds / 2)  # words have gaps
            if self._since > self.KEEPS:
                self.forget()
            return False
        if self.soft and max(self._levels) >= self._floor() - self._below():
            self.soft = False  # now there is somebody at their usual loudness
        close = max(self._levels) >= self.line()
        if not close and not talking and self.who and self.print is not None:
            # They may have leant back, or Windows has turned the microphone down
            self._afar += seconds
            if self._afar >= self.SOFTLY:
                self.soft, self._phrase = True, [self._levels[-1]]
                self._since += seconds
                return True
        if close:
            self._afar = 0.0
            if self.soft:
                self._since += seconds  # whether it is theirs isn't known yet
            else:
                self._since = self.ignored = 0.0
            self._phrase.append(self._levels[-1])
        else:
            self._since += seconds
            self.ignored += seconds
        return close

    def ended(self) -> None:
        self._phrase, self.soft, self._afar = [], False, 0.0

    def begin(self) -> None:
        """A new phrase, of which nothing is known yet."""
        self._whole, self._tail, self.looked = None, None, 0
        self._which += 1

    def forget(self) -> None:
        """Whoever speaks next is the one to listen to."""
        self.usual = self.pitch = self.tone = self.print = None
        self.known, self.clear, self.heard_for, self._turned_away, self._without = 0, 1.0, 0.0, None, 0.0
        if self.mine:
            self.print, self.clear, self.heard_for, self.known = self.mine[0].copy(), self.mine[1], self.HEARD[-1], 1

    def learnt(self) -> tuple | None:
        """Their voice, once it is known well enough to be recognised from the first word next time."""
        return (self.print.copy(), self.clear) if self.print is not None and self.heard_for >= self.HEARD[-1] and self.known >= 4 else None

    def prepare(self, audio: np.ndarray, ending: bool = True) -> None:
        """Look at the voice of a whole phrase while its words are still being worked out, on another thread."""
        if self.who:
            sound = self._spoken(audio)
            if not self.sure():
                self._whole = (len(audio), self.who(sound), min(len(sound) / RATE, 3.0))
            if ending and len(sound) >= self.TWO * RATE and echoing(audio):
                self._tail = (len(audio), *self._ends(sound))

    def _ends(self, sound: np.ndarray) -> tuple:
        """What it makes of the start and of the end of a phrase, and how many seconds that start is."""
        last = int(self.TAIL * RATE)
        start = sound[:min(3 * RATE, len(sound) - last - RATE // 5)]
        return self.who(start), self.who(sound[-last:]), len(start) / RATE

    def _changes(self, one: np.ndarray, two: np.ndarray, seconds: float) -> bool | None:
        """Whether a phrase ends in another voice than it began with, or None if it takes a closer look. The end is compared with the start and with what is
        known of the person, which together show it far better than either alone, also where an echo blurs them all."""
        alike = float(one @ two) / float(np.interp(min(seconds, self.TAIL), *self.HALVES))
        if self.print is None:
            return None if alike < 0.6 else False
        u, v = (float(x @ self.print) / float(np.interp(t, *self.KNOWN)) for x, t in ((one, seconds), (two, self.TAIL)))
        score, line = alike + 2 * v - u, float(np.interp(self.clear, *self.TOGETHER))
        return True if score < line else None if score < line + self.UNSURE else False

    def sure(self) -> bool:
        """Whether what was heard so far of this phrase is clearly them, so there's no need to look again."""
        ready = self._whole
        return bool(ready and ready[1] is not None and self.print is not None and ready[2] >= 1.0
                    and float(ready[1] @ self.print) >= self._limit(ready[2], True) + 0.08)

    def _limit(self, seconds: float, quieter: bool) -> float:
        """How alike a voice must be to be theirs."""
        trust = float(np.interp(self.heard_for if self.print is not None else self._sample, self.HEARD, self.TRUST))
        return whose.limit(seconds, quieter) * max(0.5, self.clear * trust)

    def _learn_clear(self, alike: float, seconds: float, usual: tuple) -> None:
        now = min(1.0, max(0.62, alike / float(np.interp(seconds, *usual))))
        self.clear = now if not self.known else self.clear + 0.3 * (now - self.clear)

    @staticmethod
    def _spoken(audio: np.ndarray) -> np.ndarray:
        """Without the silence before and after."""
        step = RATE // 50
        power = (audio[:len(audio) // step * step].reshape(-1, step).astype(np.float64) ** 2).mean(axis=1)
        loud = np.flatnonzero(power > max(power.max() / 600, 1e-9)) if len(power) else []
        return audio[loud[0] * step:(loud[-1] + 1) * step] if len(loud) else audio

    def _same(self, sound: np.ndarray, level: float, top: float, against: np.ndarray | None, whole: int = 0) -> bool | None:
        """Is this their voice? None if that can't be told."""
        if not self.who or against is None:
            return None
        if whole and self.sure():
            return True
        ready = self._whole
        v = ready[1] if whole and ready and ready[0] == whole else self.who(sound)
        if v is None:
            return None
        alike, seconds = float(v @ against), len(sound) / RATE
        limit = self._limit(seconds, level < top - 2.5)
        if alike >= limit:
            self._turned_away = None
            self._barely |= alike < limit + 0.06 and self.known > 0
            return True
        if self.usual is not None and level > self.usual + 5 and seconds >= 0.8 and not self.mine:
            self.forget()  # clearly louder than the one before, so somebody else has taken over the microphone
            return True
        # The one before hasn't been heard for a while, and somebody else speaks where they sat. A voice nearby that is as loud must do so in two phrases
        gone = not self.mine and self._without > self.KEEPS and self.usual is not None and level > self.usual - self.SEAT and self._turned_in != self._which
        if whole and self.print is not None and seconds >= 1.0 and (gone or self.heard_for < self.SURE_OF and (self.usual is None or level > self.usual - 6)):
            again, self._turned_away, self._turned_in = self._turned_away, v, self._which
            if again is not None and float(v @ again) >= limit:
                self.forget()  # the same voice twice in a row: this is who is talking, and what was learnt before was too little
                return True
        return False

    def words(self, heard, audio: np.ndarray, learn: bool = False, quick: bool = False) -> list:
        """The words without somebody else's: far quieter than the person, or somewhat quieter and in another pitch.
        With learn, this is what they said in the end, and tells how they sound. With quick, the words are only shown
        for now: once a phrase is known to be somebody else's, nothing of it is."""
        said = heard.words
        if quick and self.who:
            v = self._whole[1] if self._whole and self.looked else None
            if self.print is None or v is None:
                return list(said)
            return [] if float(v @ self.print) < self._limit(self._whole[2], False) else list(said)
        if not said or not any(at for _, at in said):
            return list(said)
        step = RATE // 50
        whole = audio[:len(audio) // step * step].reshape(-1, step).astype(np.float64)
        power = (whole ** 2).mean(axis=1) + 1e-10
        starts = [at for _, at in said] + [len(audio) / RATE]
        parts, loud = [], []
        for a, b in zip(starts, starts[1:]):
            first = max(0, int((a - 0.08) * 50))
            parts.append((first, max(first + 5, int(min(b, a + 0.6) * 50))))
            part = power[slice(*parts[-1])]
            loud.append(10 * float(np.log10(np.sort(part)[-5:].mean())) if len(part) else -100.0)
        top = float(np.percentile(loud, 75))
        if self.usual is not None:
            top = max(top, self.usual)
        # Words come in runs by the same person. A run is judged as a whole, as one word is too short to tell a pitch.
        # Somebody else only starts after a break, however short. Without one it is the end of a sentence, which
        # everybody says more quietly.
        heights = 10 * np.log10(power)
        quiet = heights < min(max(loud) - 26, float(np.percentile(heights, 8)) + 9)  # as good as silent
        breaks = [9.0] + [self._break(quiet, at) for at in starts[1:-1]]
        far = self._far(loud)
        runs, start = [], 0
        for i in range(1, len(said) + 1):
            if i == len(said) or far[i] != far[i - 1] or (self.who and breaks[i] >= 0.16) or breaks[i] >= 0.08 and (starts[i] - starts[i - 1] > 1.0 or abs(loud[i] - loud[i - 1]) > 5 and self._stays(loud, i)):
                runs.append((start, i))
                start = i
        others = self._cut_in(audio, parts, breaks) if self.who and echoing(audio) else None
        if others:
            at = others[0]
            runs = [part for a, b in runs for part in ([(a, at), (at, b)] if a < at < b else [(a, b)])]
        self._barely, out, kept = False, [], []
        theirs, main = self.print, None
        if self.who and theirs is None and len(runs) > 1:  # nobody is known yet, so the loudest of them is the one
            long = [r for r in runs if (parts[r[1] - 1][1] - parts[r[0]][0]) / 50 >= 0.9]  # what was said, without the pause after it: “um …” is no voice to go by
            main = max(long, key=lambda r: float(np.median(loud[r[0]:r[1]])) + self.FIRST * (r == long[0]), default=None)
            theirs = self.who(audio[parts[main[0]][0] * step:parts[main[1] - 1][1] * step]) if main else None
            self._sample = (parts[main[1] - 1][1] - parts[main[0]][0]) / 50 if main else self.HEARD[-1]  # “can you, uh” says little about a voice
        before = True  # whether the run before was theirs
        told: list[bool | None] = []  # what the voices say
        for a, b in runs:
            sound = audio[parts[a][0] * step:parts[b - 1][1] * step]
            if others and others[0] <= a and b <= others[1]:
                told.append(False)
                continue
            if far[a]:  # clearly further away than they ever are, so only their own voice counts for it
                told.append(self._same(sound, float(np.median(loud[a:b])), top, theirs, 0) is True)
                continue
            known = self.sure() and starts[b] <= self._whole[2] + 0.4  # already recognised while it was being said
            told.append(True if (a, b) == main or known else self._same(sound, float(np.median(loud[a:b])), top, theirs, len(audio) if len(runs) == 1 else 0))
        levels = [float(np.median(loud[a:b])) for a, b in runs]
        for n, (a, b) in enumerate(runs):
            level = levels[n]
            sound = audio[parts[a][0] * step:parts[b - 1][1] * step]
            same = told[n]
            if same is None and self.who and theirs is not None:  # too short to tell, so it goes with the words it is closest to
                later = next((m for m in range(n + 1, len(runs)) if told[m] is not None), None) if b < len(said) and breaks[b] < 0.5 else None
                if a and breaks[a] < 0.5 and later is not None and before != told[later]:
                    one, two = levels[n - 1], levels[later]
                    nearer = abs(level - one) <= abs(level - two) if abs(one - two) > 4 else breaks[a] <= breaks[b]
                    same = False if (before if nearer else told[later]) is False else None
                elif a and breaks[a] < 0.5:
                    same = False if not before else None
                elif later is not None and told[later] is False:
                    same = False
            if same is not None:
                before = same
                if same:
                    out += said[a:b]
                    kept.append((a, b))
                continue
            joined = breaks[a] if a else breaks[b] if b < len(said) else 9.0
            if self.who and len(sound) < whose.SHORTEST * RATE:  # such as “I” or “and”: no voice or pitch can be told from it
                between = bool(a and before and b < len(said))
                if between or level >= top - self.BRIEF or joined < 0.3:
                    out += said[a:b]
                    kept.append((a, b))
                continue
            other = level < top - self.BELOW
            if other and joined < 0.3:  # they may just have trailed off, so the voice has to be another as well
                p = pitch(sound)
                q = self.pitch or pitch(audio[:parts[a - 1][1] * step] if a else audio[parts[b][0] * step:])
                other = bool(p and q) and not 0.8 < p / q < 1.25
            if not other and level < top - 2.5 and self.known >= 2 and (t := tone(sound)) is not None:
                gap, p, seconds = unlike(t, self.tone), pitch(sound), len(sound) / RATE
                other = gap > np.interp(seconds, self.LENGTHS, self.ALONE) or bool(p and self.pitch) and not 0.9 < p / self.pitch < 1.11 \
                    and gap > np.interp(seconds, self.LENGTHS, self.WITH_PITCH)
            elif not other and level < top - 3.5 and self.pitch and (p := pitch(sound)):
                other = not 0.77 < p / self.pitch < 1.3
            elif not other and not self.pitch and len(runs) > 1 and level < top - 3.5:
                mine = max(runs, key=lambda r: float(np.median(loud[r[0]:r[1]])))
                p, q = pitch(sound), pitch(audio[parts[mine[0]][0] * step:parts[mine[1] - 1][1] * step])
                other = bool(p and q) and not 0.77 < p / q < 1.3
            if not other:
                out += said[a:b]
                kept.append((a, b))
        self.close_by = self.usual is not None and float(np.percentile(loud, 75)) > self.usual - self.SEAT
        if learn and kept:
            self._without = 0.0
            now = float(np.percentile([x for a, b in kept for x in loud[a:b]], 75))
            quieter = self.usual is not None and now < self.usual - 3.5  # perhaps somebody else, so hardly anything is learnt from it
            self._softly = self._softly + 1 if self.who and self.usual is not None and now < self.usual - self._below() else 0
            if self._softly > 1:  # by their voice it was them, and twice in a row, so that is how loud they are now
                self.usual, self._softly = now, 0
            self.usual = now if self.usual is None else self.usual + (0.1 if quieter else 0.4) * (now - self.usual)
            if quieter or self._barely:
                return out
            if p := pitch(np.concatenate([audio[parts[a][0] * step:parts[b - 1][1] * step] for a, b in kept])):
                self.pitch = p if self.pitch is None else 0.7 * self.pitch + 0.3 * p
            a, b = max(kept, key=lambda r: r[1] - r[0])
            mine = audio[parts[a][0] * step:parts[b - 1][1] * step]
            ready = self._whole
            if self.who and len(mine) > 0.9 * RATE and (v := ready[1] if ready and ready[0] == len(audio) and len(runs) == 1 else self.who(mine)) is not None:
                sound = self._spoken(mine)
                if self.print is not None:
                    self._learn_clear(float(v @ self.print), min(len(sound) / RATE, 3.0), self.KNOWN)
                elif (half := len(sound) // 2) > 0.8 * RATE:
                    most = int(1.5 * RATE)
                    self._learn_clear(float(self.who(sound[:half][-most:]) @ self.who(sound[half:][:most])), half / RATE, self.HALVES)
                self.heard_for += min(len(sound) / RATE, 3.0)
                v = v if self.print is None else self.print + (v - self.print) / (8 if self.mine else min(self.known + 1, 8))
                self.print = v / np.linalg.norm(v)
            if (t := tone(audio[parts[a][0] * step:parts[b - 1][1] * step])) is not None:
                self.known += 1
                self.tone = t if self.tone is None else self.tone + (t - self.tone) / min(self.known, 8)
        return out

    def _cut_in(self, audio: np.ndarray, parts: list, breaks: list[float]) -> tuple[int, int] | None:
        """The words of somebody who cut in. In a room that echoes there is no silence
        between the two to tell it by."""
        step, most = RATE // 50, int(self.TAIL * RATE)
        first, last, count = parts[0][0] * step, parts[-1][1] * step, len(parts)
        ready = self._tail if self._tail and self._tail[0] == len(audio) else None
        if count < 4 or last - first < self.TWO * RATE:
            return None
        one, two, seconds = ready[1:] if ready else self._ends(self._spoken(audio))
        if one is None or two is None or (changes := self._changes(one, two, seconds)) is False:
            return None
        strange = {}  # how alike what comes before and after a word is

        def gap(i: int) -> float:
            here = parts[i][0] * step
            a, b = audio[max(first, here - most):here], audio[here:min(last, here + most)]
            if min(len(a), len(b)) < 0.9 * RATE:
                return -9.0
            u, v = self.who(a), self.who(b)
            strange[i] = float(u @ v) / float(np.interp(min(len(a), len(b)) / RATE, *self.HALVES))
            apart = -strange[i]
            apart += self.PAUSED * min(breaks[i], 0.2) / 0.2  # people rather start after a moment of silence
            if self.print is None:
                return apart
            u, v = (float(x @ self.print) / float(np.interp(len(y) / RATE, *self.KNOWN)) for x, y in ((u, a), (v, b)))
            return apart + u - v
        spots = list(range(1, count))
        found = {i: gap(i) for i in spots[::3]}  # first roughly, then the words around the best place
        best = max(found, key=found.get)
        found |= {i: gap(i) for i in range(max(1, best - 2), min(count, best + 3)) if i not in found}
        best = max(found, key=found.get)
        if found[best] <= -9 or changes is None and not self._surely(audio, parts[best][0] * step, last, strange[best]):
            return None
        return best, count

    def _surely(self, audio: np.ndarray, here: int, last: int, alike: float) -> bool:
        """The closer look, when a phrase only might be by two people: what comes after must be clearly somebody else's."""
        after, most = audio[here:last], 3 * RATE
        if self.print is not None:
            return float(self.who(after[:most]) @ self.print) / float(np.interp(len(after) / RATE, *self.KNOWN)) < self.STRANGERS
        return alike < self.OPPOSITE  # a first phrase, with nothing else to go by

    SURE_OF = 6.0  # seconds of a voice after which it is well enough known to turn others away for good
    PAUSED = 0.5
    TWO = 2.6  # seconds a phrase must last to hold two people
    # How alike the end of a phrase is to its start and to the person at least, for 99 in 100 by one person, in a room that echoes much and in one that echoes little
    TOGETHER, STRANGERS = ((0.65, 0.9), (0.62, 0.75)), 0.28
    UNSURE, OPPOSITE = 0.45, 0.05

    @staticmethod
    def _break(quiet: np.ndarray, at: float) -> float:
        """Seconds of silence just before a word. The model places words up to 0.4 s off."""
        longest = now = 0
        for q in quiet[max(0, int((at - 0.45) * 50)):int((at + 0.12) * 50)]:
            now = now + 1 if q else 0
            longest = max(longest, now)
        return longest / 50

    def _far(self, loud: list[float]) -> list[bool]:
        """Which words are much quieter than theirs ever are, at least two in a row. People say a single “a” or “and” that softly themselves."""
        if self.usual is None or self.known < 2:
            return [False] * len(loud)
        low = [x < self.usual - self.FAR for x in loud]
        return [x and (i > 0 and low[i - 1] or i + 1 < len(low) and low[i + 1]) for i, x in enumerate(low)]

    @staticmethod
    def _stays(loud: list[float], i: int) -> bool:
        """Whether it is louder or quieter from here on, and not for a single word."""
        before, after = loud[max(0, i - 3):i], loud[i:i + 3]
        return len(after) >= 2 and abs(float(np.median(before)) - float(np.median(after))) > 5


def echoing(audio: np.ndarray) -> bool:
    """Whether the room echoes: sound dies away slowly after each word there. In a quiet room it falls by 24 to 50 decibels
    within a tenth of a second, in one that echoes by 9 to 19. Where a noise hides the rest of the fall, less is asked for."""
    step = RATE // 100
    power = (audio[:len(audio) // step * step].reshape(-1, step).astype(np.float64) ** 2).mean(axis=1)
    if len(power) < 60:
        return False
    level = 10 * np.log10((power[1:] + power[:-1]) / 2 + 1e-10)
    top = float(np.percentile(level, 95))
    at = np.flatnonzero(level[:-10] > top - 18)
    return len(at) > 20 and float(np.percentile(level[at] - level[at + 10], 98)) < min(20.0, 0.66 * (top - float(np.percentile(level, 3))))


def _bank() -> np.ndarray:
    top, low = 2595 * np.log10(1 + 7000 / 700), 2595 * np.log10(1 + 100 / 700)
    edges, f = 700 * (10 ** (np.linspace(low, top, 34) / 2595) - 1), np.fft.rfftfreq(512, 1 / RATE)
    return np.array([np.clip(np.minimum((f - a) / (b - a), (c - f) / (c - b)), 0, None) for a, b, c in zip(edges, edges[1:], edges[2:])])


BANK = _bank()
WAVES = np.cos(np.pi / 32 * (np.arange(32) + 0.5)[None] * np.arange(1, 29)[:, None])
# How much each measure of a voice varies from phrase to phrase in one person: averaged over five people, 100 phrases each
VARIES = np.array([
    63.9, 13.0, 14.6, 6.27, 4.85, 4.48, 2.16, 2.58, 2.11, 1.4, 1.41, 1.11,
    1.48, 1.0, 1.24, 0.982, 0.854, 0.602, 0.605, 0.461, 0.43, 0.286, 0.26, 0.218,
    0.246, 0.276, 0.209, 0.127, 39.2, 3.02, 3.39, 2.4, 1.03, 0.952, 0.528, 0.71,
    0.531, 0.519, 0.53, 0.359, 0.518, 0.257, 0.355, 0.294, 0.253, 0.183, 0.213, 0.159,
    0.146, 0.119, 0.104, 0.0791, 0.0862, 0.097, 0.0614, 0.0415])


def tone(audio: np.ndarray) -> np.ndarray | None:
    """The colour of a voice: the average shape of its sound and how much that moves, whatever is said."""
    if len(audio) < 0.7 * RATE:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(audio, 400)[::160] * np.hanning(400)
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    energy = power.sum(axis=1)
    power = power[energy > np.percentile(energy, 95) * 10 ** -2.5]
    if len(power) < 40:
        return None
    shape = np.log(power @ BANK.T + 1e-10) @ WAVES.T
    return np.concatenate([shape.mean(axis=0), shape.std(axis=0)])


def unlike(a: np.ndarray, b: np.ndarray) -> float:
    """How different two voices are. About 1 for the same person, 2.4 for two people, on the same microphone."""
    return float(np.sqrt(((a - b) ** 2 / VARIES).mean()))


def pitch(audio: np.ndarray) -> float | None:
    """How high a voice is, in hertz: the middle of what its clear vowels show."""
    size, found = 1024, []
    frames = [audio[i:i + size] for i in range(0, len(audio) - size, 512)]
    if not frames:
        return None
    levels = np.array([float(np.mean(f ** 2)) for f in frames])
    for f in (frames[i] for i in np.argsort(-levels)[:40]):
        f = (f - f.mean()) * np.hanning(size)
        r = np.fft.irfft(np.abs(np.fft.rfft(f, 2 * size)) ** 2)[:size]
        low, high = RATE // 350, RATE // 65
        if r[0] <= 0:
            continue
        k = low + int(np.argmax(r[low:high]))
        if r[k] > 0.45 * r[0] and low < k < high - 1:
            half = k // 2  # an octave too low is the usual mistake
            if half > low and r[half - 2:half + 3].max() > 0.85 * r[k]:
                k = half - 2 + int(np.argmax(r[half - 2:half + 3]))
            found.append(RATE / k)
    return float(np.median(found)) if len(found) >= 4 else None


class Cleaner:
    """Lifts a microphone that is very quiet, as that of earphones can be, and takes out its offset. It adds no delay.
    What it returns is only for telling speech from silence: the deepest hum and the rubbing of a cable are taken out too.
    The words are read from `sound`, as filtered speech made the model less sure, so that live words came later."""

    BELOW = 70.0  # Hz; the deepest voices begin above it
    WANTED, MOST, WORTH = -30.0, 36.0, 8.0  # how loud speech should be, the most that is added, and from where on it is, in decibels
    FLOOR = -62.0  # the silence between words is never lifted above this
    ENOUGH = 8  # blocks with speech, half a second, before anything is lifted
    KEEPS = 45  # seconds; as long as the person who was speaking is remembered. Someone who talks meanwhile isn't lifted

    def __init__(self) -> None:
        self._answer, self._before = _filter(self.BELOW), None
        self.sound, self._offset = np.zeros(0, np.float32), None
        self.gain, self.set, self._heard = 0.0, False, 0  # decibels
        self._second: list[float] = []  # how loud the blocks of this second were
        self._loudest: collections.deque = collections.deque(maxlen=self.KEEPS)
        self._quietest: collections.deque = collections.deque(maxlen=self.KEEPS)

    def __call__(self, block: np.ndarray) -> np.ndarray:
        if self._before is None:  # as if the offset had always been there
            self._before = np.full(len(self._answer) - 1, block[:64].mean() if len(block) else 0.0, np.float32)
        middle = float(block.mean()) if len(block) else 0.0
        old = middle if self._offset is None else self._offset
        self._offset = old + 0.05 * (middle - old)
        x = np.concatenate([self._before, block])
        self._before = x[-(len(self._answer) - 1):]
        y = np.convolve(x, self._answer, "valid").astype(np.float32)
        now = 10 * float(np.log10(np.mean(np.square(y, dtype=np.float64)) + 1e-12))
        self._second.append(now)
        self._heard += now > min(self._second + list(self._quietest)) + 12
        if len(self._second) >= 12:
            some = sorted(self._second)
            self._adjust(now, [*self._loudest, some[-2]], [*self._quietest, some[1]])  # also midway, so that the first words are lifted too
            if len(self._second) >= RATE // BLOCK:
                self._loudest.append(some[-2])
                self._quietest.append(some[1])
                self._second = []
        level = np.linspace(old, self._offset, len(block), endpoint=False, dtype=np.float32) if abs(old) > 0.001 else 0
        self.sound = block - level if abs(old) > 0.001 else block
        if self.gain < 0.5:
            return y
        up = 10 ** (self.gain / 20)
        self.sound = np.clip(self.sound * up, -1, 1).astype(np.float32)
        return np.clip(y * up, -1, 1).astype(np.float32)

    def _adjust(self, now: float, loudest: list[float], quietest: list[float]) -> None:
        top, silence = sorted(loudest)[-2 if len(loudest) > 2 else -1], min(quietest)  # a single pop, as when the plug goes in, doesn't count
        if self._heard < self.ENOUGH or top < silence + 12:  # words start softly, so a normal voice seems quiet in its first moments
            return
        want = min(self.WANTED - top, self.MOST, self.FLOOR - silence)
        want = want if want >= self.WORTH else 0.0
        step = 3.0 if now < top - 15 or want < self.gain or not self.set else 0.5  # it changes in the pauses, not within a word
        self.set |= abs(want - self.gain) <= 3  # the first time it is quick, or the beginning of the first phrase would seem to come from further away
        self.gain += float(np.clip(want - self.gain, -step, step))


@lru_cache(2)
def _filter(below: float, length: int = 1200) -> np.ndarray:
    """What a filter of the fourth order that lets through only what is higher makes of a single click. After that long, nothing is left of it."""
    w, out = 2 * np.pi * below / RATE, [1.0] + [0.0] * (length - 1)
    for q in (0.5412, 1.3066):
        c, a = np.cos(w), np.sin(w) / (2 * q)
        b0, b1, a1, a2 = (1 + c) / 2 / (1 + a), -(1 + c) / (1 + a), -2 * c / (1 + a), (1 - a) / (1 + a)
        x1 = x2 = y1 = y2 = 0.0
        for i, x in enumerate(out):
            y = b0 * x + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, x, y1, y
            out[i] = y
    return np.array(out, np.float32)


LEAD = 0.3  # seconds of sound kept from before a phrase


class Segmenter:
    """Cuts live audio at each short pause, so work can start before the person has finished talking."""

    def __init__(self, is_speech: Callable[[np.ndarray], bool], pause: float = 0.38,
                 patient: float = 0.9, lead: float = LEAD, early: float = 0.12, shortest: float = 0.25, longest: float = 25.0, near: Closest | None = None) -> None:
        def blocks(seconds: float) -> int:
            return max(1, round(seconds * RATE / BLOCK))

        self.is_speech, self.near = is_speech, near
        self.pause, self.shortest, self.longest = blocks(pause), blocks(shortest), blocks(longest)
        self.early, self._patience = blocks(early), blocks(patient)
        self.patient = 0  # the words so far sound unfinished, so allow a longer pause, or one twice as long
        self.free = False  # the reply to them is still being made, so listening on costs nobody any time
        self._free = blocks(FREE)
        self.draft: np.ndarray | None = None  # what was said so far, while a pause may be the end
        self._lead = blocks(lead)
        self.lead: collections.deque = collections.deque(maxlen=blocks(lead + 3 * Closest.SOFTLY))  # that much may have passed before soft speech counts
        self.talking = False
        self.count = 0  # which phrase this is
        self._parts: list[np.ndarray] = []
        self._quiet = self._spoken = 0

    def feed(self, block: np.ndarray, clean: np.ndarray | None = None) -> np.ndarray | None:
        """The next block of sound, and the same one cleaned up for telling speech from silence."""
        clean = block if clean is None else clean
        speech = self.is_speech(clean)
        if self.near:
            speech = self.near.near(clean, speech, self.talking)
        if not self.talking:
            self.lead.append(block)
            if not speech:
                return None
            self.talking = True
            self.count += 1
            soft = bool(self.near and self.near.soft)
            self._parts, self._quiet, self._spoken, self.patient = list(self.lead)[0 if soft else -self._lead:], 0, 1, 0
            self.lead.clear()
            return None
        self._parts.append(block)
        self._spoken += speech
        self._quiet = 0 if speech else self._quiet + 1
        if speech:
            self.draft, self.patient, self.free = None, 0, False
        elif self._quiet == self.early and self._spoken >= self.shortest:
            self.draft = np.concatenate(self._parts)
        if self._quiet < max(self._patience * self.patient if self.patient else self.pause, self._free * self.free) and len(self._parts) < self.longest:
            return None
        return self.finish()

    def so_far(self) -> np.ndarray | None:
        return np.concatenate(self._parts) if self.talking and self._spoken >= self.shortest else None

    def finish(self) -> np.ndarray | None:
        """End the utterance now."""
        self.talking, self.draft, self.free = False, None, False
        parts, self._parts = self._parts, []
        if self.near:
            self.near.ended()
        return np.concatenate(parts) if self._spoken >= self.shortest else None


class ClapDetector:
    """A clap is sudden, loud, bright and over at once. Speech lasts, a knock on the desk is dull, a key press is faint."""

    LOUD, BRIGHT, FADED, GAP = 0.22, 0.35, 0.22, 0.6

    def __init__(self) -> None:
        self._levels = [0.0] * 8
        self._clap = 0.0  # how loud the possible clap was
        self._after: list[float] = []
        self._rest = 0

    def feed(self, block: np.ndarray) -> bool:
        level, heard = float(np.sqrt(np.mean(block ** 2))), False
        self._rest = max(0, self._rest - 1)
        if self._clap:
            self._after.append(level)
            if len(self._after) == 6:  # about 0.2 s later
                heard = max(self._after[2:]) < self._clap * self.FADED
                self._clap = 0.0
                if heard:
                    self._rest = round(self.GAP * RATE / BLOCK)
        elif not self._rest and float(np.abs(block).max()) > self.LOUD and level > 5 * max(self._levels[:-1]):
            power = np.abs(np.fft.rfft(block)) ** 2
            if power[len(power) // 5:].sum() > self.BRIGHT * power.sum():  # above about 1.6 kHz
                self._clap, self._after = level, []
        self._levels = [*self._levels[1:], level]
        return heard


class SpeechDetector:
    """Silero voice detection over a short rolling window."""

    def __init__(self) -> None:
        from faster_whisper.vad import get_vad_model

        self.model = get_vad_model()
        self.recent = np.zeros(BLOCK * 8, np.float32)

    def __call__(self, block: np.ndarray) -> bool:
        self.recent = np.concatenate([self.recent[len(block):], block])
        return float(np.max(np.asarray(self.model(self.recent)).ravel()[-2:])) > 0.5


class Cancelled(Exception):
    """The speech being worked on turned out not to matter."""


class _Cancellable:
    """An ONNX session whose run can be cut short from another thread."""

    def __init__(self, session) -> None:
        import onnxruntime as rt

        self._session, self._options = session, rt.RunOptions
        self._running, self.cancelled = None, False

    def __getattr__(self, name):
        return getattr(self._session, name)

    def run(self, outputs, inputs):
        if self.cancelled:
            raise Cancelled
        self._running = self._options()
        try:
            return self._session.run(outputs, inputs, self._running)
        except Exception:
            if self.cancelled:
                raise Cancelled from None
            raise
        finally:
            self._running = None

    def cancel(self) -> None:
        self.cancelled = True
        if running := self._running:
            running.terminate = True


# Sound that breaks off in the middle of speech often comes back as nothing at all: 8 of 15 pieces, and none with this after it.
HUSH = np.zeros(round(0.6 * RATE), np.float32)
END = HUSH[:round(0.2 * RATE)]  # enough for a finished phrase, which ends in silence anyway, and 40 ms quicker
SETTLED = 0.7  # words this close to the end of a recording may still change
DRIFT = 0.6  # the same word is placed up to 0.4 s apart when starting mid-sentence, measured
WORTHWHILE = 1.0  # seconds of sound that must be saved before continuing beats starting over


FREE = 1.2  # seconds to go on listening at most while the model hasn't begun its reply
AFTER = 0.12  # seconds after the last sound in which a word can still begin
EVEN, SLOWER = 3.0, 1.2  # another reading this near needs no further look, and how much slower that is taken
SURE = -0.1  # how certain the model must be of a word (its log probability) to show it straight away
LIKELY = -0.35  # that is enough for a word with others after it: the sound didn't break off inside it
REST = 0.3  # of the time that live words took, before the next go
RETRY = 20.0  # seconds to look for a microphone after the one in use went away


class Word(tuple):
    """A word and the second it starts, and whether the model was sure of it."""

    sure = False
    chance = -9.0  # its log probability


class Heard(NamedTuple):
    words: list[tuple[str, float]]  # each word, and the second it starts
    seconds: float  # how much sound they came from

    @property
    def text(self) -> str:
        return " ".join(word for word, _ in self.words)


def _plain(word: str) -> str:
    return re.sub(r"\W", "", word).lower()


def steady(now: Heard, before: Heard | None) -> str:
    """The words that can be shown while more is being said. When the sound breaks off inside a word, the model makes
    up an ending: “open the quar…” became “open the court”. A word counts if it was heard the same way twice, or if
    the model is sure. On the recordings tried, wrong words fell from 13 in 100 to almost none."""
    out = []
    for i, word in enumerate(now.words):
        again = before and i < len(before.words) and _plain(before.words[i][0]) == _plain(word[0])
        if not again and not getattr(word, "sure", False) and not (i < len(now.words) - 1 and getattr(word, "chance", -9.0) >= LIKELY):
            break
        out.append(word[0])
    return " ".join(out).rstrip(".,!?")  # where it stops for now isn't the end of the sentence


def _sound(text: str) -> str:
    """Roughly how a word sounds, so that Nack and Knack, Kimmy and Kimi come out the same."""
    t = re.sub(r"[^a-z]", "", text.lower())
    for a, b in ((r"^kn", "n"), (r"^wr", "r"), (r"x", "ks"), (r"ph", "f"), (r"gh", "g"), (r"ck|c(?![ei])|q", "k"), (r"c", "s"), (r"th", "t"), (r"dh", "d"), (r"bh", "b"),
                 (r"z", "s"), (r"w", "v"), (r"ee|ea|ey|ie|y", "i"), (r"oo|ou", "u"), (r"ai|ay|ei", "i"), (r"(.)\1+", r"\1")):
        t = re.sub(a, b, t)
    return t


def _loose(text: str) -> str:
    """The same, for a word of which little more than its outline was heard: “itch” for Edge, “engine x” for nginx."""
    t = re.sub(r"t?ch|tsh|dge?|j|sh", "J", re.sub(r"[^a-z]", "", text.lower()))
    t = "".join(c if c == "J" else _sound(c) for c in re.split(r"(J)", t))
    t = re.sub(r"^[aeiou]+(?=[nmlrs][^aeiou])", "", re.sub(r"[aeiou]+", "a", t))
    return t.translate(str.maketrans("bdgvz", "ptkfs"))


# “Open …” and the like are followed by the name of a program or window, so there a poorly heard name can be told from them
OPENS = re.compile(r"\W*(?:(?:please|now|and|then|can you|could you)\W+)*(?:open|launch|start|run|restart|close|quit|exit|minimi[sz]e|maximi[sz]e|"
                   r"switch to|go to|go back to|show me)\W+(?:the |my |up )?", re.I)


class Names:
    """Puts names right that were written the way they sound, such as “Nack chat” for Knack Chat."""

    def __init__(self, names=()) -> None:
        self.known: dict[str, tuple[str, str, str]] = {}  # letters: the name, its sound, and that without vowels
        for name in names:
            name = " ".join(name.split())
            letters = re.sub(r"[^a-z0-9]", "", name.lower())
            if 3 <= len(letters) <= 30 and len(name.split()) <= 4 and re.search(r"[a-z]", letters) and not everyday(name):
                sound = _sound(name)
                self.known.setdefault(letters, (name, sound, re.sub(r"[aeiou]", "", sound)))

    def _program(self, words: list) -> str | None:
        """A short command to open something, with its name put right if just one known name sounds roughly like that."""
        text = " ".join(w[0] for w in words)
        begins = OPENS.match(text)
        rest = text[begins.end():].rstrip(".,!? ") if begins else ""
        letters = re.sub(r"[^a-z0-9]", "", rest.lower())
        if not 3 <= len(letters) <= 20 or len(rest.split()) > 3 or letters in self.known or everyday(rest) or self.mend(words[len(words) - len(rest.split()):], False) != text[begins.end():]:
            return None
        outline = _loose(rest)
        alike = {name for name, *_ in self.known.values() if len(outline) > 1 and _loose(name) == outline}
        if not alike and len(frame := outline[:1] + outline[1:].replace("a", "")) >= 4:
            alike = {name for name, *_ in self.known.values() if (o := _loose(name))[:1] + o[1:].replace("a", "") == frame}
        return text[:begins.end()] + alike.pop() + text[begins.end() + len(rest):] if len(alike) == 1 else None

    def mend(self, words: list, command: bool = True) -> str:
        if command and len(words) <= 7 and (better := self._program(words)):
            return better
        out, i = [], 0
        while i < len(words):
            found = [(*self._meant(words[i:i + n]), -n) for n in (1, 2, 3) if i + n <= len(words)]
            score, name, n = max(found, key=lambda f: (f[0], f[2]))
            if score:
                end = re.search(r"[.,!?]*$", words[i - n - 1][0])[0]
                out.append(name + end)
                i -= n
            else:
                out.append(words[i][0])
                i += 1
        return " ".join(out)

    def _meant(self, group: list) -> tuple[float, str]:
        """The name these words are, and how well they fit. (0, "") if they are just words."""
        said = "".join(w[0] for w in group)
        letters = re.sub(r"[^a-z0-9]", "", said.lower())
        if letters in self.known:
            return 1.0, self.known[letters][0] if len(group) > 1 or any(c.isupper() for c in self.known[letters][0][1:]) else group[0][0].rstrip(".,!?")
        if all(getattr(w, "sure", False) for w in group) or len(letters) < 4 or re.search(r"\d", letters):
            return 0.0, ""  # the model has no doubt, so it was said like that
        if everyday(said if len(group) == 1 else " ".join(w[0] for w in group)):
            return 0.0, ""
        if len(group) > 1 and any(_plain(w[0]) in JOINING | {"i", "am"} and getattr(w, "sure", False) for w in group):
            return 0.0, ""
        sound = _sound(said)
        bones, vowels = re.sub(r"[aeiou]", "", sound), "aeiou"
        best, who = 0.0, ""
        for name, other, frame in self.known.values():
            if other == sound:
                return 0.99, name
            if not other or other[0] != sound[0] and not (other[0] in vowels and sound[0] in vowels):
                continue
            if len(frame) >= 3 and frame == bones or len(frame) >= 5:
                alike = SequenceMatcher(None, sound, other).ratio()
                if alike > best and alike >= (0.7 if frame == bones else 0.86):
                    best, who = alike, name
        return best, who


def _same_words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def _ends(audio: np.ndarray) -> float | None:
    """The second at which the sound of a phrase ends, or None if that can't be told from the noise."""
    step = RATE // 50
    loud = np.sqrt((audio[:len(audio) // step * step].reshape(-1, step).astype(np.float64) ** 2).mean(axis=1)) if len(audio) >= step else np.zeros(1)
    if np.percentile(loud, 10) > loud.max() / 40:
        return None
    return (int(np.flatnonzero(loud >= loud.max() / 25)[-1]) + 1) / 50


class Transcriber:
    """NVIDIA Parakeet, English."""

    def __init__(self) -> None:
        import onnx_asr
        import onnxruntime as rt

        options = rt.SessionOptions()
        options.intra_op_num_threads = 4
        options.enable_cpu_mem_arena = False  # give memory back between phrases
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # as quick, for half the processor time, which everything else on the PC gets
        self.model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", MODEL_DIR, quantization="int8",
                                         sess_options=options, providers=["CPUExecutionProvider"])
        self._timed = self.model.with_timestamps()
        self.hints: set[str] = set()
        self._short: np.ndarray | None = None  # the sound of the last phrase, if it was a short one
        self.names = Names()
        self._encoder = None
        if hasattr(getattr(self.model, "asr", None), "_encoder"):  # without it, cancelling just does nothing
            self._encoder = self.model.asr._encoder = _Cancellable(self.model.asr._encoder)
        self._english_only()
        self.readings = Readings(self.model.asr) if hasattr(getattr(self.model, "asr", None), "_decoding") else None
        self(np.zeros(RATE, np.float32))  # the first run is slow, so do it before anyone speaks

    def _english_only(self) -> None:
        """The model knows 25 languages, and takes a short sound such as “Stop” for another one now and then."""
        asr = getattr(self.model, "asr", None)
        vocab, decode = getattr(asr, "_vocab", None), getattr(asr, "_decode", None)
        if not isinstance(vocab, dict) or not decode:
            return
        texts = {i: t.replace("▁", " ") for i, t in vocab.items()}
        foreign = np.array([i for i, token in vocab.items() if any(ord(c) > 127 and c not in "▁’“”–" for c in token)], np.int64)

        blank = getattr(asr, "_blank_idx", None)

        def english(*args):
            if getattr(self, "_encoder", None) and self._encoder.cancelled:
                raise Cancelled  # the words are picked one by one, which takes a while in a long sentence
            output, *rest = decode(*args)
            output = output.copy()
            output[foreign[foreign < len(output)]] = -1e9
            if args and getattr(self, "hints", None) and int(output.argmax()) != blank:
                self._lean(output, "".join(texts.get(t, "") for t in args[0][-24:]).lower(), texts, blank)
            return output, *rest
        asr._decode = english

    LEAN, CLOSE = 5.0, 8.0  # how much a known name is helped, and how near it must be to the best guess without help

    def expect(self, names) -> None:
        """Names worth knowing: programs, people and what is on the screen. Where the sound leaves a doubt, they win."""
        names, starts = list(names)[:400], set()
        for name in names:
            name = " " + " ".join(re.findall(r"[a-z0-9'&.-]+", name.lower()))
            if 4 <= len(name) <= 40 and name.strip() not in JOINING:
                sure = 0  # “Tools for UWP Apps” must not turn “too” into “tools”: help begins with the word that isn't everyday
                if not everyday(name):
                    while everyday(name[:(end := name.find(" ", sure + 1))]) and end > 0:
                        sure = end
                starts.update(name[:i] for i in range(sure + 1, len(name) + 1))
                starts.update(name[sure:i] for i in range(sure + 1, len(name) + 1))
        self.names, self.hints = Names(names), starts

    def _lean(self, output: np.ndarray, said: str, texts: dict[int, str], blank: int | None) -> None:
        best = float(output.max())
        near = np.flatnonzero(output > best - self.CLOSE)
        if len(near) < 2:
            return
        # At a silence or a full stop no new word may be added, only one that was begun be finished.
        silent = (sure := int(output.argmax())) == blank or not any(c.isalnum() for c in texts.get(sure, ""))
        ways = [said[m.start():] for m in re.finditer(" ", said)][-5:] + [""]
        first, top, helped = int(output.argmax()), -1, -1e9
        for i in near:
            if i == blank:
                continue
            new, value = texts.get(int(i), "").lower(), float(output[i])
            if silent and new.startswith(" "):
                continue
            for w in ways:
                if (w or new.startswith(" ")) and len(w + new) >= 3 and w + new in self.hints:
                    value += self.LEAN * min(1.0, len(w + new) / 6)
                    break
            if value > helped:
                top, helped = int(i), value
        # Only the choice is helped. How sure the model is of everything else stays as it was, or words would show later.
        if top not in (first, -1):
            output[top] = best + 0.2

    def __call__(self, audio: np.ndarray) -> str:
        if self._encoder:
            self._encoder.cancelled = False
        return " ".join(self.model.recognize(audio, sample_rate=RATE).split())

    def _words(self, audio: np.ndarray, offset: float = 0.0, live: bool = False) -> list[tuple[str, float]]:
        """Each word, and the second it starts."""
        result = self._timed.recognize(np.concatenate([audio, HUSH if live else END]), sample_rate=RATE)
        if result.tokens is None or result.timestamps is None:
            return [(word, 0.0) for word in result.text.split()]  # no times, so it's never continued from
        words: list[list] = []
        chances = getattr(result, "logprobs", None) or [-9.0] * len(result.tokens)
        for token, at, chance in zip(result.tokens, result.timestamps, chances):
            if token.startswith(" ") or not words:
                words.append([token.strip(), offset + float(at), float(chance)])
            else:
                words[-1][0] += token
                words[-1][2] = min(words[-1][2], float(chance))
        out = []
        for word, at, chance in words:
            word = re.sub(r"(?<=\w)<unk>", "++", word).replace("<unk>", "")  # it has no sign for a plus: Notepad++, C++
            if word:
                out.append(Word((word, at)))
                out[-1].sure, out[-1].chance = chance >= SURE, chance
        return out

    def follow(self, audio: np.ndarray, known: Heard | None = None, live: bool = False) -> Heard:
        """Like calling it, but continues from an earlier, shorter hearing of the same phrase.

        Only the end is transcribed, from two words before the last one that was safely heard. Those
        must come out the same again, at about the same moment, or the whole phrase is done afresh.
        """
        if self._encoder:
            self._encoder.cancelled = False
        seconds = len(audio) / RATE
        if not live:
            self._short = None  # what is looked at again is this phrase, never one before it
        if known:
            words = known.words
            last = max((i for i, (_, at) in enumerate(words) if at <= known.seconds - SETTLED), default=0)
            start = words[last - 2][1] - 0.2 if last >= 3 else 0.0
            if start >= WORTHWHILE:
                tail = self._words(audio[int(start * RATE):], start, live)
                for j in range(1, min(7, len(tail))):
                    if all(_plain(a) == _plain(b) and abs(s - t) < DRIFT
                           for (a, s), (b, t) in zip(tail[j - 1:j + 1], words[last - 1:last + 1])):
                        return Heard(words[:last + 1] + tail[j + 1:], seconds)
        words = self._words(audio, live=live)
        if not live and words and len(words) < 9:
            self._short, end = audio, _ends(audio)
            if end and any(at for _, at in words):  # a very short sound makes it go on by itself: “Send” becomes “Send it to the first one”
                words = [w for w in words if w[1] <= end + AFTER] or words[:1]
        return Heard(words, seconds)

    def others(self, text: str) -> list[str]:
        """What a short request may have been as well, by its sound, the likeliest first. Mostly nothing."""
        if not self.readings or self._short is None or not self.readings.doubtful(text):
            return []
        found = [self.readings.other(text)]
        if not found[0] or found[0][1] > EVEN:  # said more slowly, a word that an accent has squeezed often comes out right
            sound = np.interp(np.arange(0, len(self._short) - 1, 1 / SLOWER), np.arange(len(self._short)), self._short).astype(np.float32)
            slow = " ".join(w for w, _ in self._words(sound))
            found += [self.readings.other(slow) if self.readings.doubtful(slow) else (slow, 0.0)]
        out = {_same_words(text): text}
        for x in found:
            if x and _same_words(x[0]):
                out.setdefault(_same_words(x[0]), x[0])
        return list(out.values())[1:]

    def cancel(self) -> None:
        if self._encoder:
            self._encoder.cancel()


class Job:
    """One stretch of speech. Work starts at the first sign of a pause and is dropped if talking resumes.

    A `live` job is only for showing the words while the person is still talking.
    """

    def __init__(self, audio: np.ndarray, phrase: int = 0, live: bool = False, last: bool = False) -> None:
        self.audio, self.phrase, self.live, self.last = audio, phrase, live, last
        self._turn = threading.Lock()  # an error and the end of the phrase can come at the same moment, and only one side may try again
        self.ended = time.monotonic()  # when its last sound was heard
        self.soft = False  # below their usual loudness, so perhaps somebody further away
        self.keep, self.decided = False, threading.Event()
        self.failed = False
        self.text: str | None = None

    def decide(self, keep: bool) -> bool:
        """Returns whether it had failed by then, so that whoever decides has to try again."""
        with self._turn:
            self.keep = keep
            self.decided.set()
            return self.failed

    def fail(self) -> bool:
        """Returns whether it was wanted by then, so that nobody else will try again."""
        with self._turn:
            self.failed = True
            return self.decided.is_set() and self.keep


class Voice:
    """`emit(kind, text)`: loading, listening, hearing, words, likely (what `heard` will say unless they go on), thinking, heard, overheard, played (what is being heard comes from this PC, or is its own voice), left out (somebody else said it), stranger (several times in a row; “another” if it is only not the voice from before), recognised, away (no microphone for now), microphone (another one is used from now on), silenced, muted, off, error."""

    def __init__(self, emit: Callable[[str, str], None]) -> None:
        self.emit = emit
        self._run: threading.Event | None = None  # set to end the current listening session
        self._transcriber: Callable[[np.ndarray], str] | None = None
        self._loading = threading.Lock()
        self._using = threading.Lock()  # held while a microphone is open: two sessions at once would pull the sound library from under each other
        self._renew, self._renewed = threading.Event(), threading.Event()  # the list of sound devices is to be read again, and was
        self._worded = -1  # the newest phrase of which words were shown
        self._further = 0  # phrases in a row that came from further away
        self._wordless = 0  # phrases in a row in which there was speech but no words
        self._silenced = False  # whether they were told that Windows has the microphone muted
        self._current: Job | None = None  # being transcribed right now
        self._next_live = 0.0
        self._speakers = Speakers()  # so that a call or a video can't give orders
        self._who: Callable | None = None  # tells voices apart
        self._beside = ThreadPoolExecutor(1, "voice")  # what can be done while the words are being worked out
        self._expected: list[str] = []
        self._near = Closest()  # and neither can someone further away
        self.nearest = True  # listen only to whoever is closest
        self.only_me = False  # and only to the voice that was learnt before
        self.names: Callable[[], list[str]] = list  # what may be named: programs, people and what is on the screen
        self.claps = False  # only listened for when a standing rule is about them
        self.muted = False
        self.loudness = 0.0  # of what is being said right now, from 0 to 1, for the glow of the button
        self.through = ""  # the microphone in use
        self.also: dict[str, list[str]] = {}  # what a short phrase may have been instead, by its sound
        self._likely = "", 0.0  # the words that the model was last asked about early, and when
        self.answering: Callable[[str], bool | None] = lambda text: False  # whether its reply to them is still to begin, None if that isn't known yet
        self.ours: Callable[[str, float, float | None], bool] = lambda text, began, follows: False  # whether these words are Flugs's own voice

    @property
    def on(self) -> bool:
        return self._run is not None and not self._run.is_set()

    def _load(self) -> None:
        with self._loading:
            if self._transcriber is None:
                self._transcriber = Transcriber()
                self._near.who = self._who = whose.load()

    def know(self, mine: tuple | None) -> None:
        """From now on only this voice, or whoever is closest."""
        self._near.mine = mine if self._who else None
        self._near.forget()

    def warm_up(self) -> None:
        """Load the speech model ahead of time, without touching the microphone."""
        def work():
            try:
                self._load()
            except Exception:
                pass  # switching the mic on tries again and reports the problem

        threading.Thread(target=work, daemon=True, name="voice-load").start()

    def start(self) -> None:
        if not self.on:
            self._run, self.muted = threading.Event(), False
            threading.Thread(target=self._listen, args=(self._run,), daemon=True, name="voice").start()

    def stop(self) -> None:
        if self._run:
            self._run.set()

    def _teller(self, ended: threading.Event) -> Callable[..., None]:
        """What one session has to say. Once another has begun, the one before it keeps quiet."""
        def tell(kind: str, text: str = "") -> None:
            if self._run is None or self._run is ended:
                if kind == "listening":
                    self._silenced = False  # if it still is, that has to be said again
                self.emit(kind, text)
        return tell

    def look_again(self) -> bool:
        """The loudspeakers are others than before, or won't open, and the sound library only sees that when it is started again.
        Whether it was: by whoever listens, who has the microphone open, or else here."""
        from .mic import renew
        if self._using.acquire(blocking=False):
            try:
                import sounddevice
                return renew(sounddevice)
            finally:
                self._using.release()
        if not self.on or self.muted:
            return False
        self._renewed.clear(), self._renew.set()
        return self._renewed.wait(2)

    def _listen(self, ended: threading.Event) -> None:
        jobs: queue.Queue = queue.Queue()
        emit = self._teller(ended)
        from .mic import WONT_OPEN, Microphone, NoMicrophone

        try:
            emit("loading", "")
            self._load()
            self._near = Closest(self._who, whose.remembered() if self.only_me else None)
            clean = Cleaner()
            cutter, claps = Segmenter(SpeechDetector(), near=self._near if self.nearest else None), ClapDetector()
            threading.Thread(target=self._transcribe, args=(jobs, ended), daemon=True, name="speech").start()
            blocks: queue.Queue = queue.Queue()
            mic = Microphone(blocks.put, RATE, BLOCK)
            until = time.monotonic() + RETRY
            while not self._using.acquire(timeout=0.05):  # the session before this one is still letting go
                if ended.is_set():
                    return
                if time.monotonic() > until:
                    raise NoMicrophone(WONT_OPEN)
            try:
                if ended.is_set():
                    return
                self._speakers.start()
                mic.open()
                if ended.is_set():
                    return
                self.through = mic.name
                emit("listening", "")
                job: Job | None = None  # the phrase that may just have ended
                live: Job | None = None
                shown = -1  # the phrase of which they were shown that it is heard
                usual = self._speakers.microphone  # the one chosen in Windows when this one was opened
                without = 0  # times in a row that no sound came
                gone = False  # there was no microphone any more when they unmuted it

                def while_muted() -> None:
                    emit("muted")
                    while self.muted and not ended.wait(0.05):
                        pass

                def start_over() -> Segmenter:
                    """So that nothing carries over from before an interruption."""
                    self._drop(job)
                    self._drop(live)
                    while not blocks.empty():
                        blocks.get_nowait()
                    self._near.ended()
                    new = Segmenter(SpeechDetector(), near=self._near if self.nearest else None)
                    new.count = cutter.count
                    return new

                def settle(job: Job, audio: np.ndarray) -> None:
                    """That was all they said."""
                    if job.decide(True):  # once more, as a whole
                        job = Job(audio, cutter.count, last=True)
                        job.decide(True)
                        jobs.put(job)

                while not ended.is_set():
                    if self.muted:
                        # Really lets go of the microphone, and forgets anything half said, at once.
                        mic.rest()
                        cutter = start_over()
                        job = live = None
                        while_muted()
                        if ended.is_set():
                            return
                        cutter = start_over()  # the last sound from before may have come late
                        try:
                            mic.wake()
                            emit("listening")
                        except NoMicrophone:
                            gone = True  # another one is looked for below
                    now = self._speakers.microphone
                    usual = usual or now
                    changed = bool(now) and now != usual  # such as earphones that were plugged in, or out
                    other = changed or self._renew.is_set()
                    try:
                        block, without = None if gone else blocks.get(timeout=0.5), 0
                    except queue.Empty:  # unplugged, or taken by another program
                        block, without = None, without + 1
                        if without < 4 and not other:
                            continue
                    if block is None or other and not cutter.talking:  # a phrase that has begun is finished first
                        if cutter.talking:  # no more sound comes. They had finished if they were silent already
                            pending, job = job, None
                            if pending and (audio := cutter.finish()) is not None:
                                emit("thinking", "")
                                settle(pending, audio)
                            else:
                                self._drop(pending)
                                if self._worded == cutter.count:  # and it wasn't only a noise
                                    emit("lost", "")
                        emit("loading", "")
                        cutter = start_over()
                        job, live, until, without, before, told, gone = None, None, time.monotonic() + RETRY, 0, mic.name, False, False
                        while not ended.is_set():
                            if self.muted:
                                while_muted()
                                emit("loading", "")
                                until, told = time.monotonic() + RETRY, False
                                continue
                            try:
                                self._renew.clear()
                                mic.open()
                                self._renewed.set()
                                break
                            except NoMicrophone as exc:
                                if time.monotonic() > until and not told:  # it goes on by itself when one is there again
                                    told = True
                                    emit("away", str(exc))
                                ended.wait(1)
                        if ended.is_set():
                            return
                        if changed or mic.name != before:  # another one sounds different, and is nearer or further away
                            self._near.forget()
                            clean = Cleaner()
                        usual, self.through = self._speakers.microphone, mic.name
                        if mic.name and mic.name != before:
                            emit("microphone", mic.name)
                        emit("listening", "")
                        continue
                    mic.works()
                    if self._speakers.silenced != self._silenced:
                        emit("silenced", mic.name) if self._speakers.silenced else emit("listening")
                        self._silenced = self._speakers.silenced
                    cutter.near = self._near if self.nearest else None  # may have been changed in Settings
                    if self.claps and claps.feed(block):
                        emit("clap", "")
                    before = cutter.talking
                    cleaned = clean(block)
                    audio = cutter.feed(clean.sound, cleaned)
                    self.loudness = float(np.clip((10 * np.log10(np.mean(np.square(clean.sound, dtype=np.float64)) + 1e-9) + 52) / 30, 0, 1)) if cutter.talking else 0.0
                    soft = bool(cutter.near and cutter.near.soft)  # perhaps somebody further away, so nothing is shown until the voice is known
                    if cutter.talking and not soft and shown != cutter.count:
                        shown = cutter.count
                        emit("hearing", "")
                    if cutter.draft is not None and job is None:
                        self._drop(live)
                        live, job = None, Job(cutter.draft, cutter.count)
                        job.soft = soft
                        jobs.put(job)
                    elif job and cutter.talking and cutter.draft is None:
                        self._drop(job)  # they carried on talking
                        job = None
                    if job and cutter.talking:
                        if job.text is None and not job.decided.is_set() and not job.failed:
                            cutter.patient = 2  # nobody knows yet whether that was all, and nothing can be done before the words are known
                        elif at_once(job.text or ""):
                            audio = cutter.finish()
                        else:
                            cutter.patient = breath(job.text or "")
                            cutter.free = bool(job.text) and self._being_answered(job.text)
                    if audio is not None:
                        emit("thinking", "")
                        if job is None:
                            self._drop(live)
                            live, job = None, Job(audio, cutter.count)
                            jobs.put(job)
                        settle(job, audio)
                        job = None
                    elif before and not cutter.talking:
                        self._drop(live)
                        live = None
                        emit("listening", "")
                    elif cutter.talking and job is None and (live is None or live.decided.is_set()) \
                            and time.monotonic() >= self._next_live and (words := cutter.so_far()) is not None:
                        live = Job(words, cutter.count, live=True)
                        live.soft = soft
                        jobs.put(live)
            finally:
                try:
                    mic.close()
                finally:
                    self._using.release()
        except NoMicrophone as exc:
            emit("error", str(exc))
        except Exception as exc:
            emit("error", f"The microphone isn't working: {exc}")
        finally:
            ended.set()
            if self._run is None or self._run is ended:  # or they are the next session's by now
                self._speakers.stop()
            jobs.put(None)
            emit("off")

    def _look_again(self, text: str) -> bool:
        """A word or two may be something else that sounds much the same. Whether that is so."""
        try:
            others = self._transcriber.others(text) if hasattr(self._transcriber, "others") else []
        except Cancelled:
            raise
        except Exception as exc:  # the words are there, whatever happens here
            traceback.print_exception(exc)
            return False
        self.also.pop(text, None)
        if others:
            self.also[text] = others
            while len(self.also) > 20:
                self.also.pop(next(iter(self.also)))
        return bool(others)

    def _drop(self, job: Job | None) -> None:
        if job and not job.decided.is_set():
            job.decide(False)
            if self._current is job and hasattr(self._transcriber, "cancel"):
                self._transcriber.cancel()

    def _expect(self) -> None:
        names = self.names()
        if names != self._expected:
            self._transcriber.expect(names)
            self._expected = names

    def _being_answered(self, text: str) -> bool:
        """Whether the model has been asked about these words already and hasn't begun its reply. Until then nothing could be done
        with them, so whoever only stops to think can go on. People do that more often than they are quick."""
        said, since = self._likely
        if said != text:
            return False
        made = self.answering(text)
        return time.monotonic() < since + 0.15 if made is None else made

    def _transcribe(self, jobs: queue.Queue, ended: threading.Event) -> None:
        self._known, self._phrase = None, None  # what is already understood of the phrase being spoken, and which one that is
        emit = self._teller(ended)
        while (job := jobs.get()) is not None:
            if ended.is_set():
                return  # switched off: forget anything not yet understood
            if job.decided.is_set() and not job.keep:
                continue
            try:
                self._understand(job, ended, emit)
            except Exception as exc:  # whatever it was, the next words, such as “stop”, have to be heard
                wanted = job.fail()
                traceback.print_exception(exc)
                if wanted and not job.last:
                    again = Job(job.audio, job.phrase, last=True)
                    again.decide(True)
                    jobs.put(again)
                elif wanted:
                    emit("error", f"Couldn't understand the audio: {exc}")
                    if not self.muted:
                        emit("listening")
            finally:
                self._current = None
                if job.live:
                    job.decide(False)

    def _understand(self, job: Job, ended: threading.Event, emit: Callable[..., None]) -> None:
        follow = getattr(self._transcriber, "follow", None)
        started = time.monotonic()
        self._current = job
        if job.phrase != self._phrase and hasattr(self._transcriber, "expect"):
            self._beside.submit(self._expect).add_done_callback(_complain)  # in time for the end of the phrase
        if job.phrase != self._phrase:
            self._near.begin()
        voice_of = self._beside.submit(self._near.prepare, job.audio, not job.live) if follow and self.nearest and self._near.print is not None \
            and (len(job.audio) > 1.3 * RATE and self._near.looked != job.phrase if job.live else not self._near.sure() or echoing(job.audio)) else None
        if voice_of and job.live:
            self._near.looked = job.phrase
        try:
            if follow:
                before = self._known if job.phrase == self._phrase else None
                known = follow(job.audio, before, live=True) if job.live else follow(job.audio, before)
                self._known, self._phrase = known, job.phrase
                if voice_of:
                    wait([voice_of], timeout=1)  # done long before the words, or not worth waiting for
                theirs = known if not self.nearest else Heard(self._near.words(known, job.audio, quick=job.live), known.seconds)
                if is_stop(known.text):
                    theirs = known  # whoever calls stop, it stops
                text = steady(theirs, before) if job.live else address.written(self._transcriber.names.mend(theirs.words)) if hasattr(self._transcriber, "names") else theirs.text
            else:
                known, text = None, self._transcriber(job.audio)
        except Cancelled:
            return
        finally:
            self._current = None
        overheard = False
        if text and not is_stop(text):
            measure = getattr(self._speakers, "follows", None)
            overheard = self._speakers.said(job.audio, RATE, job.ended) or self.ours(
                text, job.ended - len(job.audio) / RATE + LEAD, measure(job.audio, RATE, job.ended) if measure else None)
        if job.live:
            # The first words are what shows that it is listening, so there's no rest until some are up
            self._next_live = time.monotonic() + REST * (time.monotonic() - started) * bool(text)
            if job.soft and not self._near.sure():
                return
            if text and not job.decided.is_set() and not ended.is_set() and not self.muted:
                self._worded = job.phrase
                emit("played") if overheard else emit("words", text)
            return
        ready = bool(text) and not overheard and not at_once(text) and not unfinished(text)
        if ready:
            self._likely = text, time.monotonic()  # before the words are known to whoever decides when the phrase is over
        job.text = text
        if ready and not job.decided.is_set() and not self.muted:
            emit("likely", text)
        if text and not overheard and not is_stop(text) and self._look_again(text) and ready and not job.decided.is_set() and not self.muted:
            emit("likely", text)  # asked again, now with both readings. It passes while the end of the phrase is awaited
        while not job.decided.wait(0.1):
            if ended.is_set():
                return
        if ended.is_set() or not job.keep:
            return
        if text:
            emit("overheard" if overheard else "heard", "" if overheard else text)
        if follow and self.nearest and not text and known and known.words:
            emit("left out")
            if len(known.words) > 2 and (self._near.mine or self._near.close_by):
                self._near.strangers += 1
                if self._near.strangers == 3:
                    emit("stranger", "" if self._near.mine else "another")
            elif len(known.words) > 2 and job.soft:
                self._further += 1
                if self._further == 3:
                    emit("stranger", "further")
        if text and not overheard:
            self._further = self._wordless = 0
        elif known and not known.words and not job.soft and len(job.audio) > 1.5 * RATE:
            self._wordless += 1
            if self._wordless == 2:  # once may have been a cough or a chair
                emit("unclear")
        if text and follow and self.nearest and not overheard:
            try:
                self._near.words(known, job.audio, learn=True)  # this was them, so remember how they sound
                self._near.strangers = 0
                if self.only_me and not self._near.mine and (learnt := self._near.learnt()):
                    whose.remember(*learnt)
                    self._near.mine = learnt
                    emit("recognised")
            except Exception as exc:  # the words are out already
                traceback.print_exception(exc)
        if not self.muted:
            emit("listening")
