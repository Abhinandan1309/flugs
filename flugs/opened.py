"""Remembers which windows we opened, so that a task can tidy up after itself without touching the person's own.

A window counts as ours when it appeared because of an “open” action. Only that one: Notepad, for example, brings back
the person's own notes from last time in more windows, and a browser adds a tab to a window that was already there.
"""
from __future__ import annotations

import re
import time

from .win32 import Window

SETTLE = 30.0  # seconds in which a program we started may still swap its splash screen for the real window
NOW, EARLIER = "now", "earlier"
WANTS = re.compile(r"\b(?:clos(?:e|ing)|quit|exit|shut)\b", re.I)
THING = r"(?:it|(?:the|my|this|that) (?:\w+ )?(?:notes?|list|text|file|document|draft|page|letter|report|paragraph))"
# Only what clearly means it, and not words of the text to be written, such as “leave until the end of March”.
# Guessing wrong here would spoil their text, and otherwise costs one more step.
OLD_TEXT = re.compile(
    r"(?:^|[,.;:]|\b(?:and|then|please|you|to|flugs)\b)\s*(?:(?:append|continue|carry on|edit|rewrite|rephrase|proofread|replace)\b|add\b.{1,80}?\bto\b)"
    rf"|\b(?:in|into|on|to|under|below) (?:my|this|that|the existing) (?:\w+ )?(?:notes?|list|text|file|document|draft)\b"
    rf"|\b(?:at|to) the (?:end|top|bottom|beginning) of {THING}\b", re.I)
NOT = re.compile(r"\b(?:don'?t|do not|never|without|not|no)\b[^.,;]{0,25}\b(?:clos(?:e|ing)|quit|exit|shut)", re.I)


def wants_closing(request: str) -> bool:
    text = request.replace("’", "'")
    return bool(WANTS.search(text)) and not NOT.search(text)


def wants_old_text(request: str) -> bool:
    """Is the request about what is already written there, as in “add milk to my list”?"""
    return bool(OLD_TEXT.search(request.replace("’", "'")))


class Opened:
    def __init__(self) -> None:
        self._mine: dict[int, tuple[int, int]] = {}  # window -> its process, and the task it was opened in
        self._task = 0
        self._windows: set[int] = set()
        self._pids: set[int] = set()
        self._until = 0.0
        self._unwritten: set[int] = set()  # windows brought up in this task and not typed in yet
        self._written: set[int] = set()
        self.last_typed = (0, "")  # the window and the words that went into it last, while nothing else has been done since
        self.whole: set[tuple[int, str]] = set()  # windows and texts that were all their box held once they had been typed in this task
        self.put: set[tuple[int, str]] = set()  # the same, with their spaces and line breaks as they were typed

    def new_task(self) -> None:
        self._task += 1
        self._unwritten.clear()
        self._written.clear()
        self.last_typed = 0, ""  # asked for again, it is meant again
        self.whole.clear()
        self.put.clear()
        self._until = 0.0  # whatever appears from now on may be the person's

    def brought(self, hwnd: int) -> None:
        """It is in front because of us, so whatever it holds hasn't been looked at by the person."""
        if hwnd not in self._written:
            self._unwritten.add(hwnd)

    def first_words(self, hwnd: int) -> str:
        """Asked just before typing, and answered once for each window and task: “ours” if we brought it up,
        “theirs” if it was in front already, so that they may mean what is in it."""
        first = "" if hwnd in self._written else "ours" if hwnd in self._unwritten else "theirs"
        self._unwritten.discard(hwnd)
        self._written.add(hwnd)
        return first

    def expect(self, windows: list[Window], hidden: set[int] = frozenset()) -> None:
        """Called just before something is opened. `hidden` holds windows out of sight, such as a chat app that only
        shows its icon by the clock: opening that brings back the person's own window."""
        self._windows, self._pids = {x.hwnd for x in windows} | hidden, {x.pid for x in windows}
        self._until = time.monotonic() + SETTLE

    def arrived(self, windows: list[Window], front: int) -> None:
        """It has opened. If several windows came at once, only the one in front is what was asked for."""
        new = [x for x in windows if x.hwnd not in self._windows]
        for x in [x for x in new if x.hwnd == front] or (new if len(new) == 1 else []):
            self._mine[x.hwnd] = x.pid, self._task

    def follow(self, windows: list[Window]) -> None:
        """A program that wasn't running before may show its real window only after a splash screen."""
        if time.monotonic() >= self._until:
            return
        for x in windows:
            if x.hwnd not in self._windows and x.pid not in self._pids and not any(self.whose(o) and o.pid == x.pid for o in windows):
                if any(pid == x.pid for pid, _ in self._mine.values()):
                    self._mine[x.hwnd] = x.pid, self._task

    def whose(self, win: Window) -> str:
        """NOW if it was opened for this task, EARLIER for one before, or nothing if it is the person's."""
        pid, task = self._mine.get(win.hwnd, (0, 0))
        if pid != win.pid or not pid:  # Windows gives numbers of closed windows to new ones
            return ""
        return NOW if task == self._task else EARLIER

    def still(self, windows: list[Window]) -> list[Window]:
        return [x for x in windows if self.whose(x)]
