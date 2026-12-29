"""Notices when a task goes round in circles, and when nobody has looked at the result yet.

A model that repeats a step that isn't working can do so for ever. The app counts instead of trusting it:
first it says so and asks for another way, and if that doesn't help it stops and asks the person.
"""
from __future__ import annotations

import ctypes
import re
import time
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np

from . import dates
from .values import mistyped, plain, values

ADVISE_FAILED, STOP_FAILED = 2, 4  # the same step failing this often
STILL = 4  # different steps in a row that changed nothing at all
ADVISE_SAME, STOP_SAME = 3, 6  # the same step on a screen that still looks the same
ADVISE_ANY, STOP_ANY = 4, 8  # different steps failing one after another
UNDONE = 3, 5, 7  # how often it took back its own work without getting on: advise, ask for an honest end, end it
OLD_GROUND = 24, 36, 46  # the same for steps that were all taken before and brought up nothing that wasn't there before
FINE = 2.0  # difference in brightness that a block of the screen may have and still look the same
TURNS = 3, 8  # changes of direction while only scrolling: advise, stop
TAKES_BACK = re.compile(r"\bundo\b", re.I)
LOOKS_ONLY = {"scroll", "move", "find", "read", "zoom"}
MAKES = {"capture"}
SAME_PICTURE = 6  # average brightness may differ this much in every part of the window
SEEN_ALREADY = {"scroll", "move", "wait", "read"}  # nothing to check afterwards
WAYS_OUT, GOT_ON = 5, 20
LONG = 10  # actions after which the request itself is worth reading again
CHECKS = {"unseen": 2, "day": 1, "unsent": 1, "failed": 1, "unsaved": 2, "waiting": 1, "nofile": 2, "sheet": 1, "undrawn": 1, "long": 1}  # how often each reason may hold up a “done”
WRONG_CELL = re.compile(r"#(?:REF!|NAME\?|VALUE!|DIV/0!|N/A|NULL!|NUM!|SPILL!|CALC!)")
UNSAVED = re.compile(r"^\s*[*●•]|\*\s*(?:[-—–]|$)|[●•]")

DRAWS = re.compile(r"\b(?:draw|sketch|doodle|paint)\b(?! up)|\badd (?:a |an |another |some )(?:line|circle|arrow|square|rectangle|triangle)s?\b", re.I)

FILE = re.compile(r'([a-zA-Z]:)\\(?:[^\\/:*?"<>|\r\n]+\\)*[^\\/:*?"<>|\r\n]+\.\w{1,5}')
FILE_WAIT = 1.0  # a program may still be writing it


def on_this_pc(file: str) -> bool:
    """Only drives of this PC are asked: a network drive that is away could hold everything up for many seconds."""
    return ctypes.windll.kernel32.GetDriveTypeW(file[:2] + "\\") in (2, 3, 6)  # removable, fixed, in memory


ANOTHER_WAY = ("Don't do it the same way again. Try something different: a keyboard shortcut, a menu, find, "
               "a search box, or closing whatever is in the way. If there is no other way, use ask.")


def signature(action: dict, obs) -> tuple:
    """The same step has the same signature, even when the control has got another number since."""
    def named(key: str):
        element = obs.by_id.get(action[key]) if isinstance(action.get(key), int) else None
        return (element.kind, element.name, element.near) if element else action.get(key)

    def near(value):
        return round(value / 10) if isinstance(value, (int, float)) else value
    rest = tuple(sorted((k, str(v)) for k, v in action.items()
                        if k not in ("do", "id", "to_id", "x", "y", "to_x", "to_y", "again", "more", "quick")))
    return (action.get("do"), named("id"), named("to_id"), near(action.get("x")), near(action.get("y")),
            near(action.get("to_x")), near(action.get("to_y")), rest)


def describe(action: dict, obs) -> str:
    element = obs.by_id.get(action["id"]) if isinstance(action.get("id"), int) else None
    what = (element.name if element else "") or next(
        (str(action[k]) for k in ("text", "keys", "target", "where", "on", "for") if action.get(k)), "")
    return f"{action.get('do')} “{what[:50]}”" if what else str(action.get("do"))


def same_thing(action: dict, obs) -> tuple:
    """What a step is about, to tell which earlier failure a success settles. The text to type may have been put another way since."""
    if action.get("do") == "type":
        return "type", obs.window.hwnd
    return describe(action, obs), obs.window.hwnd


def looks(obs) -> tuple:
    return obs.window.hwnd, obs.window.title, tuple((e.kind, e.name, e.value, e.rect, e.focused, e.state) for e in obs.elements)


def same_picture(a: np.ndarray | None, b: np.ndarray | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.shape == b.shape and int(np.abs(a.astype(np.int16) - b.astype(np.int16)).max()) <= SAME_PICTURE


def untouched(a: np.ndarray | None, b: np.ndarray | None) -> bool:
    """Is the whole screen as it was, down to a dot in a drawing? Only a blinking text cursor may differ: thin and upright."""
    if a is None or b is None or a.shape != b.shape:
        return False
    rows, columns = np.nonzero(np.abs(a[:-24].astype(np.int16) - b[:-24].astype(np.int16)) > 8)  # not the clock at the bottom
    return not len(rows) or int(columns.max() - columns.min()) <= 2 and int(rows.max() - rows.min()) >= 5


def coarse(grey: np.ndarray | None) -> np.ndarray | None:
    """The screen in blocks of 8 dots. Even one changed word shows in it, and a hundred of them can be compared in no time."""
    if grey is None or grey.shape[0] < 32 or grey.shape[1] < 8:
        return None
    part = grey[:(len(grey) - 24) // 8 * 8, :grey.shape[1] // 8 * 8]  # not the clock at the bottom
    return part.reshape(part.shape[0] // 8, 8, -1, 8).mean((1, 3), dtype=np.float32)


class Progress:
    """Counts for one task. New words from the person start it afresh."""

    all_still = False

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.failures: dict[tuple, int] = {}
        self.refused: set[tuple] = set()
        self.in_a_row = 0
        self.ways_out, self._last_way = 0, 0  # dead ends it had to leave by itself, and how much was done by the last one
        self._same: dict[tuple, tuple[tuple, np.ndarray | None, int]] = {}
        self._seen: dict[tuple, np.ndarray | None] = {}  # every screen of this task so far
        self._circle: dict[tuple, int] = {}  # steps taken since something new came up, and from which screen
        self._counted: tuple[object, set] = None, set()  # the last look at the screen, and the steps counted for it
        self._still: tuple = (None, [])  # the last view, and the steps since the screen last changed at all
        self._bare: tuple = (None, 0)  # the last view that was clicked by picture, and how many such clicks changed nothing
        self._drawn: set[tuple] = set()  # where something was dragged
        self._things: set[int] = set()  # every control and value that has been on the screen
        self._pictures: list[np.ndarray] = []  # and what the screen looked like
        self._view: tuple = (None, False)  # the last look, and whether anything in it was new
        self._typed: set[str] = set()
        self._open: set[tuple] = set()  # what has failed and hasn't worked since
        self.circled: list[str] = []  # the steps of a circle that it did not come out of
        self.got_on()
        self.marks = 0  # what was drawn or made in a file, which is another way to draw
        self.last_failed = ""  # the newest action, if it didn't work
        self.done = 0  # actions that worked
        self.checks: dict[str, int] = {}
        self.saved = False
        self.file = ""  # the full name given in a Save or Open window
        self.slips: dict[str, str] = {}  # values typed almost right, as told to the model, and what they should be

    def got_on(self) -> None:
        """Something is done for good, so what comes next is no circle with what was before."""
        self._trail: list[tuple[str, int]] = []  # the steps since then, and what each made: 2 for something new, 1 for a new stroke or shape
        self._taken: Counter = Counter()
        self._undone = self._old = self._turns = self._way = self._told_turns = 0
        self._since_undo = 0  # where in the trail
        self._told = 0  # 1 after the advice, 2 after it was asked for an honest end
        self.circled = []

    def settles(self, action: dict, obs) -> bool:
        """Did this fail before? Then the model has to be told that it worked now, or it goes by the older line."""
        return same_thing(action, obs) in self._open

    def often(self) -> list[str]:
        """What it did most of late."""
        return [s for s, _ in Counter(s for s, _ in self._trail[-40:]).most_common(5)]

    def _new_here(self, obs) -> bool:
        """Is there anything on this screen that hasn't been there before in this task?"""
        before, now = self._view[0], {hash((e.kind, e.name, e.value)) for e in obs.elements} | {hash(obs.window.title)}
        if before is obs:
            return self._view[1]
        new = not now <= self._things
        self._things |= now
        picture = coarse(obs.grey)
        if picture is not None and not any(x.shape == picture.shape and np.abs(x - picture).max() <= FINE for x in self._pictures):
            self._pictures = [*self._pictures[-79:], picture]
            new = True
        self._view = obs, new
        return new

    def _circling(self, action: dict, obs) -> tuple[str, bool]:
        """Goes over the last stretch rather than the last step: a circle through several menus is never twice quite the same."""
        kind, new = action.get("do"), self._new_here(obs)
        if kind == "scroll":
            amount = action.get("amount")
            way = 0 if not isinstance(amount, (int, float)) else 1 if amount > 0 else -1
            self._turns += bool(way and self._way and way != self._way)
            self._way = way or self._way
            if self._turns == TURNS[0] and way != 0 and self._told_turns != self._turns:
                self._told_turns = self._turns
                return ("STUCK: you are scrolling up and down over the same page. find goes straight to words on it, and read gives you all "
                        "that the window says, also what is out of view"), False
            return "", self._turns >= TURNS[1]
        self._told_turns = 0
        if kind in LOOKS_ONLY:
            return "", False
        self._turns = self._way = 0
        step = describe(action, obs)
        undo = kind == "key" and str(action.get("keys", "")).replace(" ", "").lower() == "ctrl+z" or kind == "click" and bool(TAKES_BACK.search(step))
        text = " ".join(str(action.get("text", "")).split()) if kind == "type" else ""
        made = 2 if kind in MAKES or len(text) > 1 and text not in self._typed else 1 if kind == "drag" else 0
        self._typed |= {text} if text else set()
        if undo:
            if self._trail and not self._trail[-1][0].startswith("undo"):
                last = self._trail[self._since_undo:-1]  # the step before this is what is taken back
                self._undone = 0 if sum(m for _, m in last) >= 2 else self._undone + 1
                self._told = self._told if self._undone else 0
            self._since_undo = len(self._trail) + 1
            step = "undo"
        place = step if "“" in step or undo else f"{step} {round((action.get('x') or 0) / 100)},{round((action.get('y') or 0) / 100)}"
        known = self._taken[place] >= 2 and not new and not made
        self._old = self._old + 1 if known else max(0, self._old - 10)
        self._taken[place] += 1
        self._trail.append((step, made))
        level = max(sum(self._undone >= n for n in UNDONE) if undo else 0, sum(self._old >= n for n in OLD_GROUND))
        if level <= self._told:
            return "", False
        self._told = level
        often = self.often()
        if level == 3:
            self.circled = often
            return "", True
        circle = ", ".join(often)
        if level == 2:
            return (f"STUCK: you are still going round in the same circle ({circle}). End it here. Look at what is really there now, then use done or ask "
                    "to say plainly what is there and what isn't, and why. Don't try the same steps again"), False
        return (f"STUCK: you are going round in a circle: {circle}, over and over" + (", and you keep taking your own work back" if self._undone else "")
                + ". Nothing lasting comes of it. Stop and think what the user needs in the end. Get there by another way, such as making the thing "
                "in one go instead of changing it bit by bit, or go on with the next part and say at the end what is missing"), False

    def another_go(self) -> bool:
        """It may find its own way out of a dead end before the person is asked. Again in a long job, if it got on well in between."""
        if self.ways_out >= WAYS_OUT or self.ways_out and self.done - self._last_way < GOT_ON:
            return False
        self.ways_out, self._last_way, self.in_a_row = self.ways_out + 1, self.done, 0
        self.failures.clear()
        self._same.clear()
        self._circle.clear()
        self.got_on()
        return True

    def _round_and_round(self, sign: tuple, now: tuple, small: np.ndarray | None) -> int:
        """How often this step was taken from this screen without anything new in between. Going to and fro between two
        windows looks like work, one step at a time."""
        if now not in self._seen or not same_picture(self._seen[now], small):
            self._seen[now] = small
            self._circle.clear()
        times = self._circle[sign, now] = self._circle.get((sign, now), 0) + 1
        return times

    def is_refused(self, action: dict, obs) -> bool:
        return bool(self.refused) and signature(action, obs) in self.refused

    # Each returns what to tell the model, and whether to stop and ask the person.

    def failed(self, action: dict, obs, refused: bool = False) -> tuple[str, bool]:
        sign = signature(action, obs)
        self.last_failed = describe(action, obs)
        if refused:
            self.refused.add(sign)
            self.last_failed = ""  # it wasn't meant to work, so there is nothing to check
            return "", False
        self.in_a_row += 1
        self._open.add(same_thing(action, obs))
        times = self.failures[sign] = self.failures.get(sign, 0) + 1
        if times >= STOP_FAILED or self.in_a_row >= STOP_ANY:
            return "", True
        if times == ADVISE_FAILED:
            return f"STUCK: “{self.last_failed}” has now failed {times} times. {ANOTHER_WAY}", False
        if self.in_a_row == ADVISE_ANY:
            return f"STUCK: the last {self.in_a_row} steps all failed. {ANOTHER_WAY}", False
        return "", False

    def worked(self, action: dict, obs) -> tuple[str, bool]:
        sign = signature(action, obs)
        self.failures.pop(sign, None)
        self._open.discard(same_thing(action, obs))
        self.last_failed, self.in_a_row = "", 0
        self.done += 1
        self.marks += action.get("do") in ("drag", "draw", "note", "point")
        self.saved = self.saved or str(action.get("keys", "")).replace(" ", "").lower() in ("ctrl+s", "ctrl+shift+s")
        if action.get("do") == "type" and obs.window.cls == "#32770" and FILE.fullmatch(name := str(action.get("text", "")).strip().strip('"')):
            self.file = name
        if self._counted[0] is not obs:
            self._counted = obs, set()
        if sign in self._counted[1] or action.get("do") == "wait" or "volume" in str(action.get("keys")):
            return "", False  # pressing + five times in one go is meant
        self._counted[1].add(sign)
        circle, stop = self._circling(action, obs)
        if circle or stop:
            return circle, stop
        if action.get("do") == "drag" and sign not in self._drawn:
            self._drawn.add(sign)  # something was made at a new place. Choosing the same tool again for the next one is no circle
            self._same.clear()
            self._circle.clear()
            return "", False
        now = looks(obs)
        if action.get("do") == "click" and not isinstance(action.get("id"), int) and "x" in action and self._bare[0] is not obs:
            # A click at a bare spot of a page, wherever it was: several of them in a row that change nothing are the same mistake
            still = self._bare[0] is not None and self._bare[0].window.title == obs.window.title and untouched(self._bare[0].grey, obs.grey)
            self._bare = obs, self._bare[1] + 1 if still else 1
            if self._bare[1] == ADVISE_SAME:
                return (f"STUCK: your last {ADVISE_SAME} clicks by picture changed nothing at all, so they don't reach what you mean. Use its number from the "
                        "list, or click \"the words on it\". For the results under a search box, press down and then enter, or only enter. Or open the "
                        "page you want by its address"), False
            if self._bare[1] >= STOP_SAME:
                return "", True
        if self.all_still and action.get("do") in ("click", "key", "drag") and self._still[0] is not obs:
            last, tried = self._still
            quiet = last is not None and last.window.title == obs.window.title and untouched(last.grey, obs.grey)
            tried = [*(tried if quiet else []), describe(action, obs)]
            self._still = obs, tried
            if len(tried) == STILL + 1 and len(set(tried)) > 1:  # the newest one hasn't shown yet what it does
                return (f"STUCK: {', '.join(dict.fromkeys(tried[:-1]))}: none of these changed anything on the screen. This way isn't working. Take another "
                        "route to what the user wants, or ask them"), False
        before = self._same.get(sign)
        times = before[2] + 1 if before and before[0] == now and same_picture(before[1], obs.small) else 1
        self._same[sign] = now, obs.small, times
        rounds = self._round_and_round(sign, now, obs.small)
        if max(times, rounds) >= STOP_SAME:
            return "", True
        if rounds == ADVISE_SAME and times < ADVISE_SAME:
            return ("STUCK: you keep coming back to the same screens and nothing new has appeared on any of them. Stop going to and fro. "
                    "If something has to finish first, stay there and use watch. If only the user can clear the way, do everything "
                    "else first, then ask them."), False
        if times == ADVISE_SAME:
            return (f"STUCK: you have done “{describe(action, obs)}” {times} times and the screen looks the same each time. "
                    f"{ANOTHER_WAY}"), False
        return "", False

    def slipped(self, text: str, request: str) -> tuple[str, str] | None:
        """A value from the request that was typed almost right: (typed, asked for). Said only once, as it may be meant."""
        right = values(text)
        self.slips = {t: w for t, w in self.slips.items() if plain(w) not in right}  # typed again, correctly
        slip = mistyped(text, request)
        if not slip:
            return None
        known = self.slips.pop(slip[0], None)
        self.slips[slip[0]] = slip[1]  # the newest goes last
        return None if known else slip

    def _unsaved(self, obs, request: str) -> bool:
        return bool(UNSAVED.search(obs.window.title)) and (self.saved or bool(re.search(r"\bsav(?:e|ing)\b", request, re.I)))

    def _no_file(self) -> bool:
        """Whether the file it named in a Save window isn't there, although it should be by now."""
        if not self.file or not on_this_pc(self.file):
            return False
        until = time.monotonic() + FILE_WAIT
        while not Path(self.file).exists():
            if time.monotonic() > until:
                return True
            time.sleep(0.05)
        return False

    def _wrong_cells(self, obs) -> str:
        if not self.done:
            return ""
        bad = [f"{e.name} ({m[0]})" for e in obs.elements if e.kind == "cell" and (m := WRONG_CELL.fullmatch((e.value or "").strip()))]
        return ", ".join(bad[:4])

    def _waiting(self, obs) -> bool:
        return bool(self.done) and obs.window.cls == "#32770" and any(e.kind == "button" for e in obs.elements)

    def doubt(self, obs, unseen: list[str], request: str, unsent: str = "", whole: bool = True, answer: str = "") -> str:
        """Why a “done” shouldn't be believed yet, or nothing. `unseen` is what was done since the screen was last looked at.
        Costs a reply from the model each time, so only when there is a reason, and never for ever."""
        title = obs.window.title[:60]
        if any(kind not in SEEN_ALREADY for kind in unseen):
            reason, why = "unseen", "you have not seen what your last actions led to"
        elif unsent:
            reason, why = "unsent", "the text is still in its box, so it may not have been sent. If the screen shows that it did go, that is fine"
        elif self.done and dates.differs(request, answer, date.today()):
            reason, why = "day", ("your answer names another day than the user did. If the wrong day was chosen, change it now; "
                                  "if the day they asked for can't be had, ask them instead of taking another")
        elif self.last_failed:
            reason, why = "failed", f"your last step, {self.last_failed}, failed"
        elif self._unsaved(obs, request):
            reason, why = "unsaved", f"the title “{title}” still shows unsaved changes"
        elif self._waiting(obs):
            reason, why = "waiting", f"the window “{title}” is still waiting for an answer"
        elif self._no_file():
            reason, why = "nofile", f"there is no file “{self.file}” on this PC, so it was not saved there"
        elif bad := self._wrong_cells(obs):
            reason, why = "sheet", f"the sheet shows an error in {bad}. Put the formula right, unless it was like that before"
        elif self.done and not self.marks and DRAWS.search(request):
            reason, why = "undrawn", "nothing was drawn: you chose tools, but there was no drag that leaves a line or a shape"
        elif whole and self.done >= LONG and not self.checks:
            reason, why = "long", ("this was a long task, so compare each thing the user named, such as which one, the day, the time, the place and how many, "
                                   "with what the screen shows was chosen. Where they differ, it isn't done: put it right, or ask if it can't be had")
        else:
            return ""
        if self.checks.get(reason, 0) >= CHECKS[reason]:
            return ""
        self.checks[reason] = self.checks.get(reason, 0) + 1
        return why

    def warning(self, obs, request: str, unsent: str = "") -> str:
        """What the person should know when the model insists that it is done."""
        if unsent:
            start = " ".join(unsent.split())
            return (f"I'm not sure this was sent: “{start[:40]}{'…' if len(start) > 40 else ''}”. It still shows in its box in "
                    f"“{obs.window.title[:50]}”, so please have a look there.")
        if self.slips:
            typed, wanted = list(self.slips.items())[-1]
            return f"I typed “{typed}”, but you said “{wanted}”. Please check it."
        if self._unsaved(obs, request):
            return "The title still shows unsaved changes, so check that it was saved."
        if self._no_file():
            return f"I can't find “{Path(self.file).name}” in the folder “{Path(self.file).parent.name or self.file[:3]}”, so it may not have been saved."
        if self._waiting(obs):
            return f"The window “{obs.window.title[:60]}” is still waiting for an answer."
        return ""
