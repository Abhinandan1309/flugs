"""Carries out one action at a time, after the safety rules have had their say."""
from __future__ import annotations

import contextlib
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable
from urllib.request import url2pathname

import numpy as np
from PIL import Image

from . import apps, capture, dates, explorer, files, ink, safety, toolbars, uia, win32
from .instant import BROWSERS
from .opened import NOW, Opened
from .takeover import Takeover
from .fits import UNSURE, harsh
from .uia import DIALOG, PRESSABLE, Element, Inspector


class ActionFailed(RuntimeError):
    """The model should look again and try something else."""


class NeedsAdmin(ActionFailed):
    """Only a Flugs that runs as administrator can do this, so trying again is pointless."""


class Interrupted(RuntimeError):
    """The person took over, stopped the task or sent a correction."""


@dataclass
class Observation:
    window: win32.Window
    windows: list[win32.Window]
    elements: list[Element]
    origin: tuple[int, int]
    size: tuple[int, int]
    image: str | None = None
    version: int = 0  # which state of the screen this shows
    since: float = 0.0  # when the action before it finished
    notices: tuple = ()  # notifications that were showing
    small: object = None  # the front window as a tiny grey picture, to tell whether anything has changed
    frozen: bool = False  # the program in front doesn't answer
    worded: bool = False  # whether plain text is in the list, and not only controls
    monitors: tuple = ()  # every connected screen, the main one first
    icons: str | None = None  # the buttons without a name that nobody recognised, enlarged
    grey: object = None  # the whole screen as the watcher keeps it, to notice what changes later
    paper: Element | None = None  # the picture in a paint program, if the program tells where it is
    by_id: dict[int, Element] = field(init=False)

    def __post_init__(self) -> None:
        self.by_id = {e.id: e for e in self.elements}


LOAD_MORE = 12.0  # seconds a page may be followed down while it keeps loading
HINT_WAIT = 1.3  # tooltips come up after half a second to a second
THROUGH = 3.5  # seconds to go down a page while reading it, at most, and somewhat longer at a calmer pace
MOST_LOOKS = 24  # at a table that is taller than the window
HINT_FIRST = 0.8  # the longest an unknown icon is rested on before it is clicked for the first time
HINTS = 24  # icons that are asked for their hints in one go
DIRECT = ("button", "link", "menuitem")  # web pages can tell a press from a real click, so they get the mouse
FIELDS = ("edit", "combobox", "spinner")
SURFACES = ("document", "pane", "window", "image", "other", "custom")  # nothing that Windows knows to be a control
PRESSED = ("button", "menuitem", "link", "splitbutton")  # another one can have the same name, as “Delete” beside each row does
ON_PAGE = (*FIELDS, "button", "splitbutton", "link", "checkbox", "radio")
CHOICES = ("listitem", "menuitem", "option")
AROUND = ("document", "window", "pane", "group", "other")  # what holds other things, and can't be pressed itself

# action -> required fields and their types
REQUIRED: dict[str, dict[str, type | tuple]] = {
    "click": {}, "move": {}, "drag": {},
    "type": {"text": str}, "key": {"keys": str}, "scroll": {}, "capture": {},
    "open": {"target": str}, "switch": {"window": int}, "close": {}, "place": {"where": str}, "find": {"text": str}, "wait": {},
    "look": {}, "watch": {}, "say": {"text": str}, "ask": {"text": str}, "done": {"text": str},
    "note": {"text": str}, "point": {}, "clear": {}, "style": {}, "draw": {"points": list}, "plan": {}, "guide": {"for": str}, "sort": {"as": str}, "zoom": {}, "hints": {}, "called": {"names": dict}, "read": {}, "power": {"what": str},
}
POWER = {"shutdown": "shut down", "poweroff": "shut down", "turnoff": "shut down", "off": "shut down", "restart": "restart", "reboot": "restart", "signout": "sign out",
         "logoff": "sign out", "logout": "sign out", "sleep": "sleep", "suspend": "sleep", "hibernate": "sleep", "lock": "lock"}
OPENERS = {"button", "combobox", "splitbutton", "menuitem"}
POINTED = {"click", "move", "drag", "point", "zoom"}


def colour(value: object) -> str:
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else ""


def _control_at(x: int, y: int, obs) -> Element | None:
    """The button or the like that a place on the picture falls on, so that a circle there fits it and stays with it."""
    under = [e for e in obs.elements if e.kind in (*ON_PAGE, *CHOICES) and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]
             and e.rect[2] - e.rect[0] <= 500 and e.rect[3] - e.rect[1] <= 120]
    return min(under, key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]), default=None)


def _differ(one: Image.Image, two: Image.Image) -> float:
    """How different two pictures of the same size are, from 0 to 255."""
    return float(np.abs(np.asarray(one.convert("L"), np.int16) - np.asarray(two.convert("L"), np.int16)).mean())


def label(action: dict) -> str:
    """What the model calls something it has put on the screen, so that it can change it later."""
    return str(action["name"]).strip()[:40] if isinstance(action.get("name"), (str, int)) else ""


def path(points: object) -> list:
    """The points of a freehand line, checked."""
    good = [p for p in points[:1000] if isinstance(p, list) and len(p) == 2
            and all(type(v) in (int, float) for v in p)] if isinstance(points, list) else []
    if len(good) < 2:
        raise ActionFailed("points needs at least two [x, y] pairs")
    return good


def by_words(action: dict) -> bool:
    """A capture of what some words belong to, which looks for it by itself and scrolls there."""
    return action.get("do") == "capture" and str(action.get("of") or "window").strip().lower() not in ("window", "screen") and action.get("id") is None and action.get("area") is None


def shaped(action: dict) -> None:
    """Whether a step has what its kind can't do without. Checked before anything looks inside it."""
    kind = action.get("do")
    if kind not in REQUIRED:
        raise ActionFailed(f"unknown action {kind!r}")
    for name, types in REQUIRED[kind].items():
        if not isinstance(action.get(name), types) or isinstance(action.get(name), bool):
            raise ActionFailed(f"{kind} needs a valid {name!r}")


def validate(action: dict) -> None:
    shaped(action)
    kind = action["do"]
    if kind == "wait" and type(action.get("seconds")) not in (int, float):
        raise ActionFailed("wait needs seconds, or for with the words to wait for")
    if kind == "scroll" and not any(type(action.get(k)) in (int, float) for k in ("amount", "to")):
        raise ActionFailed("scroll needs an amount, or to with a percentage")
    if kind == "drag" and action.get("button") not in (None, "", "left", "right", "middle"):
        raise ActionFailed('the button for a drag is "left", "right" or "middle"')
    if kind == "drag" and action.get("hold"):
        keys = action["hold"].lower().replace(" ", "").split("+") if isinstance(action["hold"], str) else [""]
        if not set(keys) <= {"ctrl", "shift", "alt"}:
            raise ActionFailed("only ctrl, shift and alt can be held during a drag")
    if kind == "drag" and "points" in action:
        path(action["points"])
        return
    has_id = isinstance(action.get("id"), int)
    has_xy = all(isinstance(action.get(k), (int, float)) for k in ("x", "y"))
    if kind in POINTED and not (has_id or has_xy):
        raise ActionFailed(f"{kind} needs an element id, or x and y" + (", or on with its name" if kind in ("click", "move") else ""))
    if kind == "drag" and type(action.get("to_id")) is not int and not all(
            type(action.get(k)) in (int, float) for k in ("to_x", "to_y")):
        raise ActionFailed("drag needs to_id, or to_x and to_y")


CONTENT = {"document", "edit", "text", "listitem", "treeitem", "cell"}  # scrolling here does what is meant
CURSOR = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "tab", "shift+tab"}  # these only go somewhere, and open or change nothing


def may_open(action: dict, on: Element | None = None) -> bool:
    """A step after which another window or page may come up, a moment later. A click in a text box only puts the cursor there."""
    return action["do"] == "click" and not (on and on.kind == "edit") or action["do"] == "key" and safety.normalise(str(action["keys"])) not in CURSOR


INSIDE_CELL = {"left", "right", "home", "end", "backspace", "delete", "ctrl+a", "shift+home", "shift+end"}


def unsaved(windows: list) -> list[str]:
    """What is open with changes that aren't saved, as far as can be seen: most editors mark their title."""
    marked = (re.match(r"\s*[*●•]\s*(.+)|(.+?)\s*[*●](?=\s*(?:[-–—]|$))", w.title) for w in windows)
    return list(dict.fromkeys((m[1] or m[2]).strip()[:60] for m in marked if m))


def own_words(text: str) -> str:
    """Excel completes an entry from the ones above it: “Taxi” turns into “Taxi fare” on Enter. Delete drops what it has
    added, and does nothing if it added nothing. Only words are completed, never numbers or formulas."""
    return re.sub(r"[^\t\n]+", lambda m: m[0] + "\x7f" * (not m[0].lstrip().startswith("=") and any(c.isalpha() for c in m[0])), text)


def is_name_box(e: Element) -> bool:
    """The box beside a sheet that shows which cell you are in, and takes you to another."""
    return e.kind in ("combobox", "edit") and e.name.strip("\u200e\u200f ").lower() == "name box"


CHECK_ROWS = 10  # how often to look where the cursor is while a long table goes in


def web_cell(e: Element) -> tuple[int, int] | None:
    """Column and row of the cell with the cursor, in a spreadsheet in the browser. Its name ends with “B12”."""
    at = re.search(r"(?:^| )([A-Z]{1,3})([1-9]\d{0,6})$", e.name) if _takes_text(e) and e.kind not in FIELDS else None
    if not at:
        return None
    column = 0
    for letter in at[1]:
        column = column * 26 + ord(letter) - 64
    return column, int(at[2])


def _cut(name: str, most: int = 60) -> str:
    """A name that isn't whole ends in “…”, so that nobody takes the beginning for all of it."""
    return name if len(name) <= most else name[:most - 1].rstrip() + "…"


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def _exactly(text: str) -> str:
    """The text as it is, whatever sign its program uses for the end of a line. A space too many or a lost paragraph counts:
    typing it again may be meant to put just that right."""
    return re.sub(r"\r\n?|[\x0b\u2028\u2029]", "\n", text or "").replace("\xa0", " ").strip()


def _takes_text(e: Element) -> bool:
    """A text box, or the sliver, too thin to see, with which some pages catch the keys themselves, such as Excel on the web."""
    return e.kind in FIELDS or e.state == uia.WRITING or 0 < e.rect[2] - e.rect[0] <= 2 or 0 < e.rect[3] - e.rect[1] <= 2


def _holds(whole: Element, part: Element) -> bool:
    """Is this the field that the box belongs to? A time field is called “Start”, and the boxes in it “Hours Start” and “Minutes Start”."""
    (l, t, r, b), (pl, pt, pr, pb) = whole.rect, part.rect
    return bool(whole.name) and part.name.endswith(" " + whole.name) and l <= pl + 2 and t <= pt + 2 and r >= pr - 2 and b >= pb - 2


def _within(a: tuple, b: tuple) -> bool:
    return b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]


def overlap(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


PAPER_APPS = re.compile(r"(mspaint|paintstudio\.view|paintdotnet|gimp.*|krita|photoshop|illustrator|inkscape|coreldrw|clipstudiopaint|"
                        r"sketchbook.*|mypaint|microsoft\.whiteboard|whiteboard.*)\.exe", re.I)
PAPER_PAGES = re.compile(r"js ?paint|excalidraw|tldraw|photopea|sketchpad|whiteboard|sketch\.io|kleki|autodraw|\bpaint\b", re.I)
SHOWING = re.compile(r"\b(show me (?:how|where|what|which)|point (?:out|to|at)|highlight|teach me)\b", re.I)


def is_paper(win: win32.Window) -> bool:
    """A window made for drawing in."""
    return bool(PAPER_APPS.fullmatch(win.process) or win32.is_browser(win.hwnd) and PAPER_PAGES.search(win.title))


def as_ink(action: dict, win: win32.Window, request: str = "") -> dict | None:
    """Models mix up `draw`, which only sketches on top of the screen, with drawing in a paint program, where the
    mouse has to do it or nothing stays. The stroke that was meant, or None if the sketch is right."""
    if action.get("do") != "draw" or not isinstance(action.get("points"), list) or not is_paper(win) or SHOWING.search(request):
        return None
    points = action["points"]
    if (action.get("closed") is True or action.get("fill")) and len(points) > 2 and points[0] != points[-1]:
        points = [*points, points[0]]
    return {"do": "drag", "points": points}


def share_marked(before, after, spots: list[tuple[int, int]], corner: tuple[int, int]) -> float:
    """How much of a line can be seen now that wasn't there before, from 0 to 1."""
    seen, line = 0, along(spots)
    changed = np.abs(after.astype(np.int16) - before.astype(np.int16)).max(axis=2) > 20
    for x, y in line:
        x, y = x - corner[0], y - corner[1]
        seen += bool(changed[max(0, y - 3):y + 4, max(0, x - 3):x + 4].any())
    return seen / len(line)


MOST_TEXT = 4000  # characters on one card, which scrolls when it is long
CORNER = 0.018  # seconds: a little over one refresh of a 60 Hz screen


def along(spots: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Points on a line that goes through these, close enough together to notice anything lying on it."""
    out = spots[:1]
    for (x, y), (tx, ty) in zip(spots, spots[1:]):
        steps = max(1, max(abs(tx - x), abs(ty - y)) // 20)
        out += [(x + (tx - x) * i // steps, y + (ty - y) * i // steps) for i in range(1, steps + 1)]
    return out


PIECE = 9000  # letters of a long page the model gets at a time


def pieces(text: str) -> list[str]:
    """A long text in parts that end with a line."""
    out = []
    while len(text) > PIECE:
        cut = text.rfind("\n", PIECE // 2, PIECE)
        cut = PIECE if cut < 0 else cut
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return [*out, text]


class Executor:
    pause_more = False  # whether steps that are risky but not final get the pause too
    in_view = False  # whether pages are gone through where the user can watch. Only in the real app
    midway = False  # more of a text whose beginning has just been typed

    def __init__(self, inspector: Inspector, takeover: Takeover, index: apps.AppIndex,
                 approve: Callable[[str], bool], check: Callable[[], None]) -> None:
        self.inspector, self.takeover, self.index = inspector, takeover, index
        self.approve, self.check = approve, check
        self.shift = (0.0, 0.0)  # corrects a model that aims a constant distance off
        self.moving: Callable[[], None] = lambda: None  # told when it takes the mouse
        self.glide = 0.0  # seconds the pointer takes to travel, so a person can follow it
        self.show = files.show
        self.blanks: list[str] = []  # drags that left nothing on a picture, for the copied list
        self.by_eye: tuple[int, int] | None = None  # where the last step went, if that place was picked on the picture
        self._all_picked = False  # everything in the box was selected by the step just before
        self.last_picture: Path | None = None
        self.captures: dict[str, Path] = {}  # by the names they were given
        self._typed: tuple[Element, float] | None = None  # the web field just typed in, until it is seen to hold text
        self._doubted = ("", 0.0)
        self._silent: set[str] = set()  # fields that never say what is in them
        self._mute: set[tuple[str, str]] = set()  # and any boxes that don't
        self.typed_in: Element | None = None  # the box the last text went into
        self._clicked = 0.0
        self._opener = ""  # the button that was clicked last, which may open a list or a calendar
        self._aimed: Element | None = None  # the text box just clicked, where the next text should go
        self._list = 0  # the window in which a drop-down list was clicked last
        self._hover = 0  # how the pointer looked where the last drag began
        self.said_at: Callable[[int, int, Observation], str] = lambda x, y, obs: \
            f"{(x - obs.origin[0]) * 1000 // obs.size[0]},{(y - obs.origin[1]) * 1000 // obs.size[1]}"  # a place the way the model gives them
        self._pulled: tuple[int, int] | None = None  # where the last drag began, in a program that draws everything itself
        self._heading = ""  # the cell just typed into a sheet's name box
        self.ask_first = True  # wait for the person before anything risky
        self.review: Callable[[safety.Ask, tuple | None], bool] | None = None  # otherwise, a few seconds to cancel what is final
        self.vet: Callable[[safety.Ask], str] | None = None  # what doesn't fit the request; raises if it should not be done
        self.spoken: Callable[[], bool] = lambda: False  # whether the newest request was said aloud, so that it may have been misheard
        self.lasted = ""  # the kind of thing just done, if it can't be taken back
        self._line = (0, "")  # the shell window, and the command being typed there
        self._box: tuple[int, Element | None] = 0, None  # the window and the box typed in last, for when Windows doesn't say where the cursor is
        self.replaced = self._mine = ""  # what the box held before it was typed in, and what has been typed there since
        self._entry, self._editing = 0, False  # the Excel window where a cell is being written, and whether an old entry is being changed
        self.direct = False  # press buttons without moving the mouse, where the app allows it
        self.sending: Callable[[int], None] = lambda hwnd: None  # a message is about to go
        self.icon_at: Callable[[int, int], str] = lambda x, y: ""  # what the icon at a spot looks like
        self.picture: Callable[[], tuple] | None = None  # the newest picture of the screen, and where its corner is
        self.hint_sheet: str | None = None  # hints that only the picture shows, for the model to read at the next look
        self._hintless: Counter = Counter()  # icons in a row, by program, that no hint came up on
        self.hinted: Callable[[Element, str], None] = lambda element, hint: None  # a tooltip said what an icon does
        self.known_final: Callable[[win32.Window, str], str] = lambda window, name: ""  # what a button turned out to do before
        self.wonders: Callable[[win32.Window, str], bool] = lambda window, name: False  # it has yet to be seen what a button does
        self.words: set[str] | None = None  # what the window said before a click on such a button
        self.tapped: Callable[[int, int], None] = lambda x, y: None  # where the mouse is about to click
        self.noted: Callable[[str], None] = lambda text: None  # something worth knowing later, for the Activity list
        self.pressed: Callable[[tuple], None] = lambda rect: None  # shows which button was pressed
        self.overlays: list[int] = []  # our own windows, replaced whole by the window thread
        self.opened = Opened()  # which windows are there because of us
        self.may_close = False  # the person asked for something to be closed
        self.old_text: Callable[[], bool] = lambda: False  # whether the request is about what is already written there

    # ------------------------------------------------------------ helpers

    def _point(self, action: dict, obs: Observation, kx="x", ky="y") -> tuple[int, int]:
        if kx == "x":
            self.by_eye = None  # where it went, if that was picked on the picture
        if kx == "x" and isinstance(action.get("id"), int):
            element = obs.by_id.get(action["id"])
            if element is None:
                raise ActionFailed(f"there is no element {action['id']} on the current screen")
            if not element.enabled:
                raise ActionFailed(f"“{element.name}” is greyed out")
            if element.kind == "edit" and (boxes := [e for e in obs.elements if e.kind == "spinner" and _holds(element, e)]):
                return min(boxes, key=lambda e: e.rect[0]).center  # the middle of a date field is its month or year
            return element.center
        x, y = float(action[kx]), float(action[ky])
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ActionFailed("x and y must be places on the picture, in the units explained at the start. That one is outside it")
        x, y = (max(0.0, min(1000.0, v + d)) for v, d in zip((x, y), self.shift))
        (ox, oy), (sw, sh) = obs.origin, obs.size
        spot = ox + min(sw - 1, round(x * sw / 1000)), oy + min(sh - 1, round(y * sh / 1000))
        if kx == "x":
            self.by_eye = spot
        return spot

    @property
    def watched(self) -> float:
        """The same for what is there to be watched, such as a slide being built, or has to load on the way. It never happens in one go."""
        return max(self.glide, 0.15)

    def _travel(self, x: int, y: int, glide: float = 0.0) -> None:
        self.moving()
        if glide := glide or self.glide:
            (sx, sy), start = win32.cursor(), time.monotonic()
            while (t := (time.monotonic() - start) / glide) < 1:
                t = t * t * (3 - 2 * t)
                win32.move(round(sx + (x - sx) * t), round(sy + (y - sy) * t))
                time.sleep(0.008)
                self._hand()
        win32.move(x, y)

    def drawing(self, action: dict, obs: Observation) -> dict:
        """A freehand line, with its points turned into pixels."""
        validate(action)
        return {"draw": [self._point({"x": x, "y": y}, obs) for x, y in path(action["points"])],
                "closed": action.get("closed") is True or bool(colour(action.get("fill"))),
                "color": colour(action.get("color")), "fill": colour(action.get("fill")), "name": label(action)}

    def mark(self, action: dict, obs: Observation) -> dict:
        """What to show on screen for a note, point or ask, with the target's place in pixels."""
        validate(action)
        rect = element = None
        if isinstance(action.get("id"), int) or all(isinstance(action.get(k), (int, float)) for k in ("x", "y")):
            try:
                x, y = self._point(action, obs)
                element = obs.by_id.get(action["id"]) if isinstance(action.get("id"), int) else _control_at(x, y, obs)
                rect = element.rect if element else (x - 22, y - 22, x + 22, y + 22)
            except ActionFailed:
                if action["do"] == "point":
                    raise  # a question or note still makes sense without its place
        options = action.get("options") if isinstance(action.get("options"), list) else []
        text = action.get("text")
        return {"anchor": rect and obs.window and (obs.window.hwnd, element.kind if element else "", element.name if element else "", tuple(rect)),
                "text": text[:MOST_TEXT] if isinstance(text, str) else "", "rect": rect,
                "options": [str(o)[:80] for o in options if isinstance(o, (str, int, float))][:5],
                "size": action.get("size") if action.get("size") in ("large", "huge") else "", "plain": action.get("plain") is True,
                "name": label(action), "moving": action.get("moving") is True,
                "shape": ("arrow" if action.get("shape") == "arrow" else "circle") if action["do"] == "point" else ""}

    _recalled = 0  # the terminal where an arrow key may have brought back an earlier command

    _marked = _doing = ""  # the model's own word that this step is final, and the step in words

    @staticmethod
    def _mark_of(action: dict, obs: Observation) -> tuple[str, str]:
        final = action.get("final")
        if not final or action["do"] not in ("click", "key", "type", "drag"):
            return "", ""
        kind = str(final).strip().lower()
        target = obs.by_id.get(action.get("id")) if isinstance(action.get("id"), int) else None
        name = target.name[:80] if target and target.name else "something"
        what = {"click": f"Click “{name}”", "key": f"Press {action.get('keys')}", "type": "Type and send this", "drag": "Drag this"}[action["do"]]
        return kind if kind in safety.KINDS else "submit", f"{what} in “{obs.window.title}”"

    def _ask(self, ask: safety.Ask | None, rect: tuple | None = None) -> bool:
        """True if the person had a say and it may go on. Raises if they said no."""
        if self._marked and not (ask and ask.kind):  # the rules can't know every button. The model can only add a pause, never take one away
            ask = safety.Ask(ask.reason if ask else self._doing, self._marked)
        if ask is None:
            return False
        if self.pause_more and not ask.kind and ask.also:
            ask = replace(ask, kind=ask.also)
        if ask.kind == "connect":  # nothing is lost by it, but a spoken address may have been misheard
            if not self.spoken():
                return False
            where = next((e.value.strip() for e in self.inspector.elements(win32.foreground(), win32.window_rect(win32.foreground()), False) or []
                          if e.kind in ("combobox", "edit") and "computer" in e.name.lower() and e.value.strip()), "")
            ask = safety.Ask(f"Connect to {where}" if where else ask.reason, "connect")
        if ask.kind:
            if ask.kind == "run" and harsh(ask.whole or ask.reason) == "restart" and not re.search(r"\bssh\b|-computername|\s/m\s", ask.whole or ask.reason, re.I):
                ask = replace(ask, kind="power")
            if ask.kind == "power" and (open_ := unsaved(win32.list_windows())):
                ask = safety.Ask(f"{ask.reason} while changes are not saved in {', '.join(open_[:4])}", "power")
            self.lasted = ask.kind
            if ask.kind == "send":
                self.sending(win32.foreground())
            if self.vet and (warning := self.vet(ask)):
                ask = replace(ask, warning=warning)
        if not (self.ask_first or self.review and ask.kind):
            return False
        if not (self.approve(ask.reason + (f". Careful: {ask.warning}" if ask.warning else "")) if self.ask_first else self.review(ask, rect)):
            raise ActionFailed("the user did not allow this. Do not try it another way; ask them what to do")
        return True

    @staticmethod
    def _reach(hwnd: int) -> None:
        if win32.out_of_reach(hwnd):
            win = win32.describe(hwnd)
            raise NeedsAdmin(f"“{win.title or win.process.rsplit('.', 1)[0] or 'This window'}” runs as administrator, and Windows only lets another "
                             "administrator program click or type there")

    def _front(self, obs: Observation) -> win32.Window:
        """Make sure the window the model was looking at is the one that gets the input."""
        hwnd = win32.foreground()
        if hwnd != obs.window.hwnd and (win32.is_own(hwnd) or not hwnd):
            win32.activate(obs.window.hwnd)
            hwnd = win32.foreground()
        if hwnd != obs.window.hwnd:
            raise ActionFailed(f"the front window changed to “{win32.describe(hwnd).title}”")
        self._reach(hwnd)
        return win32.describe(hwnd)

    def _make_way(self, spots: list[tuple[int, int]], obs: Observation, target: Element | None = None, drawn: bool = False) -> None:
        """Move a notification aside if it lies over what is needed. Windows keeps it in its notification centre.

        One that the action is meant for stays, and so do calls and alarms, which have no button for it."""
        def over() -> int:
            up = win32.notifications()
            with win32.click_through(self.overlays if up else ()):
                return next((h for x, y in spots if up and (h := win32.window_at(x, y)) in up), 0)

        for turn in range(5):
            hwnd, until = over(), time.monotonic() + 0.5
            while turn and not hwnd and time.monotonic() < until:  # the next in the queue slides in a moment later
                self.check()
                time.sleep(0.03)
                hwnd = over()
            if not hwnd or not turn and not target and not drawn and hwnd in obs.notices:
                return
            moved, until = False, time.monotonic() + 1.2
            while not moved and time.monotonic() < until:  # while it slides in, its button isn't where it says it is
                self.check()
                shown = self.inspector.inside(hwnd) or []
                if target and any((e.kind, e.name) == (target.kind, target.name) and overlap(e.rect, target.rect) for e in shown):
                    return
                if aside := next((e for e in shown if e.name.startswith("Move this notification")), None):
                    with win32.click_through(self.overlays):
                        moved = self.inspector.press(*aside.center, aside)
                if not moved:
                    time.sleep(0.05)
            end = time.monotonic() + 1.2
            while moved and time.monotonic() < end and over() == hwnd:
                self.check()
                time.sleep(0.02)
            if not moved or turn == 4:
                raise ActionFailed("a notification covers that spot and could not be moved aside. Answer or close it first")
            self._cleared = True

    # ------------------------------------------------------------ actions

    def run(self, action: dict, obs: Observation) -> str:
        self.check()
        validate(action)
        try:
            if action["do"] != "type":
                self._all_picked = action["do"] == "key" and safety.normalise(str(action["keys"])) == "ctrl+a"
            if action["do"] not in ("type", "wait"):
                self._arrived()
                self._entry = 0
                self.replaced = self._mine = ""
                # after f2 or a double click the cursor is inside what a cell already holds
                self._editing = action["do"] == "key" and safety.normalise(str(action["keys"])) == "f2" or action["do"] == "click" \
                    and action.get("count", 1) == 2 or self._editing and action["do"] == "key" and str(action["keys"]).lower() in INSIDE_CELL
            self._cleared, self.lasted, self.words = False, "", None
            self._marked, self._doing = self._mark_of(action, obs)
            if action["do"] in ("click", "type", "key", "drag", "scroll"):
                self._keys_free()
            result = getattr(self, "_do_" + action["do"])(action, obs)
            return result + (" (after moving a notification to the notification centre)" if self._cleared else "")
        except safety.Refused as exc:
            raise ActionFailed(str(exc)) from exc
        except (win32.InputBlocked, ValueError, OSError) as exc:
            raise ActionFailed(str(exc)) from exc
        except (TypeError, KeyError, AttributeError) as exc:  # a value of the wrong kind in the step. The job goes on
            raise ActionFailed(f"{action['do']} couldn't be carried out the way it was written ({type(exc).__name__}: {str(exc)[:120]})") from exc

    def _keys_free(self) -> None:
        """Wait while the person holds Ctrl, Alt or the Windows key, which would change what a click or letter does."""
        end = time.monotonic() + 4
        while held := win32.held_keys():
            self.check()
            if time.monotonic() > end:
                raise ActionFailed(f"the {held[0]} key is held down on the keyboard")
            time.sleep(0.02)

    def _ours_at(self, x: int, y: int) -> list[int]:
        """Our own windows over this spot, which the click has to pass through. Usually none."""
        return [h for h in self.overlays if win32.covers(h, x, y)]

    def _guard_point(self, x: int, y: int) -> tuple[win32.Window, list[Element] | None]:
        hwnd = win32.window_at(x, y)
        if win32.is_own(hwnd):
            raise ActionFailed("that spot is covered by the Flugs window")
        self._reach(hwnd)
        return win32.describe(hwnd), self.inspector.at(x, y)

    @staticmethod
    def _nobody_new(win: win32.Window, obs: Observation) -> None:
        """A place on the screen says nothing about what is meant. Another program's window that has come up over it since the
        model looked, such as a reminder, must not get the click."""
        if obs.windows and win.pid not in {w.pid for w in (*obs.windows, obs.window)} and win.hwnd in {w.hwnd for w in win32.list_windows()}:
            raise ActionFailed(f"“{win.title[:80]}” has come up over that place since you looked, so nothing was clicked. Look at the screen again")

    def _uncover(self, x: int, y: int, obs: Observation, expected: Element | None, plain: bool = False) -> bool:
        """Close a browser's own pop-up, such as saved addresses, if it hangs over the control that is meant.

        It is a small window of its own on top of the page. Escape closes it and leaves the page alone, just as
        clicking elsewhere would. If the control that is meant is in the pop-up itself, it stays.
        A text box can get the cursor without a click, which is quicker. True if that was done."""
        for _ in range(2):
            over = win32.window_at(x, y)
            if not expected or not over or over == obs.window.hwnd or not win32.is_browser(over) \
                    or win32.pid_of(over) != win32.pid_of(obs.window.hwnd) or win32.foreground() != obs.window.hwnd:
                return False
            (l, t, r, b), (ml, mt, mr, mb) = win32.window_rect(over), win32.window_rect(obs.window.hwnd)
            if win32.describe(over).title or (r - l) * (b - t) > (mr - ml) * (mb - mt) / 2:
                return False
            if expected.kind not in ON_PAGE:
                return False  # the choices of a drop-down list are in such a window themselves
            if any(e.name == expected.name and e.kind == expected.kind
                   for e in [*(self.inspector.at(x, y) or []), *(self.inspector.inside(over) or [])]):
                return False
            if plain and expected.kind == "edit" and expected.name and self.inspector.focus(obs.window.hwnd, expected):
                end = time.monotonic() + 0.3
                while time.monotonic() < end:
                    now = self.inspector.focused()
                    if now and now[0].kind in FIELDS and overlap(now[0].rect, expected.rect):
                        return True
                    time.sleep(0.01)
            with self.takeover.injecting():
                win32.press("esc")
            end = time.monotonic() + 0.5
            while time.monotonic() < end and win32.window_at(x, y) == over:
                self.check()
                time.sleep(0.01)
        return False

    def _starts(self, win: win32.Window, chain: list[Element] | None) -> safety.Ask | None:
        """A program started from File Explorer or the desktop is started all the same."""
        if win.process.lower() != "explorer.exe" or not (item := next((e for e in (chain or [])[:4] if e.kind in ("listitem", "dataitem", "row") and e.name), None)):
            return None
        if (files := explorer.files(win.hwnd, item.name)) is None:
            ending = Path(item.name).suffix
            plainly = re.fullmatch(r"\.\w{2,5}", ending) and re.search("[a-z]", ending, re.I) and not safety.can_run(ending) and explorer.shows_endings()
            return safety.Ask(f"Open “{item.name}” in “{win.title}”, {UNSURE}", "" if plainly else "run", also="run")
        return next((ask for f in files if (ask := safety.check_file(f))), None)

    def _by_context(self, button: Element, obs: Observation, win: win32.Window, ask: safety.Ask | None) -> safety.Ask | None:
        """What a button does, if its own name doesn't tell: by what it did before and what is around it. However it is pressed."""
        if ask and ask.kind:
            return ask
        if kind := self.known_final(win, button.name):
            return safety.Ask(f"Click “{button.name}” in “{win.title}”", kind)
        around = [*obs.elements, *(self.inspector.inside(win.hwnd) or [])] if safety.vague(button.name) else obs.elements  # with the plain text
        ask = safety.check_around(button, around, win) or ask
        if not (ask and ask.kind) and button.kind in ("button", "splitbutton") and self.inspector.cheap(win.hwnd) and self.wonders(win, button.name):
            there = self.inspector.inside(win.hwnd)
            self.words = None if there is None else {e.name for e in there if e.name}
        return ask

    def _untold(self, expected: Element | None, obs: Observation, chain: list[Element] | None, x: int, y: int) -> bool:
        """Whether Windows names only the page at that spot because it never names more in this window. A browser can list
        every button and still not say which one is at a point. Then its silence doesn't mean that something is in the way."""
        if not expected or not expected.name or expected.made or not chain or not all(e.kind in AROUND for e in chain) \
                or any(e.name == expected.name for e in chain) or not _within(expected.rect, chain[0].rect):
            return False
        hwnd = win32.window_at(x, y)
        others = [e for e in obs.elements if e.name and e.kind in ON_PAGE and not e.made and not overlap(e.rect, expected.rect)
                  and _within(e.rect, chain[0].rect) and win32.window_at(*e.center) == hwnd]
        for e in others[:3]:
            found = self.inspector.at(*e.center)
            if found is None or any(f.name == e.name or f.kind not in AROUND for f in found):
                return False
        return self._still_listed(expected, obs, x, y)

    def _still_listed(self, expected: Element, obs: Observation, x: int, y: int) -> bool:
        """Whether the window still has the control at that spot, although a click there would reach something else."""
        try:
            now = self.inspector.elements(obs.window.hwnd, win32.window_rect(obs.window.hwnd), False) or []
        except Exception:
            return False  # only the wording depends on it
        return any(e.name == expected.name and e.kind == expected.kind and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3] for e in now)

    def _moved(self, expected: Element | None, obs: Observation, chain: list[Element] | None, x: int, y: int) -> Element | None:
        """Where the control is now, if something else has taken its place. None if it is still there or that can't be told."""
        if not expected or not expected.name or expected.made or not chain or expected.name in [e.name for e in chain]:
            return None
        same = lambda e: (e.kind, e.name) == (expected.kind, expected.name)
        if sum(map(same, obs.elements)) != 1:
            return None
        try:
            now = [e for e in self.inspector.elements(obs.window.hwnd, win32.window_rect(obs.window.hwnd), False) or [] if same(e)]
        except Exception:
            return None
        l, t, r, b = now[0].rect if len(now) == 1 else (x, y, x + 1, y + 1)
        return None if l <= x < r and t <= y < b else now[0]

    def _do_click(self, a: dict, obs: Observation, followed: bool = False) -> str:
        x, y = self._point(a, obs)
        which = a.get("button", "left")
        count = a.get("count", 1)
        if which not in win32.BUTTONS or count not in (1, 2, 3):
            raise ActionFailed("button must be left, right or middle, and count 1 to 3")
        expected = obs.by_id.get(a.get("id")) if isinstance(a.get("id"), int) else None
        self._make_way([(x, y)], obs, expected)
        if self._uncover(x, y, obs, expected, (which, count) == ("left", 1) and not a.get("hold")):
            self._clicked, self._aimed, self._list = time.monotonic(), expected, 0
            return f"clicked “{_cut(expected.name)}”"
        ours = self._ours_at(x, y)
        with win32.click_through(ours):
            win, chain = self._guard_point(x, y)
        if not isinstance(a.get("id"), int):
            self._nobody_new(win, obs)
        if expected and expected.kind not in PRESSED and (there := self._moved(expected, obs, chain, x, y)):
            return self._follow(a, obs, there, followed)
        if self._untold(expected, obs, chain, x, y):
            chain = [expected, *chain]
        gone = lambda: expected and expected.name and chain and expected.name not in [e.name for e in chain] \
            and not (expected.made and any(e.rect == expected.rect or e.kind == "text" and e.name and " ".join(e.name.split()) in expected.name for e in chain)) \
            and expected.kind in PRESSED
        end = time.monotonic() + 0.5
        while gone() and time.monotonic() < end:  # a list that is just closing, or a page still finding its place
            self.check()
            time.sleep(0.05)
            with win32.click_through(ours):
                win, chain = self._guard_point(x, y)
        if gone():
            if self._still_listed(expected, obs, x, y):
                raise ActionFailed(f"“{expected.name}” is still there, but something on the page now covers it, such as a banner or a box. "
                                   "Deal with that first: look for Close, Not now or a cross. If there is none, scroll")
            raise ActionFailed(f"“{expected.name}” is no longer there; “{chain[0].name}” is in its place")
        if expected and expected.kind in CHOICES and chain and chain[0].kind in ON_PAGE \
                and not any(e.kind in CHOICES or (e.name and e.name == expected.name) for e in chain):
            raise ActionFailed(f"“{expected.name}” is no longer there; the list has closed. Open it again")
        if expected and expected.kind in FIELDS and chain and win32.is_browser_at(x, y) \
                and not any(e.kind in FIELDS or (e.name and e.name == expected.name) or _holds(e, expected) for e in chain) and self._doubt(expected.name):
            what = next((f"“{e.name[:60]}” ({e.kind})" for e in chain if e.name), "something")
            raise ActionFailed(f"{what} now covers “{expected.name}”, so the click would miss it. Look at the screen again")
        bare = self._bare(expected, obs, x, y, chain)
        if bare and not bare.guess and (which, count) == ("left", 1) and expected and self._hintless[win.process.lower()] < 3 and self.picture:
            # Nobody knows what it does, so its hint is worth a moment, the first time.
            hint, cut = self._hint(bare, HINT_FIRST)
            self._hintless[win.process.lower()] = 0 if hint or cut else self._hintless[win.process.lower()] + 1
            if hint:
                self.hinted(bare, hint)
                bare = replace(bare, guess=hint)
            with win32.click_through(ours):
                win, chain = self._guard_point(x, y)
        named = win if win.title else replace(win, title=win32.describe(win32.foreground()).title or obs.window.title)  # a pop-up without a name of its own
        known = chain
        if chain is None or all(e.kind in AROUND for e in chain):  # Windows took too long, or names only the page. The list the model chose from says more
            listed = expected or min((e for e in obs.elements if e.kind in PRESSABLE and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]),
                                     key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]), default=None)
            known = [listed, *(chain or [])] if listed else chain
        ask = safety.check_download(known, named, expected.near if expected else "") or (self._starts(win, known) if count == 2 and which == "left" else None) \
            or safety.check_click(known, named, expected.near if expected else "") or safety.check_bare(bare, obs.elements, named) \
            or (safety.check_click(None, named) if chain is None else None)
        # Windows sometimes reports the word on a button instead of the button, so look a little further up too.
        yes = next((e.name for e in [*(chain or [])[:3], expected] if e and e.kind in PRESSABLE and safety.agreeing(e.name)), "")
        if not ask and yes:
            ask = safety.check_agree(yes, self.inspector.question(win.hwnd, (x, y)), win)
        button = expected if expected and expected.name else next((e for e in (known or [])[:3] if e.name and e.kind in PRESSABLE), None)
        if button:
            safety.leave_to_them(button.name, obs.elements)
        if button and which == "left":
            ask = self._by_context(button, obs, named, ask)
        if ask and ask.kind == "allow" and chain:
            shown = self.inspector.elements(win.hwnd, win32.window_rect(win.hwnd), True) or obs.elements
            if gives := safety.permission(expected or chain[0], shown):
                ask = safety.Ask(f"{ask.reason}: {gives}", ask.kind)
        if self._ask(ask, expected.rect if expected else chain[0].rect if chain else None):
            end = time.monotonic() + 0.5
            while True:
                with win32.click_through(self.overlays):
                    win2, chain2 = self._guard_point(x, y)
                if win2.hwnd == win.hwnd and [e.name for e in chain2 or []] == [e.name for e in chain or [] if e is not expected]:
                    break
                if time.monotonic() > end:
                    raise ActionFailed("the screen changed while waiting for approval")
                self.check()
                time.sleep(0.05)
        self.check()
        if self.direct and expected and expected.kind in DIRECT and (which, count) == ("left", 1) and not a.get("hold") \
                and not win32.is_browser_at(x, y) \
                and any((e.kind, e.name) == (expected.kind, expected.name) for e in chain or []):
            with win32.click_through(self._ours_at(x, y)):
                done = self.inspector.press(x, y, expected)
            if done:
                self.pressed(expected.rect)
                return f"pressed “{_cut(expected.name)}”"
        mods = win32.parse_combo(a["hold"]) if isinstance(a.get("hold"), str) and a["hold"] else []
        ours = self._ours_at(x, y)  # again, because waiting for approval takes time
        with self.takeover.injecting(), win32.click_through(ours):
            self._travel(x, y)
            time.sleep(0.015)
            # A page can shift at the last moment.
            there = self._moved(expected, obs, self.inspector.at(x, y), x, y) if expected and expected.name in [e.name for e in chain or []] else None
            if not there:
                self._press_there(x, y, which, count, mods, win, expected, bool(ours))
        if there:  # after the mouse has been handed back, because it can come to a pause for the person
            return self._follow(a, obs, there, followed)
        names = [e.name for e in chain or [] if e.name and e.kind not in ("document", "window")]  # the name of the whole page says nothing about the place
        name = expected.name if expected and (expected.made or expected.name in names) else next(iter(names), "")
        if bare and not (expected and expected.name):
            return f"clicked the button without a name{f', {bare.near}' if bare.near else ''}{f' (it looks like “{bare.guess}”)' if bare.guess else ''}"
        return f"clicked “{_cut(name)}”" if name else "clicked a place without a name" if chain else "clicked"

    def _press_there(self, x: int, y: int, which: str, count: int, mods: list, win: win32.Window, expected: Element | None, covered: bool) -> None:
        if mods:
            win32._send([win32._key(m) for m in mods])
        try:
            self._clicked = time.monotonic()
            self._list = win.hwnd if expected and expected.kind == "combobox" and (which, count) == ("left", 1) else 0
            self._opener = expected.name if expected and expected.kind in OPENERS else ""
            self._aimed = expected if expected and expected.kind in FIELDS and (which, count) == ("left", 1) else None
            self.tapped(x, y)
            for _ in range(count):
                win32.button(which, at=(x, y))
                win32.button(which, up=True, at=(x, y))
            time.sleep(0.03 if covered else 0.004)  # let it land before our window catches the mouse again
        finally:
            if mods:
                win32._send([win32._key(m, up=True) for m in mods])

    def _follow(self, a: dict, obs: Observation, there: Element, followed: bool) -> str:
        """Click the row, tab or box where it is now. Once: what goes on moving is left for the model to look at."""
        if followed or there.kind in PRESSED:
            raise ActionFailed(f"“{there.name}” has just moved, so nothing was clicked. Look where it is now")
        return self._do_click(a, replace(obs, elements=[replace(there, id=e.id) if e.id == a["id"] else e for e in obs.elements]), True)

    def _bare(self, expected: Element | None, obs: Observation, x: int, y: int, chain: list[Element] | None) -> Element | None:
        """The icon button that is about to be clicked, if it has no name. Some programs don't tell Windows about
        their buttons at all; then the picture around the spot is all there is to go by."""
        if expected:
            return expected if expected.kind in uia.BARE and not expected.name else None
        found = next((e for e in obs.elements if e.kind in uia.BARE and not e.name and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]), None)
        if found or any(e.name and e.kind in PRESSABLE for e in (chain or [])[:3]) or (chain and chain[0].kind in FIELDS):
            return found
        guess = self.icon_at(x, y)
        return Element(0, "button", "", (x - 14, y - 14, x + 14, y + 14), guess=guess) if guess else None

    def _do_move(self, a, obs) -> str:
        x, y = self._point(a, obs)
        target = obs.by_id.get(a.get("id")) if isinstance(a.get("id"), int) else None
        if target is None or target.name or target.kind not in uia.BARE:
            with self.takeover.injecting():
                self._travel(x, y)
            return "moved the pointer"
        hint, picture = self._hint(target, HINT_WAIT)
        if hint:
            self.hinted(target, hint)
            return f"moved the pointer there, and its hint says “{hint[:60]}”"
        return "moved the pointer there, and a hint came up. Read it in the picture" if picture else "moved the pointer there, and no hint came up"

    def _hint(self, target: Element, limit: float, rest: tuple | None = None, last: tuple = ("", None)) -> tuple[str, Image.Image | None]:
        """Rest the pointer on an icon until its hint comes up: in words, or as a cut-out if the program draws its hints itself.
        `rest` is the picture without any hint, and `last` the one of the icon before, which may take a moment to go."""
        x, y = target.center
        rest = rest or (self.picture() if self.picture else None)
        before = self.inspector.hints(x, y) - {last[0]}
        title = win32.describe(win32.foreground()).title  # a hint drawn by the program itself often bears its name
        with self.takeover.injecting():
            self._travel(x, y)
        begun = asked = time.monotonic()
        spot = seen = None
        while (now := time.monotonic()) < begun + limit:
            self.check()
            time.sleep(0.05)
            if rest:
                frame, origin = self.picture()
                if frame.size != rest[0].size or origin != rest[1]:
                    return "", None  # another screen, or its size has changed
                l, t, r, b = target.rect
                spot = toolbars.hint_in(rest[0], frame, (l - origin[0], t - origin[1], r - origin[0], b - origin[1]))
                if not spot:
                    seen = None
                    if now < asked + 0.4:
                        continue
            elif now < asked + 0.1:
                continue
            asked = now
            new = [h for h in self.inspector.hints(x, y) if h not in before and h != title]
            if (words := next((h for h in new if h != last[0]), "")) or new and now > begun + 0.5:
                return words or new[0], None
            if spot:
                cut = frame.crop(spot)
                still = seen is not None and seen.size == cut.size and _differ(seen, cut) < 2  # it has finished fading in
                if still and (last[1] is None or last[1].size != cut.size or _differ(last[1], cut) > 2 or now > begun + 0.8):
                    said = self.inspector.words_at((spot[0] + origin[0], spot[1] + origin[1], spot[2] + origin[0], spot[3] + origin[1]))
                    return "" if said == title else said, cut
                seen = cut
        return "", None

    def _do_hints(self, a, obs) -> str:
        """Pass over the icons that nobody knows yet and read what each is called, as a person does in a new program."""
        ids = a.get("ids") if isinstance(a.get("ids"), list) else None
        these = [e for e in obs.elements if e.kind in uia.BARE and not e.name and uia.is_icon(e.rect) and (e.id in ids if ids else not e.guess)]
        if not these:
            raise ActionFailed("every button here has a name already, or looks like something known")
        self._front(obs)
        where, start = obs.window.process.lower(), win32.cursor()
        rest = self.picture() if self.picture else None
        read, pictures, none, last = [], [], [], ("", None)
        for e in these[:HINTS]:
            self.check()
            hint, cut = self._hint(e, HINT_WAIT if not read and not pictures else 0.9, rest, last)
            if hint:
                self.hinted(e, hint)
                read.append(f"{e.id} “{hint[:60]}”")
            elif cut:
                (ox, oy), (l, t, r, b) = rest[1], e.rect
                pictures.append((e.id, rest[0].crop((l - ox - 3, t - oy - 3, r - ox + 3, b - oy + 3)), cut))
            else:
                none.append(str(e.id))
                if len(none) >= 3 and not read and not pictures:
                    break  # this program has no hints
            if hint or cut:
                last = hint, cut
        with self.takeover.injecting():
            self._travel(*start)  # so that the last hint goes away
        if not read and not pictures:
            self._hintless[where] = 3
            return "no hints come up in this program. Judge its icons by their pictures, click the likeliest and look at what changes"
        self._hintless[where] = 0
        out = [f"read what the icons are called: {', '.join(read)}" if read else "found their hints"]
        if pictures:
            self.hint_sheet = toolbars.sheet(pictures)
            out.append('read the others in the picture of hints, each beside its icon and number, and pass them on as {"do":"called","names":{"12":"Brush (B)"}} '
                       "in the same reply as your next step, so that they are known from now on")
        if none:
            out.append(f"no hint came up on {', '.join(none)}")
        return ". ".join(out)

    def has_hints(self, window: win32.Window) -> bool:
        return self._hintless[window.process.lower()] < 3

    def _do_called(self, a, obs) -> str:
        known = 0
        for number, name in list(a["names"].items())[:HINTS]:
            e = obs.by_id.get(int(number)) if str(number).isdigit() else None
            if e is not None and not e.name and e.kind in uia.BARE and isinstance(name, str) and 1 < len(name.strip()) <= 40:
                self.hinted(e, name)
                known += 1
        if not known:
            raise ActionFailed("called needs the numbers of icons without a name, each with what its hint said")
        return f"noted what {known} icons are called"

    def _stroke(self, a, obs) -> str:
        """Hold the button and follow a line, to draw or sign with the mouse."""
        spots = [self._point({"x": x, "y": y}, obs) for x, y in path(a["points"])]
        self._make_way(along(spots), obs, drawn=True)
        with win32.click_through(self.overlays):
            win, _ = self._guard_point(*spots[0])
            if win.hwnd != obs.window.hwnd:
                raise ActionFailed(f"“{win.title or win.cls}” is in front there")
            # Web pages look at the pointer once per screen refresh, so without a rest at each point they cut the corners
            rest = CORNER if win32.is_browser_at(*spots[0]) else 0
            for x, y in spots:
                if (over := win32.window_at(x, y)) != win.hwnd:
                    other = win32.describe(over)
                    raise ActionFailed(
                        f"“{other.title or other.process}” covers the line at {round((x - obs.origin[0]) * 1000 / obs.size[0])},"
                        f"{round((y - obs.origin[1]) * 1000 / obs.size[1])}. Close it first, or keep the line clear of it")
        self.check()
        area = self._around(spots, obs)
        before = capture.pixels(area)
        paper, line = is_paper(win), [(x - area[0], y - area[1]) for x, y in along(spots)]
        if paper and obs.paper and not self._on(obs.paper.rect, spots[0], 12) and any(self._on(obs.paper.rect, p) for p in spots):  # 12: its handles are just outside
            l, t, r, b = obs.paper.rect
            raise ActionFailed(f"the line begins beside the picture, which goes from {self.said_at(l, t, obs)} to {self.said_at(r, b, obs)}, so nothing was drawn. Begin on the picture")
        for slowly in (False, True):  # a busy PC can miss a quick stroke altogether
            self._ink(spots, max(rest, 0.03) if slowly else rest, slowly, a)
            until = time.monotonic() + (0.8 if slowly else 0.4)
            while (seen := share_marked(before, now := capture.pixels(area), spots, area[:2])) < 0.2 and time.monotonic() < until:
                time.sleep(0.03)
            new = ink.changed(before, now)
            if seen >= 0.05 or not paper or new.sum() > 40:
                break
        if paper and seen < 0.3 and ink.astray(new, line) > 0.5 and ink.solid(new, (*line[0], *line[-1])):
            raise ActionFailed("something was drawn there, but it doesn't follow your line, so the chosen tool draws shapes from corner to corner"
                               f"{self._chosen(obs)}. Undo it with ctrl+z once, then click a pencil or brush for lines, or drag with x, y, to_x and to_y for a shape")
        if seen >= 0.05:
            until = time.monotonic() + 0.6
            while seen < 0.9 and time.monotonic() < until:  # the rest of it may still be on its way
                time.sleep(0.03)
                seen = share_marked(before, now := capture.pixels(area), spots, area[:2])
            tone = ink.tone(before, now, line)
            return f"drew a line in {tone}" if seen >= 0.9 else (
                f"drew a line in {tone}, but only about {seen * 100:.0f}% of its way looks different now. Unless the rest had that colour before, it broke off or missed the picture")
        if paper and ink.is_closed(spots) and (shape := self._as_shape(a, spots, area, before, obs, win)):
            return shape
        if paper and self._doubt("ink"):
            raise ActionFailed(f"that line left no mark on the picture. {self._blank(spots[0], obs, win)} A pencil or brush draws along points; with a "
                               "shape tool, drag from one corner to the opposite one with x, y, to_x and to_y instead of points")
        return "moved along the line with the button held, but nothing on the screen changed there"

    @staticmethod
    def _on(rect: tuple, spot: tuple[int, int], near: int = 0) -> bool:
        return rect[0] - near <= spot[0] < rect[2] + near and rect[1] - near <= spot[1] < rect[3] + near

    # -- shapes and what stands in the way of them

    def _as_shape(self, a, spots, area, before, obs, win) -> str:
        """A closed line leaves nothing with a shape tool, which only looks at where it began and ended. If the shape that the
        tool draws between the corners is the line that was meant, that is it. Empty if it isn't, and then nothing stays."""
        xs, ys = [x for x, _ in spots], [y for _, y in spots]
        start, end = (min(xs), min(ys)), (max(xs), max(ys))
        self._pull(a, start, end, 0.05, 0.05, slowly=True)
        if (now := self._came(area, before, 0.8)) is None:
            return ""
        if share_marked(before, now, spots, area[:2]) >= 0.6:
            self._stand(start, end, area, before, obs, win)
            return "the chosen tool draws shapes, not lines, so drew it from corner to corner"
        with self.takeover.injecting():
            win32.press("ctrl+z")
        until = time.monotonic() + 0.6
        while ink.changed(before, capture.pixels(area)).sum() > 40 and time.monotonic() < until:
            time.sleep(0.03)
        return ""

    def _field(self, spots, obs) -> tuple[tuple, tuple]:
        """The whole picture, because a drag inside something selected moves that, and then the change is elsewhere. If the program
        doesn't say where its picture is, its window without the edges, where tools and figures change by themselves. Then where the
        picture itself is in there: around it, a paint program shows and hides handles of its own."""
        (ox, oy), (w, h) = obs.origin, obs.size
        l, t, r, b = self._around(spots, obs)
        if paper := self.paper_at(spots[0]):
            pl, pt, pr, pb = paper.rect
        else:
            pl, pt, pr, pb = win32.window_rect(obs.window.hwnd) or (l, t, r, b)
            pt, pb = pt + 150, pb - 60
        area = max(ox, min(l, pl)), max(oy, min(t, pt)), min(ox + w, max(r, pr)), min(oy + h, max(b, pb))
        return area, (pl + 3 - area[0], pt + 3 - area[1], pr - 3 - area[0], pb - 3 - area[1])

    def _came(self, area, before, wait: float, boxes: tuple = ()):
        """The picture once something new shows in it, or in one of these parts of it, or None."""
        until, boxes = time.monotonic() + wait, boxes or ((0, 0, 9999, 9999),)
        while not (lambda new: any(ink.within(new, box) for box in boxes))(ink.changed(before, capture.pixels(area))):
            if time.monotonic() > until:
                return None
            time.sleep(0.03)
        time.sleep(0.03)  # the rest of it
        return capture.pixels(area)

    def _hand(self) -> None:
        """Their hand wins, also halfway through a line."""
        if self.takeover.pulled_away():
            self.check()

    def _pull(self, a, start, end, pause: float, press: float, slowly: bool = False, above=(), watched: bool = True) -> None:
        """Press at the first place, go to the second and let go."""
        (x, y), (tx, ty), steps = start, end, 24 if slowly else 12
        # Clicks pass through our windows, but Windows would still give them whatever is dropped there
        with self.takeover.injecting(), win32.click_through(self.overlays), win32.out_of_the_way(above):
            self._travel(x, y)
            time.sleep(0.12 if slowly else 0.03)
            self._hover = win32.pointer()
            with self._grip(a, press, start, end if watched else None):  # a program that moves the pointer itself decides where it ends
                for i in range(1, steps + 1):
                    win32.move(x + (tx - x) * i // steps, y + (ty - y) * i // steps)
                    time.sleep(0.015 if slowly else 0.01)
                    if watched:  # elsewhere a program may move the pointer itself, as 3D programs do
                        self._hand()
                for nudge in (1, 0):  # the target has to notice something is over it before it can take it
                    time.sleep(pause)
                    win32.move(tx + nudge, ty)
                time.sleep(pause)

    def _stand(self, start, end, area, before, obs, win) -> None:
        """A shape stays selected after it is drawn: the next one begun inside it would only move it, and the next colour would
        change it. The pointer shows that, by looking different over it than when it was drawn. So click beside it, as a person does.
        Something that was only marked with a selecting tool stays selected."""
        until = time.monotonic() + 0.25
        while (look := win32.pointer()) in (0, self._hover):
            if time.monotonic() > until:
                return
            time.sleep(0.02)
        l, r, t, b = min(start[0], end[0]), max(start[0], end[0]), min(start[1], end[1]), max(start[1], end[1])
        if not self._hover or not ink.solid(ink.changed(before, capture.pixels(area)), (l - area[0], t - area[1], r - area[0], b - area[1])):
            return
        if spot := self._beside((l, t, r, b), obs, win):
            with self.takeover.injecting(), win32.click_through(self.overlays):
                win32.move(*spot)
                time.sleep(0.03)
                win32.button("left", at=spot)
                time.sleep(0.02)
                win32.button("left", up=True, at=spot)
            time.sleep(0.08)

    def _beside(self, box, obs, win) -> tuple[int, int] | None:
        """A place where a click changes nothing: just outside the picture, or else on it, well away from the shape."""
        (ox, oy), (w, h), (l, t, r, b) = obs.origin, obs.size, box
        out = []
        if paper := self.paper_at(((l + r) // 2, (t + b) // 2)):
            pl, pt, pr, pb = paper.rect
            out = [(pl + (pr - pl) // 3, pb + 22), (pr + 22, pt + (pb - pt) // 3), (pl - 22, pt + (pb - pt) // 3)]
            ox, oy, w, h = pl, pt, pr - pl, pb - pt
        inner = [(x, y) for x, y in ((l - 40, (t + b) // 2), (r + 40, (t + b) // 2), ((l + r) // 2 + 30, b + 40), ((l + r) // 2 + 30, t - 60))
                 if ox + 12 < x < ox + w - 12 and oy + 12 < y < oy + h - 12]
        for n, (x, y) in enumerate(out + inner):
            with win32.click_through(self.overlays):
                if win32.window_at(x, y) != win.hwnd:
                    continue
            under = self.inspector.at(x, y) or []
            if under and under[0].kind in SURFACES and (n < len(out)) != under[0].name.lower().endswith("canvas"):
                return x, y
            if not under and n >= len(out):
                return x, y
        return None

    def paper_at(self, spot: tuple[int, int]) -> Element | None:
        """The picture in a paint program, if the program tells Windows where it is. Its name often says which tool is chosen."""
        return next((e for e in (self.inspector.at(*spot) or [])[:2] if e.kind in SURFACES and e.name.lower().endswith("canvas")), None)

    def paper_in(self, win: win32.Window) -> Element | None:
        """The same, for a paint program that has only been looked at."""
        if not PAPER_APPS.fullmatch(win.process) or not (rect := win32.window_rect(win.hwnd)):
            return None
        l, t, r, b = rect
        return next((e for x, y in ((50, 55), (25, 40), (8, 30)) if (e := self.paper_at((l + (r - l) * x // 100, t + (b - t) * y // 100)))), None)

    def _chosen(self, obs) -> str:
        """The buttons that are on in the window now, such as the tool and the colour."""
        try:
            now = self.inspector.elements(obs.window.hwnd, win32.window_rect(obs.window.hwnd), False) or []
        except Exception:
            return ""
        on = [e.name[:30] for e in now if e.name and e.state.split(" ")[0] in ("on", "selected", "checked")][:4]
        return f" (chosen now: {', '.join(on)})" if on else ""

    def _blank(self, spot, obs, win, end=None) -> str:
        """What there is to see where a drag left nothing."""
        out, (x, y) = [], spot
        if end and min(abs(end[0] - x), abs(end[1] - y)) < 4:
            out.append("The drag went straight across or straight down, and a shape needs both a width and a height: go to the opposite corner")
        self.blanks = [*self.blanks[-19:], f"{time.strftime('%H:%M:%S')} from {self.said_at(x, y, obs)}" + (f" to {self.said_at(*end, obs)}" if end else " along points")
                       + (f", picture {self.said_at(*paper.rect[:2], obs)} to {self.said_at(*paper.rect[2:], obs)}" if (paper := self.paper_at(spot)) else ", not on a picture")
                       + (", arrow" if win32.is_arrow(self._hover) else "")]
        if paper := self.paper_at(spot):
            out.append(f"The line began on the picture, which goes from {self.said_at(*paper.rect[:2], obs)} to {self.said_at(*paper.rect[2:], obs)}")
        elif win32.is_arrow(self._hover):
            out.append(f"At {self.said_at(x, y, obs)} the pointer is a plain arrow, so that place isn't on the picture, or the chosen tool doesn't draw")
        b, g, r = (int(v) for v in capture.pixels((x, y, x + 1, y + 1))[0, 0])
        out.append(f"What is under it is #{r:02x}{g:02x}{b:02x}, and a line of that colour can't be seen{self._chosen(obs)}")
        return ". ".join(out) + ". Nothing was added, so there is nothing to undo."

    @staticmethod
    def _around(spots: list[tuple[int, int]], obs: Observation) -> tuple[int, int, int, int]:
        xs, ys, (ox, oy), (w, h) = [x for x, _ in spots], [y for _, y in spots], obs.origin, obs.size
        return max(ox, min(xs) - 6), max(oy, min(ys) - 6), min(ox + w, max(xs) + 7), min(oy + h, max(ys) + 7)

    @contextlib.contextmanager
    def _grip(self, a: dict, settle: float = 0.0, start: tuple[int, int] | None = None, end: tuple[int, int] | None = None):
        """Holds the mouse button of a drag, and the key with it, such as alt or the middle button to turn a 3D view.
        It is let go at `end`, unless something stopped it half way: then it is let go where it is."""
        which, mods = a.get("button") or "left", win32.parse_combo(a["hold"]) if a.get("hold") else []
        if mods:
            win32._send([win32._key(m) for m in mods])
        try:
            if mods:
                time.sleep(0.05)  # many 3D programs only look at the keys once per picture they draw
            win32.button(which, at=start)
            last = None
            try:
                time.sleep(max(settle, 0.05) if mods or which != "left" else settle)
                yield
                last = end
            finally:
                win32.button(which, up=True, at=last)
                if mods:
                    time.sleep(0.03)
        finally:
            if mods:
                if 0x12 in mods:  # alt let go by itself would open the window's menu
                    win32._send([win32._key(0xE8), win32._key(0xE8, up=True)])
                win32._send([win32._key(m, up=True) for m in reversed(mods)])

    def _ink(self, spots: list[tuple[int, int]], rest: float, slowly: bool = False, a: dict = {}) -> None:
        with self.takeover.injecting(), win32.click_through(self.overlays):
            self._travel(*spots[0])
            time.sleep(0.1 if slowly else 0.02)
            self._hover = win32.pointer()
            with self._grip(a, 0.05 if slowly else 0.02, spots[0], spots[-1]):
                for (x, y), (tx, ty) in zip(spots, spots[1:]):
                    self.check()  # a long line can still be stopped half way
                    steps = max(1, int(max(abs(tx - x), abs(ty - y)) / 14))
                    for i in range(1, steps + 1):
                        win32.move(x + (tx - x) * i // steps, y + (ty - y) * i // steps)
                        time.sleep(0.01 if slowly else 0.004)
                        self._hand()
                    time.sleep(rest)
                time.sleep(0.02)

    def _hold_still(self, under: list[Element] | None, start: tuple[int, int]) -> float:
        """How long to press before pulling. A program that draws everything itself, such as a simulator, may look at the mouse
        only ten times a second, and must see the press before the pointer has left the handle. If the last pull began at
        this same place, it didn't take, so it gets longer."""
        if under and (under[0].kind not in SURFACES or under[0].kind == "image" and under[0].name):
            return 0.03
        again, self._pulled = self._pulled and max(abs(a - b) for a, b in zip(self._pulled, start)) <= 6, start
        return 0.35 if again else 0.12

    def _do_drag(self, a, obs) -> str:
        if "points" in a:
            self._ask(None)  # the model's own word that this is final still counts
            return self._stroke(a, obs)
        x, y = self._point(a, obs)
        onto = isinstance(a.get("to_id"), int)
        tx, ty = self._point({"id": a["to_id"]}, obs) if onto else self._point(a, obs, "to_x", "to_y")
        if not any(win32.covers(h, x, y) for h in obs.notices):  # swiping one away starts on it
            self._make_way(along([(x, y), (tx, ty)]), obs, drawn=True)
        with win32.click_through(self.overlays):
            _, under = self._guard_point(x, y)
            win, chain = self._guard_point(tx, ty)
        if not isinstance(a.get("id"), int):
            self._nobody_new(_, obs)
        # Drawing a shape needs no pause at the end; dropping a file or a card does
        pause = 0.015 if chain and chain[0].name.lower().endswith("canvas") and not win32.is_browser_at(tx, ty) else 0.08
        above = [h for h in self.overlays if any(win32.covers(h, *p) for p in along([(x, y), (tx, ty)]))]
        slides = under[0] if under and under[0].kind in ("slider", "button", "thumb") else None  # “Slide to pay”
        kind = safety.lasting(safety.plain(slides.name)) if slides else ""
        if self._ask(safety.Ask(f"Drag “{slides.name[:80]}” in “{win.title}”", kind) if kind else
                     safety.Ask("Drag something to the Recycle Bin", also="delete") if any("recycle bin" in e.name.lower() for e in chain or []) else None):
            with win32.click_through(self.overlays):
                if self._guard_point(x, y)[0].hwnd != _.hwnd:
                    raise ActionFailed("the screen changed while waiting for approval")
        self.check()
        paper = is_paper(win) and win.hwnd == obs.window.hwnd
        area, page = self._field([(x, y), (tx, ty)], obs) if paper else ((x, y, x, y), None)
        before = capture.pixels(area) if paper else None
        l, t, r, b = self._around([(x, y), (tx, ty)], obs)
        here = l - area[0], t - area[1], r - area[0], b - area[1]
        watched = paper or not a.get("hold") and (a.get("button") or "left") == "left" and bool(under and under[0].name)
        self._pull(a, (x, y), (tx, ty), pause, 0.05 if paper else self._hold_still(under, (x, y)), above=above, watched=watched)
        if not paper:
            return "dragged"
        if (now := self._came(area, before, 0.8, (here, page))) is None:
            hover = self._hover
            self._pull(a, (x, y), (tx, ty), 0.08, 0.1, slowly=True, above=above)  # a busy PC can miss a quick one altogether
            if (now := self._came(area, before, 1.0, (here, page))) is None:
                self._hover = hover
                return f"dragged, but nothing new shows in the picture there, even when done again slowly. {self._blank((x, y), obs, win, (tx, ty))}"
        if not ink.within(ink.changed(before, now), here):
            return "dragged, but what changed in the picture is elsewhere, so this moved or changed something that was selected. Look at it before you go on"
        self._stand((x, y), (tx, ty), area, before, obs, win)
        return "dragged"

    def _do_scroll(self, a, obs) -> str:
        if type(a.get("to")) in (int, float):
            now = self.inspector.scrolling(self._front(obs).hwnd, max(0.0, min(100.0, float(a["to"]))))
            if now is None:
                raise ActionFailed("this window doesn't say how far it can scroll. Scroll by an amount, or press ctrl+home or ctrl+end")
            return f"scrolled to {max(0.0, now):.0f}% of the way down"
        amount = max(-30, min(30, int(a["amount"])))
        if a.get("keep") is True:
            return self._keep_scrolling(1 if amount > 0 else -1, a, obs)
        self._reach(obs.window.hwnd)
        spot = self._wheel_at(a, obs)
        with self.takeover.injecting(), win32.click_through(self.overlays):
            if spot:
                win32.move(*spot)
            win32.wheel(-amount, bool(a.get("sideways")))
            time.sleep(0.02)
        if win32.is_browser(obs.window.hwnd) and not a.get("quick"):
            self.check()
            self.inspector.after_scroll(obs.window.hwnd)
        return f"scrolled {'down' if amount > 0 else 'up'}"

    def _wheel_at(self, a: dict, obs: Observation) -> tuple[int, int] | None:
        """The wheel turns whatever is under the pointer. Without a place, that has to be the window in front, wherever the pointer
        was left. None if it is there already, or in a list or menu that belongs to it."""
        if isinstance(a.get("id"), int) or "x" in a:
            return self._point(a, obs)
        hwnd = self._front(obs).hwnd
        with win32.click_through(self.overlays):
            over = win32.window_at(*win32.cursor())
            if over == hwnd or over and win32.pid_of(over) == win32.pid_of(hwnd) and not win32.describe(over).title:
                return None
            spot = self.scroll_spot(hwnd)
            if spot and win32.window_at(*spot) != hwnd:
                raise ActionFailed("another window covers the middle of this one, so it was not scrolled. Move that away first, or give x and y of a place that is free")
        return spot

    def scroll_spot(self, hwnd: int) -> tuple[int, int] | None:
        """Where the pointer must go for the wheel to move the main content. None if it's fine where it is."""
        x, y = win32.cursor()
        if win32.window_at(x, y) == hwnd:
            under = self.inspector.glance(x, y)
            if under and under[0].kind in CONTENT:
                return None
        left, top, right, bottom = win32.window_rect(hwnd)
        focused = (self.inspector.focused() or [None])[0]
        if focused and focused.kind in ("document", "edit") and focused.rect[3] - focused.rect[1] > 100:
            x, y = focused.center
            if left < x < right and top < y < bottom and win32.window_at(x, y) == hwnd:
                return x, y
        l, t, r, b = win32.monitor_of(hwnd).box
        return (max(left, l) + min(right, r)) // 2, (max(top, t) + min(bottom, b)) // 2

    def _do_zoom(self, a, obs) -> str:
        """Ctrl and the wheel, which is how pictures, maps, pages and documents zoom around the pointer."""
        amount = a.get("amount", 3)
        if type(amount) not in (int, float) or not amount:
            raise ActionFailed("zoom needs an amount: 3 is a good step in, -3 a step out")
        self._front(obs)
        x, y = self._point(a, obs)
        with self.takeover.injecting(), win32.click_through(self.overlays):
            self._travel(x, y)
            win32._send([win32._key(0x11)])
            try:
                for _ in range(min(12, max(1, round(abs(amount))))):
                    self.check()
                    win32.wheel(1 if amount > 0 else -1)
                    time.sleep(0.04)
            finally:
                win32._send([win32._key(0x11, up=True)])
        return f"zoomed {'in' if amount > 0 else 'out'} there. Look whether it is in the middle, and drag or zoom again if not"

    def _do_read(self, a, obs) -> str:
        if isinstance(a.get("file"), str) and a["file"].strip():
            raise ActionFailed("read gives the words of the window in front. Open the file first, and then read it")
        return self._words_in_front(self._front(obs), a.get("part"))

    def _words_in_front(self, window, part: object) -> str:
        """The exact words of a page, a PDF, an email or a note, so that nothing is copied from a picture."""
        if not str(part or "").strip().isdigit() or int(part) < 2:
            self._go_through(window.hwnd)
        text = self.inspector.whole(window.hwnd)
        if len(text) < 3:
            raise ActionFailed("as far as Windows can tell, nothing is written in this window. If the picture shows words, read them there: zoom in on small print, "
                               "and scroll for the rest. If it shows none, it is empty, so don't read it again")
        parts = pieces(text)
        n = min(len(parts), max(1, int(part))) if str(part or "").strip().isdigit() else 1
        more = f'\n(That was part {n} of {len(parts)}. {{"do":"read","part":{n + 1}}} gives the next)' if n < len(parts) else f"\n(The end, part {n} of {n})" if n > 1 else ""
        return f"“{_cut(window.title, 80)}” says, word for word:\n{parts[n - 1]}{more}"

    def _go_through(self, hwnd: int) -> None:
        """Goes down a page to its end and back, as someone reading does. Many pages only load what is further down once
        somebody gets there, and the user sees what is being read."""
        if not self.in_view or win32.foreground() != hwnd:
            return
        at = self.inspector.scrolling(hwnd)
        if at is None or not 0 <= at < 97:
            return  # nothing to scroll, or it is at the end already
        end, spot = time.monotonic() + THROUGH + 4 * self.watched, at
        pace = max(2.0, (100 - at) / 20)
        try:
            while time.monotonic() < end:
                self.check()
                if spot >= 99.5:  # at the end, unless more has come meanwhile
                    time.sleep(0.2)
                    spot = self.inspector.scrolling(hwnd) or 0
                    if spot >= 97:
                        break
                spot += pace
                if self.inspector.scrolling(hwnd, min(100.0, spot)) is None or win32.foreground() != hwnd:
                    break
                time.sleep(0.05 + 0.3 * self.watched)
        finally:
            if win32.foreground() == hwnd:
                self.inspector.scrolling(hwnd, at)

    def _do_power(self, a, obs) -> str:
        """Shut down, restart, sign out, sleep or lock, asked of Windows itself instead of clicked together."""
        what = POWER.get(re.sub(r"[^a-z]", "", a["what"].lower()))
        if not what:
            raise ActionFailed('what is one of "shut down", "restart", "sign out", "sleep" and "lock"')
        if what != "lock":
            self._ask(safety.Ask({"shut down": "Shut down this PC", "restart": "Restart this PC", "sign out": "Sign out of Windows", "sleep": "Put this PC to sleep"}[what], "power"))
        win32.power(what)
        return {"lock": "locked the PC", "sleep": "put the PC to sleep"}.get(
            what, f"asked Windows to {what}. If a program still has something to save, Windows shows which one, and the user decides there. Say done")

    def _keep_scrolling(self, way: int, a: dict, obs: Observation) -> str:
        """Slowly on, for somebody who is reading, until they say something, take the mouse or it ends."""
        hwnd, before, n, spot = self._front(obs).hwnd, None, 0, self._wheel_at(a, obs)
        end = time.monotonic() + 120
        while time.monotonic() < end:
            self.check()
            with self.takeover.injecting(), win32.click_through(self.overlays):
                if not n and spot:
                    win32.move(*spot)
                win32.wheel(-way)
            n += 1
            pause = time.monotonic() + 0.4
            while time.monotonic() < pause:
                self.check()
                time.sleep(0.03)
            if n % 4 == 0:
                now = self.inspector.scrolling(hwnd)
                if now is not None and now == before:
                    return "scrolled to the " + ("end" if way > 0 else "top")
                before = now
        return "scrolled for two minutes"

    def _capture_figure(self, words: str, a: dict, obs) -> str:
        """The table or picture that the words belong to, whole, wherever on the page it is."""
        win = self._front(obs)
        end = time.monotonic() + 1.5
        while isinstance(found := self.inspector.figure(win.hwnd, words), list) and win32.is_browser(win.hwnd) and time.monotonic() < end:
            self.check()
            time.sleep(0.15)  # the page may still be loading
        if not isinstance(found, tuple):
            there = "; ".join(found or [])
            raise ActionFailed(f"no table or picture here belongs to “{words[:80]}”" + (f". There are: {there}" if there else "") + '. Use the words of its caption or of the heading above it, or capture it by id or "area"')
        what, said = found
        rect, view = self.inspector.figure_at(win.hwnd)
        self.check()
        note, high, tall = "", rect[3] - rect[1], view[3] - view[1]
        left, right = max(rect[0], view[0]), min(rect[2], view[2])
        if right - left < 8 or high < 8 or tall < 40:
            raise ActionFailed(f"the {what} for “{said}” can't be brought into view. Scroll to it, and capture it by id or \"area\"")
        if right - left < rect[2] - rect[0] - 4:
            note = ". It is wider than the window, so its sides are cut off"
        name = a["name"] if isinstance(a.get("name"), str) else ""
        if type(a.get("seconds")) in (int, float) and a["seconds"] > 0:
            return self._saved(capture.recording(uia.within(rect, view), float(a["seconds"]), self.check, name), name, f", the {what} for “{said}”{note}")
        if high <= tall * 0.7 and rect[1] >= view[1] and rect[3] <= view[3]:
            image = capture.look((left, rect[1], right, rect[3]))
        else:
            looks, row = [], 0.0  # from its top in the middle to its end in the middle, clear of bars that stay at the edges
            for _ in range(MOST_LOOKS):
                if row >= high + tall * 0.45:
                    break
                self.check()
                now, view = self.inspector.figure_at(win.hwnd, min(row, high))
                if win32.foreground() != win.hwnd:
                    raise ActionFailed("another window came to the front during the capture. Look, and do it again")
                if now[3] - now[1] != high:  # more of it has loaded meanwhile
                    looks, high, row = [], now[3] - now[1], 0.0
                    continue
                top, bottom = max(now[1], view[1]), min(now[3], view[3])
                if bottom - top > 4:
                    looks.append((capture.look((left, top, right, bottom)), top - now[1], round((view[1] + view[3]) / 2) - now[1]))
                row += tall * 0.45
            image, lost = capture.together(looks, right - left, high)
            if lost:
                note += f". Only {round(100 * (high - lost) / high)}% of it is in the picture, because it is so tall. Capture the rest by “area”"
            else:
                note += ", put together from several looks"
        image = capture.trimmed(image) if what == "figure" else image
        return self._saved(capture.save(image, name), name, f", the {what} for “{said}”, {image.width} by {image.height} pixels{note}")

    def _saved(self, saved, name: str, what: str = "") -> str:
        if Path(saved).suffix != ".gif":
            self.last_picture = saved
            self.captures |= {n.strip().lower(): saved for n in (name, Path(saved).stem, Path(saved).name) if n.strip()}
        return f"saved {saved}{what}. It is on the clipboard too, so ctrl+v puts it in a message, document or folder"

    def _alone(self, obs) -> tuple[int, int, int, int]:
        """The box of the front window, once nothing of another program lies over it: the picture of a window is often sent to somebody."""
        hwnd, (ox, oy), (sw, sh) = obs.window.hwnd, obs.origin, obs.size
        box = uia.within(win32.frame(hwnd), (ox, oy, ox + sw, oy + sh))  # without the invisible border, through which one sees what is behind
        for notice in win32.notifications():
            if uia.overlaps(box, win32.window_rect(notice)):
                l, t, r, b = uia.within(box, win32.window_rect(notice))
                self._make_way([((l + r) // 2, (t + b) // 2)], obs, drawn=True)
        for w in win32.list_windows(titled_only=False):  # from front to back
            if w.hwnd == hwnd:
                break
            if w.title and w.pid != obs.window.pid and uia.overlaps(box, over := win32.frame(w.hwnd)):
                l, t, r, b = uia.within(box, over)
                with win32.click_through(self.overlays):
                    if win32.window_at((l + r) // 2, (t + b) // 2) == w.hwnd:  # not one that is only a see-through layer
                        raise ActionFailed(f"“{w.title[:80]}” lies over that window and would be in the picture. Move or minimise it first, or switch to the window")
        return box

    def _do_capture(self, a, obs) -> str:
        words = " ".join(str(a.get("of") or "").split())
        if by_words({**a, "do": "capture"}):
            return self._capture_figure(words, a, obs)
        (ox, oy), (sw, sh) = obs.origin, obs.size
        area = a.get("area")
        if isinstance(a.get("id"), int):
            self._point(a, obs)  # says so if it isn't there
            box = obs.by_id[a["id"]].rect
        elif a.get("of") == "window":
            box = self._alone(obs)
        elif area is None:
            box = (ox, oy, ox + sw, oy + sh)
        elif isinstance(area, list) and len(area) == 4 and all(type(v) in (int, float) for v in area):
            box = (*self._point({"x": min(area[0], area[2]), "y": min(area[1], area[3])}, obs),
                   *self._point({"x": max(area[0], area[2]), "y": max(area[1], area[3])}, obs))
        else:
            raise ActionFailed("area needs [left, top, right, bottom], each 0 to 1000")
        box = (max(box[0], ox), max(box[1], oy), min(box[2], ox + sw), min(box[3], oy + sh))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            raise ActionFailed("that part of the screen is too small to capture")
        name = a["name"] if isinstance(a.get("name"), str) else ""
        seconds = a.get("seconds")
        if type(seconds) in (int, float) and seconds > 0:
            return self._saved(capture.recording(box, float(seconds), self.check, name), name)
        return self._saved(capture.picture(box, name), name)

    def _do_find(self, a, obs) -> str:
        text = " ".join(a["text"].split())
        if len(text) < 2:
            raise ActionFailed("find needs at least a word")
        win = self._front(obs)
        begun = time.monotonic()
        found = self.inspector.reveal(win.hwnd, text)
        while not found and win32.is_browser(win.hwnd) and time.monotonic() - begun < 1.5:
            self.check()
            time.sleep(0.15)  # the page may still be loading
            found = self.inspector.reveal(win.hwnd, text)
        if not found:
            found = (self._load_more if win32.is_browser(win.hwnd) else self._search_down)(win.hwnd, text)
        if not found:
            raise ActionFailed(f"nothing in this window says “{text[:60]}”, looking down to the end; try fewer words, scroll up, or press ctrl+f")
        name, others = found
        return f"scrolled to “{_cut(name)}”" + (f"; {others} more match" if others else "")

    def _load_more(self, hwnd: int, text: str) -> tuple[str, int] | None:
        """Feeds and long lists on the web load more each time their end is reached, so keep going there until the words
        turn up or nothing new comes."""
        end, before, since = time.monotonic() + LOAD_MORE, None, time.monotonic()
        while time.monotonic() < end:
            self.check()
            now = self.inspector.furthest(hwnd)
            if now is None:
                return None
            if now != before:
                if before is not None and (found := self.inspector.reveal(hwnd, text)):
                    return found
                before, since = now, time.monotonic()
            elif time.monotonic() - since > 1.0:
                return None  # nothing new has come, so this is the end
            time.sleep(0.08)
        return None

    def _search_down(self, hwnd: int, text: str) -> tuple[str, int] | None:
        """Many Windows apps list only what has been scrolled to, so scroll and look again until the end."""
        left, top, right, bottom = win32.window_rect(hwnd)
        x, y = (left + right) // 2, (top + bottom) // 2
        end, before = time.monotonic() + 6, None
        while time.monotonic() < end:
            self.check()
            with self.takeover.injecting(), win32.click_through(self.overlays):
                if win32.window_at(x, y) != hwnd:
                    return None
                win32.move(x, y)
                win32.wheel(-5)
            time.sleep(0.2)
            if found := self.inspector.reveal(hwnd, text):
                return found
            now = self.inspector.places(hwnd)
            if not now or now == before:
                return None  # nothing moved, so this is the end
            before = now
        return None

    def begun_before(self, piece: str) -> bool:
        """Does the box hold the start of this text already, such as after a break in the middle of typing? Then only the
        whole text can tell whether it is all there or has to be typed again."""
        focused = self.inspector.focused()
        there = _one_line(focused[0].value or focused[0].text) if focused else ""
        words = _one_line(piece)
        return bool(there) and (there.startswith(words) or words.startswith(there))

    def can_type_early(self, obs: Observation) -> bool:
        """May a long text go in while the model is still writing it? Only in a plain text field, where
        nothing in the text could send or run anything. Otherwise the whole text is checked first."""
        if safety.is_shell(obs.window) or safety.is_messaging(obs.window):
            return False
        focused = self.inspector.focused()
        if not focused or focused[0].kind not in ("edit", "document") or any(e.password for e in focused):
            return False
        return (obs.window.hwnd, _one_line(focused[0].value or focused[0].text)) not in self.opened.whole  # it may be about to come once more

    def _choosing(self, win, focused) -> bool:
        """Is a drop-down list open that was just clicked? Letters jump to the choice that begins with them."""
        return self._list == win.hwnd and focused[0].kind in ("list", "listitem", "menu", "menuitem", "tree", "treeitem", "dataitem", "option")

    def _to_box(self, a, obs: Observation) -> str:
        """Some models name the box in the same step, and then the text belongs there, not where the cursor happens to be."""
        place = all(type(a.get(k)) in (int, float) for k in ("x", "y"))
        if self.midway or type(a.get("id")) is not int and not place:
            return ""
        box = obs.by_id.get(a["id"]) if type(a.get("id")) is int else None
        if type(a.get("id")) is int and not box:
            raise ActionFailed(f"there is no element {a['id']} any more, so nothing was typed. Look again")
        if box and box.kind not in (*FIELDS, "document", "cell"):
            return ""  # a button or a label that takes no text: the cursor counts
        now = self.inspector.focused()
        if box and now and now[0].kind == box.kind and overlap(now[0].rect, box.rect):
            return ""
        return self._do_click({"do": "click", **{k: a[k] for k in ("id", "x", "y") if a.get(k) is not None}}, obs) + " and "

    def _do_type(self, a, obs) -> str:
        went = self._to_box(a, obs)
        return went + self._type(a, obs)

    def _type(self, a, obs) -> str:
        text = a["text"].replace("\r\n", "\n")
        win = self._front(obs)
        browser = win32.is_browser(win.hwnd)
        self._spare_old_text(win)
        focused = self.inspector.focused()
        until = self._clicked + 1.5
        while browser and focused and not _takes_text(focused[0]) and not self._choosing(win, focused) and time.monotonic() < until:
            time.sleep(0.02)  # a busy page takes a moment to put the cursor in the field just clicked
            focused = self.inspector.focused()
        aimed, self._aimed = self._aimed if time.monotonic() - self._clicked < 3 else None, None
        self._box = win.hwnd, focused[0] if focused else aimed or (self._box[1] if self._box[0] == win.hwnd else None)
        tried = False
        while browser and aimed and focused and focused[0].kind in FIELDS and not overlap(focused[0].rect, aimed.rect):
            if time.monotonic() > until - 0.7 and not tried:
                tried, until = True, time.monotonic() + 1.2  # the click got lost, so put the cursor there directly, once
                self.check()
                self.inspector.focus(win.hwnd, aimed)
            elif time.monotonic() > until - 0.7:
                if not self._doubt(aimed.name):
                    break
                raise ActionFailed(f"the cursor is in “{focused[0].name[:60]}”, not in “{aimed.name[:60]}”, so the text would go into the wrong box")
            time.sleep(0.02)
            focused = self.inspector.focused()
        if browser and win.process.lower() in BROWSERS and len(text) > 1 and focused and not _takes_text(focused[0]) \
                and not self._choosing(win, focused) and self._doubt("typing"):
            raise ActionFailed("no text box has the cursor, so the text would be lost. Click in the right box, then type")
        if a.get("again") is not True and not self.midway:  # only now is it certain that this is the right box
            if self._not_twice(win, text, focused):
                win32.press("ctrl+end")  # where typing it would have left the cursor, or the next words would replace it all
                return "the box already holds exactly this text, so nothing had to be typed. That part is done"
        shell = safety.is_shell(win)
        commands = shell or safety.takes_commands(win, focused)
        before = self._line[1] if commands and self._line[0] == win.hwnd else ""
        if self._ask(safety.check_type(text, win, focused, before) or (self._chat(obs, win, focused) or safety.check_form(self._box[1], obs.elements, win)
                                                                       or self._connects(obs, win, focused) if "\n" in text else None)):
            self._front(obs)
        self._line = (win.hwnd, (before + text).split("\n")[-1]) if commands else (0, "")
        written = len(text)
        if browser and focused and (date := dates.keys(text, obs.elements, focused[0])):
            self.check()
            for _ in range(date[0]):
                win32.press("left")
            text = date[1]
        if not self._mine:
            held = focused[0] if focused and focused[0].kind in ("edit", "cell", "combobox") and not focused[0].password else None
            value = " ".join((held.value or "").split()) if held else ""
            self.replaced = value if value and value != held.name and len(value) <= 200 else ""
        self._mine += text or " "
        self.typed_in = focused[0] if focused and focused[0].kind in ("edit", "document", "combobox") else None
        if win.process.lower() == "excel.exe":
            fresh = self._entry == win.hwnd or bool(focused) and focused[0].kind == "cell" and not self._editing
            self._entry = win.hwnd if fresh else 0
            text = own_words(text) if fresh else text
        elif browser and focused and (cell := web_cell(focused[0])):
            self._type_rows(own_words(text), cell, obs)
            return f"typed {written} characters"
        elif browser and focused and is_name_box(focused[0]):
            win32.press("ctrl+a")  # a second click in it adds to what is there
            self._heading = text
        box = win32.text_box()  # always asked, because that also waits until the program has taken the click or key just before
        box = 0 if "\t" in text else box  # there, a tab may have to move to the next field
        for i in range(0, len(text), 24):
            self.check()
            if win32.foreground() != obs.window.hwnd:
                raise ActionFailed(f"the window changed after typing {i} characters")
            if box:
                win32.insert(box, text[i:i + 24])
                continue
            win32.type_chunk(text[i:i + 24])
            time.sleep(0.004)
        # Only in real browsers: apps built on one, such as VS Code, often hide what is in their editor, and
        # believing it is empty would get the text typed twice.
        if browser and win.process.lower() in BROWSERS and text.strip() and "\n" not in text and focused \
                and focused[0].kind == "edit" and "not accessible" not in focused[0].name:
            self._typed = focused[0], time.monotonic()
        self.opened.last_typed = win.hwnd, a["text"].replace("\r\n", "\n")
        return f"typed {written} characters"

    def holds(self, win: win32.Window, text: str) -> str:
        """What has just been typed, read back. If it is all that the box holds, that is worth saying: a model that isn't sure
        types it again. Nothing if the box holds more, or keeps to itself what is in it."""
        words, until = _one_line(text), time.monotonic() + 0.4
        while len(words) > 1 and not safety.is_shell(win):
            now = self.inspector.focused()
            box = now[0] if now else None
            if not box or box.kind not in ("edit", "document") or box.password or (box.kind, box.name) in self._mute:
                break
            there = _one_line(box.value or box.text)
            if there == words:
                self.opened.whole.add((win.hwnd, words))
                self.opened.put.add((win.hwnd, _exactly(text)))
                same = _exactly(box.value or box.text) == _exactly(text)
                return ". The box now holds exactly this text" if same else ". The box now holds this text and nothing else. Only its spaces or line breaks differ"
            if not words.startswith(there) or time.monotonic() > until:  # until then it may still be on its way
                if not there:
                    self._mute.add((box.kind, box.name))
                break
            time.sleep(0.03)
        return ""

    def last_box(self, obs: Observation) -> Element | None:
        """The box in this window that was written in last."""
        return self._box[1] if self._box[0] == obs.window.hwnd else None

    def _not_twice(self, win: win32.Window, text: str, focused: list[Element] | None) -> bool:
        """A model that overlooks what it has just typed would type it again. That a box holds exactly this text is said each time.
        True if all of it was to be replaced by the same: then it is as they want it, and the steps after it, such as saving, go on.
        That the words are somewhere in it is said once, and only if they were typed just before: they may be wanted twice."""
        last, self.opened.last_typed = self.opened.last_typed, (0, "")
        words, box = _one_line(text), focused[0] if focused else None
        put = (win.hwnd, _exactly(text)) in self.opened.put  # some programs change the line breaks they are given: typing it again changes nothing

        def there(e: Element) -> bool:
            held = e.value or e.text
            return _exactly(held) == _exactly(text) or put and _one_line(held) == words
        if box and len(words) > 1 and box.kind in ("edit", "document") and not box.password and words != box.name and not safety.is_shell(win) \
                and there(box) and (now := self.inspector.focused()) and there(now[0]):
            if self._all_picked:
                return True
            raise ActionFailed("nothing was typed, because the box already holds exactly this text. That part is done, so go on with what is left. "
                               'Only if the user wants it there twice, type it with "again":true')
        if last != (win.hwnd, text) or len(words) < 2 or not focused or focused[0].password:
            return False
        if words in " ".join((focused[0].text or focused[0].value or "").split()):
            raise ActionFailed(f"nothing was typed, because {words[:60]!r} is already there: you typed it just before. Look again, and go on "
                               "with what is left. Only if the user wants it there twice, do it again")
        return False

    def _spare_old_text(self, win: win32.Window) -> None:
        """Notepad and others come back with what the person wrote last time. Something new must not land in the middle of that.
        Said once: the model may know better."""
        whose = self.opened.first_words(win.hwnd)
        if not whose or win32.is_browser(win.hwnd) or safety.is_shell(win) or self.old_text():
            return
        until = time.monotonic() + (0.6 if whose == "ours" else 0)
        while not ((now := self.inspector.focused()) and _takes_text(now[0])) and time.monotonic() < until:
            time.sleep(0.03)  # a program that has only just opened
        box = now[0] if now else None
        if not box or box.password or not (box.kind == "document" or box.kind == "edit" and box.rect[3] - box.rect[1] > 80):
            return
        text = " ".join((box.text or box.value or "").split())
        if text and text != box.name:
            raise ActionFailed(f"nothing was entered, because “{win.title[:60]}” already holds text that isn't yours. If the user asked for something new, "
                               "such as a letter or a note, start a new, empty one there first (usually ctrl+n), then type. Only if they want it "
                               + ("in this very text" if whose == "ours" else "in this text, where the cursor is") + ", do it again as it was")

    def _doubt(self, what: str) -> bool:
        """Worth stopping for? Not twice in a row: some pages describe themselves wrongly, and then the model must win."""
        now = time.monotonic()
        doubted, self._doubted = self._doubted, (what, now)
        return doubted[0] != what or now - doubted[1] > 10

    def _arrived(self) -> None:
        """Did the text typed just before really reach its web page? Otherwise a form could be sent in blank."""
        if not self._typed:
            return
        (field, typed), self._typed = self._typed, None
        if time.monotonic() - typed > 5:
            return  # an earlier task's; the page may have cleared it since
        while True:
            now = self.inspector.focused()
            if not now or now[0].value or (now[0].kind, now[0].name) != (field.kind, field.name):
                return
            if time.monotonic() - typed > 0.6:
                break
            time.sleep(0.02)
        if field.name not in self._silent:  # some fields never say what is in them, so ask only once
            self._silent.add(field.name)
            raise ActionFailed(f"“{field.name}” still looks empty after typing. Look at the screen, and type it "
                               "again if it is missing")

    def _do_key(self, a, obs) -> str:
        win = self._front(obs)
        repeat = max(1, min(50, int(a.get("repeat", 1))))
        win32.parse_combo(a["keys"])
        if safety.normalise(a["keys"]) == "alt+f4":
            return self._do_close({}, obs)  # with the same care
        keys = safety.normalise(a["keys"])
        self.opened.last_typed = 0, ""  # a new line, another field: the same words may well belong there too
        if keys == "ctrl+v":
            self._spare_old_text(win)
        if keys in ("up", "down", "left", "right", "home", "end") and self._opener and time.monotonic() - self._clicked < 0.4 and not win32.is_browser(win.hwnd):
            until = self._clicked + 0.35  # the list or calendar it opens takes the keys only once it has unfolded
            while time.monotonic() < until and (now := self.inspector.focused()) and now[0].name == self._opener:
                self.check()
                time.sleep(0.02)
        matters = keys.split("+")[-1] in ("enter", "space")
        enters = keys in ("ctrl+v", "shift+insert") or len(keys.split("+")[-1]) == 1 and not {"ctrl", "alt", "win"} & set(keys.split("+"))
        pastes = keys in ("ctrl+v", "ctrl+shift+v", "shift+insert")
        focused = self.inspector.focused() if matters or enters or pastes else None
        safety.check_entry(keys, focused)
        commands = (matters or pastes) and safety.takes_commands(win, focused)
        pasted = self._pasted(win, focused) if pastes and commands else ""
        focused = focused if matters else None
        if matters and focused:
            if focused[0].kind in PRESSABLE:
                safety.leave_to_them(focused[0].name, obs.elements)
            elif focused[0].password:
                safety.leave_to_them("Save", obs.elements)
        line = self._line[1] if self._line[0] == win.hwnd else ""
        if commands and matters and self._recalled == win.hwnd:
            line = self._brought_back(win, focused) or line
        ask = safety.check_key(a["keys"], win, focused, line)
        if "\n" in pasted and (runs := safety.check_type(pasted, win, None, line)) and runs.kind in ("run", "power"):
            ask = runs  # a line break in it is as good as Enter
        if keys == "enter" and not (ask and ask.kind):
            ask = self._starts(win, focused) or ask
        if matters and not ask:
            ask = self._answering(obs, win, focused) or (self._chat(obs, win, focused) if keys.endswith("enter") else None) \
                or (safety.check_form(focused[0] if focused else self._box[1] if self._box[0] == win.hwnd else None, obs.elements, win) if keys == "enter" else None) \
                or (self._connects(obs, win, focused) if keys == "enter" else None)
        if matters and focused and focused[0].kind in PRESSABLE and focused[0].name and not (ask and ask.kind):
            ask = self._by_context(focused[0], obs, win, ask)  # the same button, only pressed with a key
        if keys.endswith("tab"):
            self._box = 0, None
        if self._ask(ask):
            self._front(obs)
            repeat = 1  # one approval covers one press
        if pasted:
            self._line = win.hwnd, (line + pasted).split("\n")[-1]
        if keys in ("enter", "esc", "ctrl+c", "up", "down"):
            self._line = (0, "")
            self._recalled = win.hwnd if keys in ("up", "down") else 0
        elif keys == "backspace":
            self._line = (self._line[0], self._line[1][:-repeat])
        for n in range(repeat):
            self.check()
            if (now := win32.foreground()) != obs.window.hwnd:
                if not now or win32.is_own(now):  # for a moment no window is in front, or it is ours
                    self._front(obs)
                elif n and safety.normalise(a["keys"]) not in ("up", "down", "left", "right", "tab", "pageup", "pagedown", "backspace"):
                    return f"pressed {a['keys']} {n} of {repeat} times. Then “{win32.describe(win32.foreground()).title[:80]}” came to the front"
                else:
                    raise ActionFailed(f"“{win32.describe(now).title[:80]}” came to the front, so {a['keys']} was pressed only {n} of {repeat} times")
            win32.press(a["keys"])
            time.sleep(0.008)
        if keys == "enter" and focused and is_name_box(focused[0]) and win32.is_browser(win.hwnd):
            self._into_the_sheet(self._heading or focused[0].value)  # the box itself is a moment behind
            self._heading = ""
        return f"pressed {a['keys']}"

    def _type_rows(self, text: str, start: tuple[int, int], obs: Observation) -> None:
        """Row by row into a spreadsheet in the browser. On Enter some go back to the column where the row began, as
        Excel does, and some just go down. The first row shows which; after that whole rows are sent, and where the
        cursor went is only checked now and then, because each look costs a quarter of a second."""
        rows, back = text.split("\n"), None
        for i, row in enumerate(rows):
            self.check()
            if win32.foreground() != obs.window.hwnd:
                raise ActionFailed(f"the window changed after typing {i} rows")
            for k in range(0, len(row), 24):
                win32.type_chunk(row[k:k + 24])
                time.sleep(0.004)
            if i == len(rows) - 1:
                return
            win32.type_chunk("\n")
            tabs, last = row.count("\t"), i >= len(rows) - 2
            if back is not None and not last and (i + 1) % CHECK_ROWS:
                for _ in range(0 if back else tabs):
                    win32.press("left")
                continue
            at = self._row_reached(start[1] + i + 1)
            if not at:
                if last and not rows[i + 1]:
                    return  # nothing more to type
                raise ActionFailed(f"after row {i + 1} the cursor didn't go to the next row. Look which cells are filled, then go on from there")
            if tabs:
                back = at[0] == start[0]
            if at[0] not in (start[0], start[0] + tabs):
                raise ActionFailed(f"after row {i + 1} the cursor is in another column than expected. Look which cells are filled, then go on from there")
            for _ in range(at[0] - start[0]):
                win32.press("left")

    def _row_reached(self, row: int) -> tuple[int, int] | None:
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            now = self.inspector.focused()
            at = web_cell(now[0]) if now else None
            if at and at[1] == row:
                return at
            self.check()
            time.sleep(0.01)
        return None

    def _into_the_sheet(self, cell: str) -> None:
        """A spreadsheet in the browser needs a moment to get to the cell, and now and then leaves the cursor in the
        name box. What is typed next would land in the wrong cell, or in that box."""
        cell = (cell or "").strip().upper().replace("$", "").rpartition("!")[2].partition(":")[0]
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            self.check()
            at = self.inspector.focused()
            if at and not is_name_box(at[0]) and (not cell or at[0].name.upper().split()[-1:] == [cell]):
                return
            time.sleep(0.02)
        if at and is_name_box(at[0]):
            win32.press("esc")
            time.sleep(0.1)

    @staticmethod
    def _chat(obs: Observation, win: win32.Window, focused: list[Element] | None) -> safety.Ask | None:
        """Enter in a box with a Send button beside it, in whatever program."""
        box = focused[0] if focused else None
        if box and safety.is_chat_box(box, obs.elements):
            return safety.Ask(f"Press Enter in “{win.title}”, which may send a message", "send")
        return None

    def _brought_back(self, win: win32.Window, focused: list[Element] | None) -> str:
        """The command at the prompt after an arrow key: only the terminal itself knows which one that is."""
        shown = self.inspector.elements(win.hwnd, win32.window_rect(win.hwnd), False) if win32.is_terminal(win.cls) else focused
        return next((line for e in shown or [] if e.kind in ("document", "edit") and (line := safety.at_prompt(e.value or e.text))), "")

    def _pasted(self, win: win32.Window, focused: list[Element] | None) -> str:
        """What pasting would put into a terminal. A page's own Copy button may have put anything there."""
        text = win32.clipboard_text()
        if text is None and safety.is_console(win, focused):
            raise ActionFailed("nothing was pasted, because what is on the clipboard can't be read, and here it could run something. Type the command instead")
        return (text or "").replace("\r\n", "\n").replace("\r", "\n")

    def _connects(self, obs: Observation, win: win32.Window, focused: list[Element] | None) -> safety.Ask | None:
        """Enter in the window where a connection is set up, unless the cursor is on something else there."""
        if focused and (focused[0].password or focused[0].kind in PRESSABLE) or not safety.REMOTE_TOOL.search(f"{win.process} {win.title}"):
            return None
        return safety.check_connect(obs.elements or self.inspector.elements(win.hwnd, win32.window_rect(win.hwnd), False) or [], win)

    def _answering(self, obs: Observation, win: win32.Window, focused: list[Element] | None) -> safety.Ask | None:
        """Enter or Space on a question's “Yes” or “OK” counts as clicking it."""
        at = focused[0] if focused else None
        if at and at.kind in PRESSABLE:
            return safety.check_agree(at.name, self.inspector.question(win.hwnd, at.center), win) \
                if safety.agreeing(at.name) else None
        left, top, right, bottom = win32.window_rect(win.hwnd)
        here = [e for e in obs.by_id.values() if left <= e.center[0] < right and top <= e.center[1] < bottom]
        if len(here) > DIALOG or not any(safety.agreeing(e.name) for e in here):
            return None  # not a question; most presses of Enter end here, at no cost
        return safety.check_agree("OK", self.inspector.question(win.hwnd), win)

    def _do_open(self, a, obs) -> str:
        target = a["target"].strip()
        if target.lower().startswith("file:"):
            target = url2pathname(re.sub(r"^file:(?://(?:localhost)?(?=/))?", "", target, flags=re.I))
        self.opened.expect(shown := win32.list_windows(), win32.every_window())
        there = {x.hwnd: x.title for x in shown}
        if "://" in target:
            self._ask(safety.check_open(target))
            before = win32.foreground()
            apps.open_url(target)
            label = target
        elif (hit := self._file_or_app(target)) and isinstance(hit[0], Path):
            file, note = hit
            self._ask(safety.check_file(file))
            before, label = win32.foreground(), file.stem
            try:
                if a.get("admin") is True and win32.is_admin():
                    win32.run_as_admin(str(file), "", str(file.parent))
                else:
                    self.show(file)
            except OSError as e:
                raise ActionFailed(f"no program here opens {file.suffix or 'such'} files by itself" if getattr(e, "winerror", 0) == 1155 else f"Windows would not open {file.name}: {e.strerror or e}") from None
            return self._until_open(target, file.name, label.lower(), before, there) + f"{note}"
        else:
            label, app_id = hit
            self._ask(safety.check_open(label))
            before = win32.foreground()
            if a.get("admin") is True:
                if not win32.is_admin():
                    raise NeedsAdmin(f"Opening “{label}” as administrator only helps if Flugs runs as administrator too")
                if not apps.launch_admin(app_id):
                    raise ActionFailed(f"Windows would not open “{label}” as administrator")
            else:
                apps.launch_app(app_id)
        return self._until_open(target, label, label.lower(), before, there)

    def _file_or_app(self, target: str) -> tuple:
        """An app, or a file or folder by its path or its name. If it isn't where it should be, the one of that name is taken, and that is said."""
        said = os.path.expanduser(os.path.expandvars(target.strip('"“”\' ')))
        if ":" in re.sub(r"^[A-Za-z]:(?=[\\/])", "", said) and re.search(r"[\\/.]", said):
            raise ActionFailed(f"“{target[:80]}” isn't a path that can be opened")
        path = Path(said)
        a_path = bool(re.search(r"[\\/]", said))
        if a_path:
            if said[:2] in ("\\\\", "//"):
                self._ask(safety.Ask(f"Open {said[:120]}, which is on another computer", also="run"))
            with contextlib.suppress(OSError):
                if path.is_absolute() and path.exists():
                    return path, ""
        ending = a_path or bool(re.search(r"\w\.\w{1,8}$", said))
        app = None if a_path else self.index.find(target)
        if app and (not ending or app[0].casefold() == target.casefold()):
            return app
        ours = [Path(f) for f in (self.last_picture, *reversed(self.captures.values())) if f]
        name, there = path.name.casefold(), [f for f in [*ours, *files.kept(folders=True)] if f.exists()]
        words = [w for w in re.split(r"[\s_\-]+", path.stem.casefold() if ending else name) if w]
        for same in (lambda f: f.name.casefold() == name, lambda f: f.stem.casefold() == (path.stem.casefold() if ending else name),
                     lambda f: words and not a_path and all(w in f.stem.casefold() for w in words) and (not ending or f.suffix.casefold() == path.suffix.casefold())):
            hits = list(dict.fromkeys(f for f in there if same(f))) if name else []
            if hits := hits if ending else [f for f in hits if not safety.check_file(f)]:  # a program is only run if it is named as one
                others = f", the newest of {len(hits)}" if len(hits) > 1 else ""
                return hits[0], (f". There is nothing at {said[:200]}, so it is the one" if a_path else ". It is") + f" in {hits[0].parent}{others}"
        if app:
            return app
        newest = ", ".join(f.name for f in there if f.is_file())[:300]
        raise ActionFailed((f"there is no file “{said[:200]}”" if ending else f"no installed app is called “{target}”, and no file or folder in the usual places. For an app, try the name it has in the Start menu, or press win, "
                            "type the name and look what comes up") + (f". The newest files are: {newest}" if newest else ""))

    def _until_open(self, target: str, label: str, called: str, before: int, there: dict) -> str:
        """Waits until its window is in front."""
        begun = time.monotonic()
        page = "://" in target and win32.is_browser(before)  # it can come up in the very window that is in front, as a new tab
        while (took := time.monotonic() - begun) < (12 if win32.at_a_distance() else 6):  # a virtual desktop starts things slowly
            self.check()
            now = win32.foreground()
            title = win32.describe(now).title if now and not win32.is_own(now) else ""
            if title and (now != before or page and title != there.get(now, title) or took > 1 and called in title.lower()):
                self.opened.arrived([win32.describe(now)], now)  # it can be in front before it is listed
                self.opened.brought(now)
                return f"opened {label[:80]}"
            if took > 1.5:  # a slow start can leave the new window behind the others
                shown = win32.list_windows()
                # A browser that is open already shows a page in a new tab, but Windows may leave it behind what is in front
                tab = next((x for x in shown if "://" in target and x.hwnd != before and x.process.lower() in BROWSERS
                            and there.get(x.hwnd, x.title) != x.title), None)
                if tab and win32.activate(tab.hwnd):
                    self.opened.brought(tab.hwnd)
                    return f"opened {label[:80]}"
                behind = [x for x in shown if x.hwnd not in there] or [x for x in shown if called in x.title.lower()]
                if behind and win32.activate(behind[0].hwnd):
                    self.opened.arrived(shown, behind[0].hwnd)
                    self.opened.brought(behind[0].hwnd)
                    return f"opened {label[:80]}"
            time.sleep(0.05)
        return f"asked Windows to open {label[:80]}, but its window has not appeared yet. Look again before going on"

    def _do_switch(self, a, obs) -> str:
        if not 1 <= a["window"] <= len(obs.windows):
            raise ActionFailed("no such window number")
        win = obs.windows[a["window"] - 1]
        if not win32.activate(win.hwnd):
            raise ActionFailed(f"Windows would not bring “{win.title}” forward; click it on the taskbar")
        self.opened.brought(win.hwnd)
        return f"switched to “{win.title}”"

    def _do_close(self, a, obs) -> str:
        if a.get("opened") is True:
            return self._close_ours()
        win = obs.window
        if a.get("window") is not None:
            if type(a["window"]) is not int or not 1 <= a["window"] <= len(obs.windows):
                raise ActionFailed("no such window number")
            win = obs.windows[a["window"] - 1]
        if win.cls in ("Progman", "WorkerW", "Shell_TrayWnd") or not win.hwnd or win32.is_own(win.hwnd):
            raise ActionFailed("no window is open there")
        now = win32.describe(win.hwnd)
        if not now.pid or now.pid != win.pid:
            return f"closed “{win.title}”"  # it has gone by itself
        if not win32.responds(win.hwnd):
            raise ActionFailed(f"“{win.title}” is not responding. Forcing it to close could lose unsaved work, so tell the user")
        self._reach(win.hwnd)
        if now.process.lower() in BROWSERS and not self.may_close and self._doubt(f"closing {win.hwnd}"):
            raise ActionFailed("web pages stay open, so that the user can look at them or go on there. Leave it, and carry on. "
                               "Only if they asked for it to be closed, do it again")
        if self.opened.whose(now) != NOW and not self.may_close:
            self._ask(safety.Ask(f"Close “{now.title}”, which Flugs didn't open for this"))
        how = win32.close(win.hwnd, check=self.check)
        if how == "closed":
            return f"closed “{win.title}”"
        return f"asked “{win.title}” to close, but it is still open" + (
            " because it is asking something. Look and answer it" if how == "asking" else
            ". It may be asking about unsaved work. Look before going on")

    def _close_ours(self) -> str:
        """Everything we opened, in this task or before. The person asked for exactly this."""
        closed, left = [], []
        for win in self.opened.still(win32.list_windows()):
            self.check()
            done = win32.responds(win.hwnd) and win32.close(win.hwnd, check=self.check) == "closed"
            (closed if done else left).append(f"“{win.title[:60]}”")
        said = "closed " + ", ".join(closed) if closed else "" if left else "nothing that I opened is still open"
        return said + ("; " if closed and left else "") + (
            ", ".join(left) + (" is" if len(left) == 1 else " are") + " still open and may be asking about unsaved work" if left else "")

    def _do_place(self, a, obs) -> str:
        if a["where"] not in win32.PLACES and not (a["where"] == "" and a.get("screen") is not None):
            raise ActionFailed("where must be one of " + ", ".join(sorted(win32.PLACES)))
        win, screen = obs.window, None
        if a.get("screen") is not None:
            if type(a["screen"]) is not int or not 1 <= a["screen"] <= len(obs.monitors):
                raise ActionFailed("only one screen is connected" if len(obs.monitors) < 2 else f"there are only {len(obs.monitors)} screens")
            screen = obs.monitors[a["screen"] - 1]
        if a.get("window") is not None:
            if type(a["window"]) is not int or not 1 <= a["window"] <= len(obs.windows):
                raise ActionFailed("no such window number")
            win = obs.windows[a["window"] - 1]
        if win.cls in ("Progman", "WorkerW", "Shell_TrayWnd") or not win.hwnd:
            raise ActionFailed("no window is open there")
        if not win32.responds(win.hwnd):
            raise ActionFailed(f"“{win.title}” is not responding, so it can't be moved now")
        if not (win32.place(win.hwnd, a["where"], screen) if screen else win32.place(win.hwnd, a["where"])):
            raise ActionFailed(f"Windows would not move “{win.title}”")
        done = {"minimize": "minimised", "maximize": "maximised", "restore": "restored", "": "moved"}.get(a["where"])
        which = f" {'to' if not a['where'] else 'on'} screen {a['screen']}" if screen else ""
        if done:
            return f"{done} “{win.title}”{which}"
        return f"put “{win.title}” on the {a['where'].replace('-', ' ')} {'quarter' if '-' in a['where'] else 'half'} of {which[4:] or 'the screen'}"

    def _do_wait(self, a, obs) -> str:
        end = time.monotonic() + max(0, min(20, float(a["seconds"])))
        while time.monotonic() < end:
            self.check()
            time.sleep(0.05)
        return "waited"
