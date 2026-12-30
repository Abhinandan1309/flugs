"""Dates for date fields. Browsers show the day or the month first depending on the PC, and a date typed
in the other order is taken without a word: 1 March becomes 3 January."""
from __future__ import annotations

import re
from datetime import date, timedelta

PART = re.compile(r"(day|month|year)\b", re.I)
WAYS = (re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})"),
        re.compile(r"(?P<d>\d{1,2})(?:st|nd|rd|th)?[ -](?P<m>[a-z]{3,9})\.?,?[ -](?P<y>\d{4})", re.I),
        re.compile(r"(?P<m>[a-z]{3,9})\.? (?P<d>\d{1,2})(?:st|nd|rd|th)?,? (?P<y>\d{4})", re.I))


def read(text: str) -> tuple[int, int, int] | None:
    """Year, month and day, but only from a way of writing that can't be misread. 03/01/2027 can."""
    found = next((m for way in WAYS if (m := way.fullmatch(text.strip()))), None)
    if not found:
        return None
    month = found["m"].lower()
    full = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
    if month.isdigit():
        m = int(month)
    else:
        m = next((i for i, name in enumerate(full, 1) if name == month or month in (name[:3], name[:4])), 0)
    y, d = int(found["y"]), int(found["d"])
    return (y, m, d) if 1 <= m <= 12 and 1 <= d <= 31 else None


def parts(elements, field: str) -> list:
    """The boxes for day, month and year inside this date field, in the order they are shown."""
    found = [e for e in elements if e.kind == "spinner" and (m := PART.match(e.name)) and e.name[m.end():].strip() == field]
    return sorted(found, key=lambda e: e.rect[0]) if len(found) == 3 else []


def keys(text: str, elements, focused) -> tuple[int, str] | None:
    """How far to step back to the first box, and the digits to type, or None if this isn't a date for a date field."""
    m = PART.match(focused.name) if focused.kind == "spinner" else None
    date = read(text) if m else None
    boxes = parts(elements, focused.name[m.end():].strip()) if date else []
    if not boxes:
        return None
    y, mo, d = date
    digits = {"year": f"{y:04}", "month": f"{mo:02}", "day": f"{d:02}"}
    back = next((i for i, e in enumerate(boxes) if e.name == focused.name), 0)
    return back, "".join(digits[PART.match(e.name)[1].lower()] for e in boxes)


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
MONTH = "(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
NAMED = re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {MONTH}\b|\b{MONTH}\.? (?P<e>\d{{1,2}})(?:st|nd|rd|th)?\b", re.I)
NEAR = re.compile(r"\b(day after tomorrow|tomorrow|today|tonight)\b", re.I)


def named(text: str, today: date, weekdays: bool = True) -> set[tuple[int, int]]:
    """The days a text speaks of, each as month and day."""
    out = {(MONTHS.index((m[2] or m[3])[:3].lower()) + 1, int(m["d"] or m["e"])) for m in NAMED.finditer(text)}
    for m in NEAR.finditer(text):
        day = today + timedelta({"tomorrow": 1, "day after tomorrow": 2}.get(m[0].lower(), 0))
        out.add((day.month, day.day))
    for n, name in enumerate(DAYS if weekdays else ()):
        if re.search(rf"\b{name}\b", text, re.I):  # this week's or the next one's: which is meant differs from person to person
            out |= {((day := today + timedelta((n - today.weekday()) % 7 + 7 * k)).month, day.day) for k in (0, 1)}
    return out


def differs(request: str, answer: str, today: date) -> bool:
    """Does the answer name only other days than the request does? Then one of the two is probably not as it was asked for."""
    asked, given = named(request, today), named(answer, today, weekdays=False)
    return bool(asked and given and not asked & given)
