"""Keeps a circle, arrow or label on what it's about while the window moves, scrolls or goes behind another one."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field

from . import win32
from .uia import Inspector

NUMBERS = itertools.count(1)
EVERY = 0.06  # seconds between two looks at where a control is now


@dataclass(eq=False)
class Anchor:
    hwnd: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]  # where it was, in screen pixels
    target: object = None  # the same in Qt's units, as it is drawn now
    card: object = None
    drawing: tuple | None = None
    hidden: bool = False
    seen: bool = True  # the control itself can be seen, as far as its app tells
    key: int = field(default_factory=lambda: next(NUMBERS))  # never used twice, unlike id(), or it could be taken for an older one
    found: bool = False  # it has been found at least once, so if it's missing now it has gone

    def __post_init__(self) -> None:
        left, top, *_ = win32.window_rect(self.hwnd)
        self.offset = tuple(v - (left, top)[i % 2] for i, v in enumerate(self.rect))

    def now(self) -> tuple[int, int, int, int] | None:
        """Where it is at this moment, or None if it can't be seen."""
        if not self.seen or not win32.user32.IsWindowVisible(self.hwnd) or win32.user32.IsIconic(self.hwnd):
            return None
        left, top, *_ = win32.window_rect(self.hwnd)
        rect = tuple(v + (left, top)[i % 2] for i, v in enumerate(self.offset))
        return rect if belongs(self.hwnd, rect) else None


def belongs(hwnd: int, rect: tuple[int, int, int, int]) -> bool:
    """Is it this window that shows there, and not another one on top?"""
    over = win32.window_at((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
    return over == hwnd or win32.is_own(over) or bool(over) and win32.pid_of(over) == win32.pid_of(hwnd)


class Finder:
    """Asks apps where their controls are now. On a thread of its own, so neither the drawing nor the agent waits for it."""

    def __init__(self) -> None:
        self.anchors: list[Anchor] = []
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def watch(self, anchors: list[Anchor]) -> None:
        self.anchors = [a for a in anchors if a.name]
        if self.anchors:
            self._wake.set()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="follow")
                self._thread.start()

    def _run(self) -> None:
        inspector = Inspector()  # not the agent's, which must never have to queue
        while True:
            if not self.anchors:
                self._wake.clear()
                if not self.anchors:
                    self._wake.wait()
            begun = time.monotonic()
            for a in self.anchors:
                self.look(a, inspector)
            time.sleep(max(EVERY, 2 * (time.monotonic() - begun)))  # a slow app isn't asked more than it can take

    def look(self, a: Anchor, inspector) -> None:
        left, top, *_ = win32.window_rect(a.hwnd)
        got = inspector._call("track", a.key, a.hwnd, a.kind, a.name, tuple(v + (left, top)[i % 2] for i, v in enumerate(a.offset)), timeout=1.0)
        if got is None:
            return  # no answer says nothing
        rect, shown = got
        if win32.window_rect(a.hwnd)[:2] != (left, top):
            return  # it moved while we asked; the next look will be right
        if rect and shown:
            a.offset = tuple(v - (left, top)[i % 2] for i, v in enumerate(rect))
            a.found = a.seen = True
        elif a.found:
            a.seen = False
