"""What a step did to the screen, told to the model in a line.

“Clicked Save” says what was done, not what came of it. Some pages don't answer at all, and without a word about that a model
goes on looking for ever, or presses the button again and sends or pays twice.
"""
from __future__ import annotations

from collections import Counter

import numpy as np

from .progress import untouched

NOTHING = "nothing on the screen has changed"
MOST = 4  # names of each sort
AROUND = 8  # dots round a control, in the picture of half the size: its frame and glow
SPOT = 0.25  # of the screen; more than that isn't one place any more


def _names(obs) -> Counter:
    return Counter(" ".join(e.name.split())[:50] for e in obs.elements if e.name.strip())


def _held(obs) -> dict:
    return {(e.kind, e.name, e.near): (e.value, e.state) for e in obs.elements if e.name}


def _listed(names: list[str]) -> str:
    return ", ".join(f"“{n}”" for n in names[:MOST]) + (f" and {len(names) - MOST} more" if len(names) > MOST else "")


def where(before: np.ndarray | None, after: np.ndarray | None) -> tuple[float, float, float] | None:
    """The middle of what changed in the picture, in thousandths, and how much of the screen it spans."""
    if before is None or after is None or before.shape != after.shape:
        return None
    rows, columns = np.nonzero(np.abs(before[:-24].astype(np.int16) - after[:-24].astype(np.int16)) > 8)  # not the clock
    if not len(rows):
        return None
    h, w = before.shape[:2]
    top, bottom, left, right = rows.min(), rows.max() + 1, columns.min(), columns.max() + 1
    return (left + right) * 500 / w, (top + bottom) * 500 / h, float((right - left) * (bottom - top)) / (w * h)


def changes(before, after, seen=lambda x, y: (x, y), moving: np.ndarray | None = None) -> str:
    """`seen` puts a place the way the model gives places. `moving` marks where a video or the like was playing all along."""
    if before.window.hwnd != after.window.hwnd:
        return f"“{(after.window.title or after.window.cls)[:60]}” is in front now"
    said = []
    if before.window.title != after.window.title:
        said.append(f"the window is called “{after.window.title[:60]}” now")
    old, new = _names(before), _names(after)
    if came := [n for n in (new - old)]:
        said.append("new: " + _listed(came))
    if gone := [n for n in (old - new)]:
        said.append("gone: " + _listed(gone))
    held, holds = _held(before), _held(after)
    if other := [k for k in holds if k in held and held[k] != holds[k]]:
        said.append("different now: " + ", ".join(f"“{k[1][:50]}”" + (f" holds “{holds[k][0][:60]}”" if holds[k][0] else f" is {holds[k][1]}" if holds[k][1] else " is empty")
                                                 for k in other[:MOST]) + (f" and {len(other) - MOST} more" if len(other) > MOST else ""))
    if said:
        return "; ".join(said)
    old, new = before.grey, after.grey
    if moving is not None and old is not None and new is not None and old.shape == new.shape == moving.shape:
        old, new = np.where(moving, 0, old), np.where(moving, 0, new)
    if untouched(old, new):
        return NOTHING
    if (spot := where(old, new)) is None:
        return NOTHING
    x, y = seen(spot[0], spot[1])
    return "the same controls are there, but the picture changed" + (f" around {x:.0f},{y:.0f}" if spot[2] < SPOT else "")


class Press:
    """The press of a button after other steps in the same reply. What those changed says nothing about the press itself."""

    def __init__(self, grey: np.ndarray | None, button, box=None, used=()) -> None:
        self.grey, self.button, self.box = grey, button, box  # the screen just before it, and the box that was filled in last
        self.used = tuple(used)  # what the steps before it used: a list, say, may show its new choice only now

    def quiet(self, now, still: np.ndarray | None = None) -> bool:
        """Has nothing else on the screen changed since? The button itself lights up, and the box loses its cursor, whatever comes of it."""
        old, new, b = self.grey, now.grey, self.button
        if old is None or new is None or old.shape != new.shape:
            return False
        same = next((e for e in now.elements if (e.kind, e.name) == (b.kind, b.name)), None)
        if same is None or (same.state, same.value, same.enabled) != (b.state, b.value, b.enabled):
            return False
        if self.box and any((e.kind, e.name) == (self.box.kind, self.box.name) and not e.value for e in now.elements):
            return False  # emptied, as many forms do once they have taken it
        differs = np.abs(old.astype(np.int16) - new.astype(np.int16)) > 8
        differs[-24:] = False  # not the clock
        if still is not None and still.shape == differs.shape:
            differs &= ~still
        for e in (b, self.box, *self.used):
            if e:
                l, t, r, u = ((e.rect[i] - now.origin[i % 2]) // 2 for i in range(4))  # that picture has half the size
                differs[max(0, t - AROUND):max(0, u + AROUND), max(0, l - AROUND):max(0, r + AROUND)] = False
        return not differs.any()


class Answer:
    """What the screen answers to a step, for as long as nothing else is done. A slow page answers after the model has been told
    that nothing changed, or in stages, so each new look puts the same line right."""

    def __init__(self, before, at: float, failed: bool = False, moving: np.ndarray | None = None, press: Press | None = None) -> None:
        self.before, self.at, self.moving, self.press = before, at, moving, press
        self.failed = failed  # it was reported as failed, so only what shows after all is worth a line
        self.effect = NOTHING
        self.unheard = False  # the button pressed last hasn't answered yet, whatever the steps before it changed
        self.once = ""  # the last thing that was seen to change
        self.line = ""

    def look(self, now, when: float, seen=lambda x, y: (x, y), moving: np.ndarray | None = None) -> str:
        """The line to tell. Empty if there is nothing to say."""
        still = self.moving & moving if self.moving is not None and moving is not None and self.moving.shape == moving.shape else None
        self.effect = changes(self.before, now, seen, still)
        after = f"{max(0.0, when - self.at):.1f} s"
        if self.effect != NOTHING:
            self.once = self.effect
            said = self.effect + (f" ({after} after the step that failed)" if self.failed else "")
            self.unheard = bool(self.press and not self.failed and now.window.hwnd == self.before.window.hwnd and self.press.quiet(now, still))
            if self.unheard:
                said += (f". That came from the steps before. After the last one, the click on “{self.press.button.name[:50]}”, nothing else on the screen has changed so far ({after}). "
                         "Look whether it worked before you count on it or press it again")
        elif self.once:
            said = f"{self.once}. But that is gone again, and the screen is as it was before the step"
        elif self.failed:
            return ""
        else:
            said = f"{NOTHING} so far, {after} after it"
        return f"AFTER THAT: {said}"
