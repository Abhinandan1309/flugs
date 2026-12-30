"""What each button opens, learnt from use, so the model can write ahead with names that are right.

After a click, the app notes which controls came up that weren't there before. The next time that button is in
view, the model is told what it leads to. Only names of buttons, menus and fields are kept, on this PC; never
what is in a field, nor links, list rows and tabs, which are usually somebody's content. Sites are kept as a code.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from . import safety
from .uia import SHELL, page_site

FILE = Path(__file__).resolve().parent.parent / "learned.json"
OPENERS = {"button", "splitbutton", "menuitem"}
KEEP = {"button", "splitbutton", "menuitem", "edit", "combobox", "checkbox", "radio"}
FEW, MOST, SHOWN, APPS = 1, 14, 12, 60  # new controls worth noting, kept for each button, buttons told about, apps kept
WATCHED = 3  # times a button did nothing final before it counts as harmless. The first time a form may only have had a mistake in it
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
CONTENT = re.compile(r"\d{3}|@|https?:|\n")  # numbers, addresses, links


def place(window) -> str:
    """An app, or in a browser the site."""
    process = window.process.lower()
    if process not in BROWSERS:
        return process
    site = page_site(window.title)
    site = re.sub(r" - (?:Personal|Profile).*$", "", site)
    return f"{process} {hashlib.sha256(site.encode()).hexdigest()[:12]}"  # a title can be private, so it isn't kept readable


def _names(elements) -> dict[str, None]:
    return dict.fromkeys(e.name.strip() for e in elements
                         if e.kind in KEEP and not e.password and 1 < len(e.name.strip()) <= 40 and not CONTENT.search(e.name))


class Learned:
    def __init__(self, file: Path | None = ...) -> None:
        file = FILE if file is ... else file
        self.file, self._lock = file, threading.Lock()
        self.apps: dict[str, dict[str, list[str]]] = {}
        self._clicked: tuple | None = None
        self._last: tuple | None = None  # the same for a click that had no pause, to see whether it did something final
        try:
            data = json.loads(file.read_text("utf-8")) if file and file.exists() else {}
            self.apps = {a: {b: [str(n) for n in names][:MOST] for b, names in buttons.items()} for a, buttons in data.items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass  # a damaged file only costs what was learnt

    def clicked(self, window, element, elements, words: set[str] | None = None) -> None:
        """A control was clicked while these were in view. `words` is what the window said, if it isn't known yet what the button does."""
        name = element.name.strip() if element else ""
        good = element and element.kind in OPENERS and 1 < len(name) <= 40 and not CONTENT.search(name)
        self._clicked = (place(window), name, set(_names(elements))) if good else None
        self._last = (place(window), name, words) if good and words is not None else None

    def nothing(self) -> None:
        self._clicked = self._last = None

    def _learn_final(self, window, elements) -> None:
        """“Message sent” right after a button that got no pause: from now on it does."""
        last, self._last = self._last, None
        if last and place(window) == last[0] and (seen := elements() if callable(elements) else elements):  # nothing at all: it couldn't be read
            kind = safety.happened(last[2], seen)
            with self._lock:
                known = self.apps.setdefault("final " + last[0], {})
                known[last[1]] = [kind] if kind else [*known.get(last[1], []), ""][:WATCHED]
                while len(known) > 80:
                    known.pop(next(iter(known)))

    def wonders(self, window, name: str) -> bool:
        """Whether it has yet to be seen what this button does. Looking costs a moment, so it's done only a few times."""
        seen = self.apps.get("final " + place(window), {}).get((name or "").strip(), [])
        return safety.unknown(name or "") and not any(seen) and len(seen) < WATCHED

    def final(self, window, name: str) -> str:
        """What this button turned out to do for good, if that was seen before."""
        kind = (self.apps.get("final " + place(window)) or {}).get((name or "").strip()) or [""]
        return kind[0] if kind[0] in safety.KINDS else ""

    def looked(self, window, elements, everything=None) -> None:
        """The first view after that click."""
        self._learn_final(window, everything or elements)
        clicked, self._clicked = self._clicked, None
        if not clicked:
            return
        app, button, before = clicked
        if window.cls in SHELL or window.process.lower() != app.split(" ")[0]:
            return  # something else came to the front, which that button has nothing to do with
        new = [n for n in _names(elements) if n not in before]
        with self._lock:
            known = self.apps.setdefault(app, {})
            if len(new) >= FEW:
                old = known.pop(button, [])
                known[button] = ([n for n in new if n in old] + [n for n in new if n not in old])[:MOST]  # what always comes, first
                while len(known) > 80:
                    known.pop(next(iter(known)))
                self.apps[app] = self.apps.pop(app)  # the newest last
                while len(self.apps) > APPS:
                    self.apps.pop(next(iter(self.apps)))
            elif not known:
                self.apps.pop(app)

    def tell(self, window, elements) -> list[str]:
        """Lines for the model about the buttons in view."""
        known = self.apps.get(place(window))
        if not known:
            return []
        here = {e.name.strip() for e in elements if e.kind in OPENERS}
        lines = [f"“{b}” opens: {', '.join(names)}" for b, names in reversed(known.items()) if b in here]
        return ["Known from earlier use (may have changed):", *lines[:SHOWN]] if lines else []

    def save(self) -> None:
        if self.file:
            try:
                with self._lock:
                    self.file.write_text(json.dumps(self.apps, ensure_ascii=False, indent=0), "utf-8")
            except OSError:
                pass

    def forget(self) -> None:
        self.apps, self._clicked = {}, None
        if self.file:
            self.file.unlink(missing_ok=True)


# Shortcuts that save the most steps in each program. Only sent while it is in front.
TERMINAL = ("type one command, press enter, and read what it printed before the next one. Its text is given to you letter by letter. For something that takes long, "
            "watch until it has ended. ctrl+c stops it. Check where you are and what is there now before you change anything, and look at the outcome after. "
            "If a step fails, read the error and don't go on to the next step")
SHELLS = ("powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe", "wsl.exe", "bash.exe", "mintty.exe")
TIPS = dict.fromkeys(SHELLS, TERMINAL) | {
    "excel.exe": "f2 edits a cell, ctrl+; types today's date, alt+= sums, ctrl+t makes a table, ctrl+shift+l filters, ctrl+space selects the "
                 "column, ctrl+d fills down, ctrl+shift+5 shows percent, ctrl+shift+1 shows two decimals, shift+f11 adds a sheet, f12 is Save As",
    "winword.exe": "ctrl+h replaces, ctrl+alt+1 makes a heading 1, ctrl+shift+n goes back to normal text, ctrl+shift+l makes a bullet, ctrl+enter "
                   "starts a page, f12 is Save As",
    "powerpnt.exe": "ctrl+m adds a slide, ctrl+enter moves from the title to the points and after the last box adds a slide, f5 starts the show, "
                    "tab moves between boxes when none is being edited, f12 is Save As",
    "outlook.exe": "ctrl+n is a new item, ctrl+r replies, ctrl+shift+r replies to all, ctrl+f forwards, ctrl+2 opens the calendar, ctrl+e searches",
    "olk.exe": "ctrl+n is a new mail, ctrl+r replies, ctrl+shift+r replies to all, ctrl+e searches",
    "ms-teams.exe": "ctrl+e searches for people and chats, ctrl+n starts a chat, ctrl+shift+m mutes in a call",
    "explorer.exe": "alt+d goes to the address, f2 renames, ctrl+shift+n makes a folder, alt+enter shows properties, ctrl+f searches",
    "notepad.exe": "ctrl+n starts a new, empty note, ctrl+h replaces, ctrl+shift+s is Save As",
    "code.exe": "ctrl+p opens a file by name, and name:42 goes to line 42, ctrl+shift+p runs any command, ctrl+shift+f searches all files, ctrl+` shows the "
                "terminal, ctrl+shift+g shows the Git changes, f12 goes to the definition, f5 starts debugging",
    "chrome.exe": "ctrl+l goes to the address, ctrl+t opens a tab, ctrl+f searches the page",
    "msedge.exe": "ctrl+l goes to the address, ctrl+t opens a tab, ctrl+f searches the page",
    "firefox.exe": "ctrl+l goes to the address, ctrl+t opens a tab, ctrl+f searches the page",
}


def tips(window) -> str:
    return TIPS.get(window.process.lower(), "")
