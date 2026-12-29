"""Steps the model writes before it has seen the screen they are for.

A model that must look after every new window needs a whole reply for each one. When it knows what is coming, it
can name the next control instead ("on":"Save"), and the app waits for that control, checks that it is the only
one with that name, and carries on. Anything unexpected ends the reply, and the model gets a fresh view as usual.
So a good guess saves a round trip, and a wrong one costs less than a second.
"""
from __future__ import annotations

import re

from . import instant
from .executor import ActionFailed, Observation, by_words
from .uia import Element

AIMED = ("click", "move")
LIMIT, OPENING = 8.0, 15.0  # the longest to wait for a control, and for one in an app that is just starting
GIVE_UP, SLOW_START = 0.7, 3.0  # or this long on a screen that has stopped changing
UNANSWERED = 3.0  # or this long while the last step has brought up nothing at all: slow pages stay still at first
LOADING = 5.0  # or this long while a loading spinner is turning or a web page is still blank


def by_name(action: dict) -> str:
    """The name of the control this action is meant for, if it was named ahead."""
    on = action.get("on")
    return on.strip() if action.get("do") in AIMED and isinstance(on, str) and "id" not in action and "x" not in action else ""


def waits_for(action: dict) -> str:
    text = action.get("for")
    return " ".join(text.split()) if action.get("do") == "wait" and isinstance(text, str) else ""


def is_written_ahead(action: dict) -> bool:
    return bool(by_name(action) or waits_for(action))


def makes(action: dict) -> bool:
    """Whether this needs nothing from the screen as it was, such as a capture of something that is looked for by its words."""
    kind = action.get("do")
    return by_words(action)


def _plain(name: str) -> str:
    return re.sub(r"\s*[:*]+$", "", instant._label(name))


def pick(name: str, elements: list[Element]) -> Element | None:
    """The one control called this. None if it isn't there, and ActionFailed if it isn't clear which one is meant."""
    wanted = _plain(name)
    hits = [e for e in elements if e.kind in instant.CLICKABLE and _plain(e.name) == wanted]
    if len(hits) > 1:  # a field and the button that opens it, or a list and its open row, share a name
        focused = [e for e in hits if e.focused]
        hits = focused if len(focused) == 1 else hits
    if len(hits) > 1:
        raise ActionFailed(f"{len(hits)} controls are called “{name[:60]}”. Look, and use the id of the right one")
    return hits[0] if hits else None


def blank_page(elements: list[Element]) -> bool:
    """A browser page without a name has not arrived yet, even when nothing on the screen moves."""
    pages = [e for e in elements if e.kind == "document"]
    return bool(pages) and not any(e.name or e.value for e in pages)


def answered(before: Observation, now: Observation) -> bool:
    """Whether anything has come up, or gone, since the last step. A button that lights up under the pointer is no answer yet."""
    names = lambda obs: {(e.kind, e.name) for e in obs.elements if e.kind != "text"}
    return (before.window.hwnd, before.window.title) != (now.window.hwnd, now.window.title) or names(before) != names(now)


def appeared(text: str, obs: Observation) -> bool:
    low = text.casefold()
    return low in obs.window.title.casefold() or any(low in e.name.casefold() or low in (e.value or "").casefold() for e in obs.elements)
