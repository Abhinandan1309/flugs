"""Catches numbers, codes and addresses from the request that were typed almost right.

A model now and then swaps two digits and then reports success. Comparing costs nothing, so it's done after every text."""
from __future__ import annotations

import re

EMAIL = r"[\w.+-]+@[\w.-]*\w"
NUMBER = r"(?<![\w.,])(?:[A-Za-z]{1,6}[-/]?)?\+?\(?\d[\d ().,/:-]*\d(?!\w)"
VALUE = re.compile(f"{EMAIL}|{NUMBER}")
SHORTEST = 4  # digits; shorter ones are near each other too often


def plain(value: str) -> str:
    return re.sub(r"[^\w@]" if "@" not in value else r"\s", "", value).lower()


def values(text: str) -> dict[str, str]:
    """Each value in a form that can be compared, and how it was written."""
    out = {}
    for m in VALUE.finditer(text):
        shown = m[0].strip(" .,:/-(")
        if "@" in shown or sum(c.isdigit() for c in shown) >= SHORTEST:
            out[plain(shown)] = shown
    return out


CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?$")


def nearly(a: str, b: str) -> bool:
    """One character wrong, missing or extra, or two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    a, b = a[i:], b[i:]
    return a[1:] == b[1:] or a[1:] == b or a == b[1:] or (a[:2] == b[:2][::-1] and a[2:] == b[2:])


def mistyped(text: str, request: str) -> tuple[str, str] | None:
    """(typed, asked for), if the text has a value that is almost one from the request."""
    asked = values(request)
    if not asked:
        return None
    typed = values(text[:20000])
    for t, shown in typed.items():
        if t in asked:
            continue
        for a, wanted in asked.items():
            if a not in typed and nearly(t, a) and bool(CLOCK.match(shown)) == bool(CLOCK.match(wanted)):  # 15:00 is no slip for 1,000
                return shown, wanted
    return None
