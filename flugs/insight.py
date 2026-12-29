"""Is the place a step aims at still what the model saw when it chose it?

A click on a listed control is checked by name just before the press. A click by picture has no name, so the picture
itself is compared: only the small piece around the place, and only for steps planned before the last one was carried out.
"""
from __future__ import annotations

import numpy as np

AROUND = 24    # pixels on each side of the place that are compared
PART = 0.3     # of that piece must have changed. A pointer or a text cursor changes less
OWN = 40       # pixels around an own click, where a button may well look pressed now
DELTA = 12     # brightness


def _moved(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.maximum(a, b) - np.minimum(a, b) > DELTA


def other(seen, now, x: int, y: int, own: list[tuple]) -> bool:
    """`x`, `y` in pixels of the screen, the pictures at half that size. `own` has the boxes that earlier steps of the same reply touched."""
    if seen is None or now is None or seen.shape != now.shape:
        return False
    if any(l - OWN <= x <= r + OWN and t - OWN <= y <= b + OWN for l, t, r, b in own):
        return False
    cut = slice(max(0, (y - AROUND) // 2), (y + AROUND) // 2), slice(max(0, (x - AROUND) // 2), (x + AROUND) // 2)
    return bool(seen[cut].size) and float(_moved(seen[cut], now[cut]).mean()) > PART
