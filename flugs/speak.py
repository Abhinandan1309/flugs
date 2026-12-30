"""Short answers said aloud, by Hadley or a voice that comes with Windows. Nothing leaves the PC.

The microphone may hear this voice through the speakers, so `mine` tells whether words that were heard are only our own."""
from __future__ import annotations

import contextlib
import ctypes
import difflib
import queue
import re
import sys
import threading
import time
from collections.abc import Callable

from . import hadley, mic, overheard
from .hadley import Hadley, spoken

LONGEST, WAITING = 180, 3
REST = " The rest is on the screen."
ROOTS = (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices", r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices")
ECHO = 2.0  # seconds after the last word in which the microphone may still bring it
LATE = 0.35  # seconds after it in which an echo can still begin. An answer mostly begins later
APART = 0.7  # what was heard goes less well than this together with what was played: then it was a person, whatever the words.
# Measured on recorded speech: an echo of 1.5 s stays above it 93 times in 100 in an echoing room and always in a quiet one
RUN, SAME = 10, 0.85  # letters it takes to compare a run of them, and how many have to agree
ANSWERS = {"yes", "yeah", "no", "nope", "ok", "okay", "please", "sure"}
HOLDS = 1.5  # seconds she waits for the words after a sound. Without any, it was a cough or a door, and she goes on
PROOF = 2.0  # seconds she has to have spoken without the microphone noticing before it is clear that it doesn't hear her
SHORTEST = 20  # letters that are worth beginning with
UNWRITTEN = 15.0  # seconds she waits for the rest of an answer that has stopped coming
WAITS = 8.0  # seconds it waits for somebody to finish before it speaks


def _in_order(heard: str, said: str) -> float:
    """How much of what was heard is in what was said, letter by letter and in the same order."""
    return sum(b.size for b in difflib.SequenceMatcher(None, heard, said, autojunk=False).get_matching_blocks() if b.size > 2) / len(heard)


def aloud(text: str) -> str:
    """What is worth hearing of a reply: a sentence or two. Lists, code and long texts are for reading."""
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    if not lines:
        return ""
    listed = len(lines) > 2 or any(re.match(r"(?:[-*•|]|\d+[.)])\s", x) for x in lines[1:])
    said = lines[0] if listed else " ".join(lines)
    said = re.sub(r"```.*?(?:```|$)|`", "", said, flags=re.S)
    said = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", said)
    said = re.sub(r"https?://(?:www\.)?([^\s/]+)\S*", r"\1", said)
    said = re.sub(r"\b[A-Z]:\\(?:[^\\\s]+\\)*([^\\\s]+)", r"\1", said)  # only the name of a file
    said = " ".join(re.sub(r"[*_#>|]+", " ", said).split())
    if len(said) > LONGEST:
        cut = [m.end() for m in re.finditer(r"[.!?](?=\s)", said[:LONGEST])]
        said, listed = said[:cut[-1]] if cut else said[:said.rfind(" ", 0, LONGEST)] + ".", True
    return said + (REST if listed and said else "")


def whole_sentences(text: str) -> str:
    """The part of an answer that is still being written which can be said already: what ends with a sentence, in its first line.
    “Dr.”, “No.” and “3.5” end none, and a very short sentence goes together with the next."""
    ends = [m.end(1) for m in re.finditer(r"""(?:[^\W\d_]{4,}|\d{2,}|[)"”’%])([.!?]["”’)]?)\s+(?=\S)""", text.lstrip().split("\n")[0])]
    return text.lstrip()[:ends[-1]] if ends and ends[-1] >= SHORTEST else ""


class Answer:
    """One that is said while it is still being written."""
    def __init__(self, cut: int, said: str) -> None:
        self.cut, self.said, self.at = cut, said, time.monotonic()
        self._next: queue.SimpleQueue = queue.SimpleQueue()

    def goes_on(self, said: str) -> None:
        if rest := said[len(self.said):].strip():
            self._next.put(rest)
        self.said, self.at = said, time.monotonic()

    def ends(self) -> None:
        self._next.put(None)

    def more(self) -> str | None:
        try:
            return self._next.get_nowait()
        except queue.Empty:
            return "" if time.monotonic() < self.at + UNWRITTEN else None


class Talker:
    def __init__(self) -> None:
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._answer: Answer | None = None  # still being written
        self._thread: threading.Thread | None = None
        self._cut = 0  # goes up with each time it had to be quiet, so that a new sentence can't bring an old one back
        self._said: list[list] = []  # when each began, when it ended, and its words
        self.waits: Callable[[], bool] = lambda: False  # whether somebody is talking right now
        self.open: Callable[[], bool] = lambda: False  # whether the microphone is listening
        self._held = 0.0  # since when she waits for whoever made a sound
        self._broke = False  # whether they were told that her voice had breaks
        self._gave_way = False  # whether she has done that in this answer already
        self._unnoticed, self._noticed = 0.0, False  # seconds said that the microphone didn't hear, and whether it heard something this time
        self.saying = False
        self.broken = ""
        self.hadley = Hadley()
        self.by = "windows"  # or hadley
        self._windows = None  # the voice that comes with Windows, once it is needed
        self.tell: Callable[[str, str], None] = lambda kind, text: None  # for the person: "trace" for Activity, "beside" for the bar, next to the answer
        self.renew: Callable[[], bool] = lambda: False  # has the sound devices listed again
        self._through, self._asked = (-1, ""), -60.0  # the loudspeakers of the list in use, and when a new one was asked for because they failed
        self._silent = self._instead = ""  # why nothing could be heard, or not her voice, as it was told last

    def going(self, text: str) -> None:
        """An answer that is still being written, as far as it goes. Its finished sentences are said already."""
        if self.broken or not (said := aloud(whole_sentences(text))) or said.endswith(REST):
            return
        if not (a := self._answer):
            self._put(said, Answer(self._cut, said))
        elif said.startswith(a.said):
            a.goes_on(said)

    def say(self, text: str, voice: str = "") -> None:
        said, a, self._answer = aloud(text), self._answer, None
        if a:
            if said.startswith(a.said):
                a.goes_on(said)
            a.ends()
            if said.startswith(a.said):
                return
        if said and not self.broken:
            self._put(said)

    def _put(self, said: str, answer: Answer | None = None) -> None:
        self._start()
        self._answer = answer
        while self._queue.qsize() >= WAITING:  # old news
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put((self._cut, said, answer))

    def _start(self) -> None:
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="speak")
            self._thread.start()

    def warm(self) -> None:
        """An answer will be said soon. She takes a second to load, which passes while the work is done."""
        if self.by == "hadley" and not self.broken and self._queue.empty():
            self._start()
            self._queue.put((self._cut, "", None))

    def _account(self) -> None:
        """Says why they hear nothing, or another voice than the one they chose. Once, until it changes."""
        instead = self.hadley.why_not if self.by == "hadley" else ""
        if instead.split("(")[0] != self._instead:
            self._instead = instead.split("(")[0]
            if instead:
                self.tell("trace", f"The voice of Windows answers for now, not Hadley, because {instead}.")
        if self.hadley.breaks and not self._broke:
            self._broke = True
            self.tell("trace", f"Hadley ran out of sound for a moment, because this PC was busy ({hadley.free_mb():.0f} MB of memory free). She now gets more ready before she speaks.")
        silent = overheard.silent()
        if silent != self._silent:
            self._silent = silent
            if silent:
                self.tell("beside", f"I'm answering aloud, but the sound of this PC is {silent}.")

    def hush(self) -> None:
        """Be quiet at once: they are talking, or have stopped it."""
        self._cut += 1
        self._held, self._answer = 0.0, None
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def sound(self) -> None:
        """The microphone hears something while she speaks. With earphones that can only be a person, so she holds on at once;
        through loudspeakers it may be herself, and the words will tell."""
        self._noticed = True
        if self.saying and self._unnoticed >= PROOF and not self._gave_way:
            self._held = time.monotonic()
            self._gave_way = True  # once in an answer. Where others talk all day she would never get through it, and words still silence her

    def nothing(self, own: bool = False) -> None:
        """No words came of it, so she goes on. If it was her `own` voice, the microphone does hear her."""
        self._held = 0.0
        if own:
            self._unnoticed = 0.0

    @property
    def held(self) -> bool:
        return bool(self._held) and time.monotonic() - self._held < HOLDS

    def told(self, text: str, began: float, ended: float | None = None) -> list:
        """Notes what is being said aloud, so that it can be known again."""
        self._said = [x for x in self._said if x[1] is None or x[1] > time.monotonic() - 60][-20:] + [[began, ended, *self._letters(text)]]
        return self._said[-1]

    @staticmethod
    def _letters(text: str) -> tuple[set[str], str]:
        return set(re.findall(r"\w+", f"{text} {spoken(text)}".casefold())), "".join(re.findall(r"\w+", text.casefold()))

    def mine(self, heard: str, began: float | None = None, follows: float | None = None) -> bool:
        """Whether these words are what was just said aloud. The same words count as an answer if they `began` after it had finished,
        or if their sound didn't go up and down with what was played, as with earphones."""
        if follows is not None and follows < APART:
            return False
        now = time.monotonic()
        near = [w for a, b, w, _ in self._said if (b is None or b + ECHO > now if began is None else a - 0.2 <= began and (b is None or began <= b + LATE))]
        words, ours = re.findall(r"\w+", heard.casefold()), set().union(*near)
        if not words or not ours or words[0] in ANSWERS and words[0] not in ours:  # “Yes, send it to Priya”
            return False
        if sum(w in ours for w in words) >= 0.75 * len(words):
            return True
        heard_run = "".join(words)  # an echo is often misheard where two words meet: “Sent to Maya” as “Sentimaya”
        return len(heard_run) >= RUN and any(_in_order(heard_run, x[3]) >= SAME for x in self._said if x[2] in near)

    @property
    def quiet_for(self) -> float:
        """Seconds since the last word was said; less than nothing while it is being said."""
        return -1.0 if any(b is None for _, b, *_ in self._said) else time.monotonic() - max((b for _, b, *_ in self._said), default=0.0)

    @property
    def echoing(self) -> bool:
        return self.saying or self.quiet_for < ECHO

    def _pick(self, cc, voice):
        for root in ROOTS:
            try:
                found = cc.CreateObject("SAPI.SpObjectTokenCategory")
                found.SetId(root, False)
                tokens = found.EnumerateTokens()
                all_ = [tokens.Item(i) for i in range(tokens.Count)]
                english = [t for t in all_ if re.search(r"english", t.GetDescription(), re.I)]
                here = f"{ctypes.windll.kernel32.GetUserDefaultLCID():X}"  # an accent people here are used to, if there is one
                for token in sorted(english, key=lambda t: t.GetAttribute("Language").split(";")[0].upper() != here):
                    voice.Voice = token
                    return
            except Exception:
                continue  # then the usual voice of this PC has to do

    def _with_windows(self, text: str, cut: int) -> None:
        if self._windows is None:
            try:
                import comtypes
                import comtypes.client as cc
                try:
                    comtypes.CoInitializeEx(0)
                except OSError:
                    pass
                voice = cc.CreateObject("SAPI.SpVoice")
                self._pick(cc, voice)
                voice.Rate = 1
            except Exception as exc:
                self.broken = str(exc)
                return
            self._windows = voice
        self._windows.Speak(text, 1 | 2 | 16)  # don't wait, drop what is being said, and it isn't XML
        paused = False
        while not self._windows.WaitUntilDone(40):
            if paused != (now := self.held and cut == self._cut):
                paused = now
                self._windows.Pause() if now else self._windows.Resume()
            if cut != self._cut:
                self._windows.Speak("", 1 | 2)
                break

    def _same_loudspeakers(self) -> bool:
        """Whether the sound library's list still begins with what Windows plays through. Earphones may have been plugged in since."""
        now = overheard.loudspeakers()
        if self._through[0] != mic.lists or not self._through[1]:
            self._through = mic.lists, now  # listed again meanwhile
        return not now or now == self._through[1]

    def _with_hadley(self, text: str, cut: int, more: Callable[[], str | None] = lambda: None) -> bool:
        """Whether she has said it, or had to be quiet. If not, the voice of Windows says it."""
        try:
            if not self._same_loudspeakers():
                self.renew()
            try:
                heard = self.hadley.say(text, lambda: cut != self._cut, lambda: self.held, more)
            except hadley.NoCard:
                if time.monotonic() < self._asked + 60:  # a PC without any would be asked at every answer
                    raise
                self._asked = time.monotonic()
                if not self.renew():
                    raise
                heard = self.hadley.say(text, lambda: cut != self._cut, lambda: self.held, more)
            self.hadley.failed = 0
            return heard or cut != self._cut
        except hadley.NoCard as exc:  # it doesn't count: with other loudspeakers she is there again
            print(f"The loudspeakers couldn't be opened: {exc}", file=sys.stderr)
            return False
        except Exception as exc:
            self.hadley.failed += 1
            print(f"Hadley couldn't speak: {exc!r}", file=sys.stderr)
            return False

    def _run(self) -> None:
        while not self.broken:
            cut, text, answer = self._queue.get()
            if not text:
                try:
                    self._same_loudspeakers()  # so that a change before the first answer is noticed
                    if self.hadley.usable:
                        self.hadley.load()
                except Exception as exc:
                    self.hadley.failed += 1
                    print(f"Hadley couldn't be loaded: {exc!r}", file=sys.stderr)
                continue
            begun = time.monotonic()
            while cut == self._cut and self.waits() and time.monotonic() < begun + WAITS:
                time.sleep(0.04)  # never talks over them
            if cut != self._cut:
                continue
            with contextlib.suppress(Exception):  # it may only never keep the answer back
                self._account()
            note, given = self.told(text, time.monotonic()), []

            def more() -> str | None:
                if words := answer.more() if answer else None:
                    given.append(words)
                    note[2] |= self._letters(words)[0]  # before it can be heard
                    note[3] += self._letters(words)[1]
                return words
            self.saying, self._noticed, self._gave_way, heard = True, False, False, self.open()
            try:
                if self.by != "hadley" or not self.hadley.usable or not self._with_hadley(text, cut, more):
                    rest = " ".join([text, *given])
                    while rest is not None and cut == self._cut:
                        if rest:
                            self._with_windows(rest, cut)
                        else:
                            time.sleep(0.01)
                        rest = more()
            except Exception:
                pass  # no speakers, or they were just unplugged
            finally:
                self.saying = False
                note[1] = time.monotonic()
                if heard and self.open() and not self._noticed and cut == self._cut:
                    self._unnoticed += note[1] - note[0]
