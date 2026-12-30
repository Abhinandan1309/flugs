"""Hadley, the voice Flugs answers with. She is made on this PC, by a small speech model (Phonon), and nothing leaves it.

Her sentence is made about four times faster than it is said, so it starts at once and the rest is waiting before it is needed.
If anything is missing or goes wrong, the voice that comes with Windows says that sentence instead."""
from __future__ import annotations

import contextlib
import ctypes
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np

HOME = Path(__file__).resolve().parent.parent / "models" / "hadley-0.10.2"
ROOM = 600  # MB that have to be free before she is loaded. She takes about 300, and 400 for a moment
AVX2 = 40  # Windows' number for what her player needs from the processor; without it, it would take Flugs down with it
AHEAD, MOST = 0.3, 1.2  # seconds of sound ready before she begins, so that a busy moment isn't heard. More on a PC where that wasn't enough
LETTER = 0.065  # seconds it takes to say one, for how long a sentence will be
QUIET = 0.01  # below this there is nothing to hear
BETWEEN = 0.22  # seconds of quiet between two sentences that were made one by one
END = 0.15  # seconds of quiet left at the end: the model gives most of a second
LATENCY, LONGEST = 0.1, 0.4  # seconds the sound card is given in advance. More on a PC that is late with it, which ready sound can't mend
LATE = 3.0  # seconds more than a sentence can take, after which the sound card is given up
KEYS = {"ctrl": "control", "alt": "alt", "shift": "shift", "win": "windows", "esc": "escape", "del": "delete"}


class NoCard(OSError):
    """Nothing is wrong with her, only with the loudspeakers."""


_card, _give_way = threading.Lock(), threading.Event()


@contextlib.contextmanager
def silence() -> Iterator[bool]:
    """While this lasts she has nothing open on the sound card: whoever starts the sound library again would pull it from under her.
    Gives whether that is so."""
    _give_way.set()
    got = _card.acquire(timeout=2)
    try:
        yield got
    finally:
        _give_way.clear()
        if got:
            _card.release()


def free_mb() -> float:
    class Memory(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *((n, ctypes.c_ulonglong) for n in ("all", "free", "a", "b", "c", "d", "e"))]
    m = Memory()
    m.size = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.free / 1e6


def spoken(text: str) -> str:
    """The same words, written the way they are said: money, long numbers and keys."""
    text = re.sub(r"(?:₹|\bRs\.?|\bINR)\s*(\d[\d,]*(?:\.\d+)?)", lambda m: m[1].replace(",", "") + " rupees", text)
    text = re.sub(r"(?<![\w.,])(\+?)(\d{2,5}(?:[ -]\d{2,5}){1,3}|\d{8,})(?![\w,]|\.\d)", _digits, text)
    text = re.sub(r"\b(ctrl|alt|shift|win)\s*\+\s*((?:\w+\s*\+\s*)*\w+)", lambda m: " ".join(KEYS.get(k.lower(), k) for k in re.split(r"\s*\+\s*", m[0])), text, flags=re.I)
    return text.replace("_", " ")


def _digits(m: re.Match) -> str:
    """A phone number, or another long one, digit by digit. A date or a range stays as it is."""
    groups = re.split(r"[ -]", m[2])
    if sum(map(len, groups)) < 8 or re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4}|\d{4}[ -]\d{4}", m[2]):
        return m[0]
    if len(groups) == 1:
        groups = [m[2][i:i + 5] for i in range(0, len(m[2]), 5)]
    return ("plus " if m[1] else "") + ", ".join(" ".join(g) for g in groups)


class Hadley:
    def __init__(self) -> None:
        self._tts, self._rate, self._lock = None, 24000, threading.Lock()
        self.failed = 0  # after two failures it stays with the voice of Windows
        self.gaps = 0  # times she ran out of sound inside the last sentence
        self.breaks = 0  # and in all of them
        self.ahead, self.latency = AHEAD, LATENCY

    @property
    def why_not(self) -> str:
        """What keeps her from speaking right now, in words for the person. Nothing if she can."""
        if self.failed > 1:
            return "she didn't work here twice. The reason is in errors.txt, and she is tried again after a restart"
        if self._tts is not None:
            return ""
        if not (HOME / "model" / "model.q8.gguf").exists():
            return "her files aren't on this PC"
        if not ctypes.windll.kernel32.IsProcessorFeaturePresent(AVX2):
            return "this PC's processor is too old for her"
        free = free_mb()
        return "" if free > ROOM else f"this PC is short of memory ({free:.0f} MB free, and she needs {ROOM})"

    @property
    def usable(self) -> bool:
        return not self.why_not

    def load(self) -> None:
        with self._lock:
            if self._tts is not None:
                return
            if str(HOME) not in sys.path:
                sys.path.append(str(HOME))
            import ptts
            ptts.set_num_threads(max(1, min(3, (os.cpu_count() or 2) - 1)))
            tts = ptts.TTS(str(HOME / "model"), lang="en")
            tts.add_voice("Hadley", str(HOME / "hadley.safetensors"))
            self._rate = tts.sample_rate
            with tts.stream("Hello.", voice="Hadley") as parts:  # the first one is slow, so nobody has to wait for it
                for _ in parts:
                    pass
            self._tts = tts

    def say(self, text: str, over: Callable[[], bool], held: Callable[[], bool] = lambda: False, more: Callable[[], str | None] = lambda: None) -> bool:
        """Says it, unless `over` says that she has to be quiet, and waits while she is `held`. Whether anything could be heard.
        `more` gives what comes after it while the answer is still being written: "" if that isn't known yet, None at the end."""
        import sounddevice
        self.load()
        with _card:
            return self._say(sounddevice, text, over, held, more)

    def _enough(self, amount: int, made: int, took: float, letters: int) -> float:
        """Seconds of sound to have ready before she begins. If this PC makes it more slowly than it is said, so much that the rest is made in time."""
        ready = amount / self._rate
        if ready < self.ahead or not made or took <= 0:
            return self.ahead
        pace = made / self._rate / took * 0.8  # it may get busier
        rest = max(0.0, letters * LETTER - ready)
        return max(self.ahead, min(MOST, rest * (1 / pace - 1)))  # longer than that, and it seems that no answer comes

    def _say(self, sounddevice, text: str, quiet: Callable[[], bool], held: Callable[[], bool], more: Callable[[], str | None] = lambda: None) -> bool:
        cut = threading.Event()

        def over() -> bool:
            if quiet() or _give_way.is_set():
                cut.set()  # and it stays so
            return cut.is_set()
        ready, made, begun, ended, self.gaps = [], threading.Event(), threading.Event(), threading.Event(), 0
        left, filling, dry = np.zeros(0, np.float32), False, 0
        unwritten, unsaid = threading.Event(), False  # all she was given is made, and the next words don't exist yet: a pause, but no fault of this PC

        def play(out, count, _time, status) -> None:
            nonlocal left, filling, dry, unsaid
            out[:] = 0
            if over():
                n = min(count, len(left), 240)
                out[:n, 0] = left[:n] * np.linspace(1, 0, n)  # cut short without a click
                raise sounddevice.CallbackStop
            if not begun.is_set() or held():
                return
            dry += bool(status and getattr(status, "output_underflow", False))  # Windows asked too late, so the card had nothing although there was enough
            whole = made.is_set()  # asked first, so that the last piece can't slip in between
            if filling:
                enough = self.ahead if unsaid else min(MOST, max(self.ahead, AHEAD) * 2)
                if not whole and len(left) + sum(map(len, tuple(ready))) < enough * self._rate:
                    return  # one rest is easier to listen to than many little breaks
                if not unsaid and any(np.abs(x).max(initial=0) > QUIET for x in (left, *ready)):  # she goes on, so it was a break and not the quiet after her last word
                    self.gaps, self.breaks, self.ahead = self.gaps + 1, self.breaks + 1, enough
            filling = unsaid = False
            while len(left) < count and ready:
                left = np.concatenate([left, ready.pop(0)])
            n = min(count, len(left))
            out[:n, 0], left = left[:n], left[n:]
            if n < count and whole:
                raise sounddevice.CallbackStop
            filling = n < count
            unsaid = filling and unwritten.is_set()

        card: list = []
        wrong: list[Exception] = []

        def open_card() -> None:
            """It takes Windows a sixth of a second, in which her first words are made already."""
            try:
                card.append(sounddevice.OutputStream(samplerate=self._rate, channels=1, dtype="float32", latency=self.latency, callback=play, finished_callback=ended.set))
                card[0].start()
            except Exception as exc:
                wrong.append(exc)
        opening = threading.Thread(target=open_card, daemon=True, name="sound card")
        opening.start()
        waiting, started, amount, since, first = [], False, 0, 0.0, 0
        try:
            while text is not None and not over():
                fresh = True  # nothing of this sentence could be heard yet
                with self._tts.stream(spoken(text), voice="Hadley") as parts:
                    for part in parts:
                        if over() or wrong:
                            break
                        part = np.asarray(part, np.float32).ravel()
                        loud = np.flatnonzero(np.abs(part) > QUIET)
                        if not len(loud):
                            waiting.append(part)  # a pause, or the end: that shows when more comes
                            continue
                        if fresh:
                            part, loud = part[max(0, loud[0] - 240):], loud - max(0, loud[0] - 240)
                            waiting = [np.zeros(round(BETWEEN * self._rate), np.float32)] if started else []
                            since, started, fresh = since or time.monotonic(), True, False
                        ready.extend((*waiting, part[:loud[-1] + 1]))
                        amount += sum(map(len, waiting)) + loud[-1] + 1
                        waiting = [part[loud[-1] + 1:]]
                        first = first or amount  # made before the clock started
                        if not begun.is_set() and amount > self._enough(amount, amount - first, time.monotonic() - since, len(text)) * self._rate:
                            begun.set()
                if wrong:
                    break
                text = more()
                if text == "":
                    begun.set()  # what there is doesn't wait for what isn't written
                    unwritten.set()
                    while not over() and not wrong and (text := more()) == "":
                        time.sleep(0.01)
                    unwritten.clear()
            if started and not over():
                ready.append(np.concatenate(waiting)[:round(END * self._rate)])
            made.set(), begun.set()
            opening.join()
            if wrong:
                raise NoCard(str(wrong[0])) from wrong[0]
            by = time.monotonic() + amount / self._rate + LATE
            while not ended.wait(0.05):
                by += 0.05 * held()
                if over() or time.monotonic() > by:
                    break
            if dry:
                self.breaks, self.latency = self.breaks + 1, min(LONGEST, self.latency * 2)
            elif not cut.is_set():
                self.latency = max(LATENCY, self.latency * 0.8)  # the PC may only have been busy for a while
            if not self.gaps and not cut.is_set():
                self.ahead = max(AHEAD, self.ahead * 0.8)
        finally:
            cut.set(), opening.join()
            for stream in card:
                stream.close()
        return started
