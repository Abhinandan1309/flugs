"""What a drag has left in a picture. A person sees at a glance whether a line is there, whether it is the one they meant, and
whether a shape is still selected. This tells it from the pixels before and after."""
from __future__ import annotations

import numpy as np

SEEN = 20  # out of 255: a smaller difference is noise
HANDLE = 9  # pixels around the corners and the middle of the sides, where a selected shape has its handles
EDGE = 4  # pixels by which a drawn line can reach out of the drag
RUN = 20  # a dash is shorter than this, also where two of them meet


def changed(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    if before.shape != after.shape:
        return np.zeros(before.shape[:2], bool)
    return np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2) > SEEN


def within(new: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """Is there more than a speck in this part?"""
    l, t, r, b = box
    return int(new[max(0, t):max(0, b), max(0, l):max(0, r)].sum()) >= 8


def _run(row: np.ndarray, length: int) -> bool:
    """Whether some row has this many marks side by side."""
    if row.shape[1] < length:
        return False
    total = np.cumsum(np.pad(row.astype(np.int32), ((0, 0), (1, 0))), axis=1)
    return bool((total[:, length:] - total[:, :-length] == length).any())


def solid(new: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """Is it a drawn shape, or only the dashes and handles around something selected? `box` is where the drag went, in `new`.
    Further out, a program may show a handle for turning it, or a small bar with buttons."""
    l, r, t, b = *sorted((box[0], box[2])), *sorted((box[1], box[3]))
    rest = new.copy()
    rest[:max(0, t - EDGE)] = rest[b + EDGE + 1:] = rest[:, :max(0, l - EDGE)] = rest[:, r + EDGE + 1:] = False
    for x in (l, (l + r) // 2, r):
        for y in (t, (t + b) // 2, b):
            if (x, y) != ((l + r) // 2, (t + b) // 2):
                rest[max(0, y - HANDLE):y + HANDLE + 1, max(0, x - HANDLE):x + HANDLE + 1] = False
    thick = rest[1:-1, 1:-1].copy()  # dashes are one or two pixels wide
    for dy, dx in ((0, 0), (0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1), (2, 2)):
        thick &= rest[dy:dy + thick.shape[0], dx:dx + thick.shape[1]]
    return within(rest, (l + EDGE + 1, t + EDGE + 1, r - EDGE, b - EDGE)) or int(thick.sum()) >= 6 or _run(rest, RUN) or _run(rest.T, RUN)


def is_closed(spots: list[tuple[int, int]]) -> bool:
    """Does the line end where it began, having been somewhere?"""
    xs, ys = [x for x, _ in spots], [y for _, y in spots]
    wide, high = max(xs) - min(xs), max(ys) - min(ys)
    (ax, ay), (bx, by) = spots[0], spots[-1]
    return len(spots) > 3 and min(wide, high) >= 8 and max(abs(ax - bx), abs(ay - by)) <= max(6, max(wide, high) // 20)


def astray(new: np.ndarray, line: list[tuple[int, int]], reach: int = 14) -> float:
    """How much of what is new lies away from the line, from 0 to 1."""
    near = np.zeros(new.shape, bool)
    for x, y in line:
        near[max(0, y - reach):y + reach + 1, max(0, x - reach):x + reach + 1] = True
    count = int(new.sum())
    return float((new & ~near).sum() / count) if count else 0.0


def tone(before: np.ndarray, after: np.ndarray, line: list[tuple[int, int]]) -> str:
    """The colour of what is new along the line, such as #ed1c24. Its soft edges are left out."""
    near = np.zeros(after.shape[:2], bool)
    for x, y in line:
        near[max(0, y - 3):y + 4, max(0, x - 3):x + 4] = True
    much = np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2) * near
    b, g, r = (int(v) for v in np.median(after[much >= max(1, 0.8 * much.max())], axis=0)[:3])
    return f"#{r:02x}{g:02x}{b:02x}"
