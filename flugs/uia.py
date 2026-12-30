"""Reads the names and positions of on-screen controls through Windows UI Automation.

All UI Automation calls run on one worker thread with a time limit, because a frozen
app would otherwise freeze the agent too.
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import ctypes
import re
import sys
import threading
import time
from collections import Counter
from ctypes import wintypes as w
from dataclasses import dataclass, replace

from PIL import Image, ImageChops

from . import icons, toolbars, win32

NAME, TYPE, RECT, ENABLED, FOCUS, PASSWORD, VALUE, OFFSCREEN = (
    30005, 30003, 30001, 30010, 30008, 30019, 30045, 30022)
TOGGLED, SELECTED = 30086, 30079
HAS_TEXT, TEXT_PATTERN = 30040, 10014
EDITS_TEXT, ARIA, WRITING = 30149, 30102, "being written in"
CHOSEN = {"radio", "tab", "listitem", "treeitem"}  # kinds of which one or more can be the selected one
TYPES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link",
    50007: "listitem", 50011: "menuitem", 50013: "radio", 50015: "slider", 50016: "spinner",
    50019: "tab", 50024: "treeitem", 50029: "cell", 50030: "document", 50031: "splitbutton",
    50020: "text", 50006: "image",
}
HELP, INNER_ID, CLASS, DESCRIPTION = 30013, 30011, 30012, 30094
FEW = 14  # named things in a window, below which its picture is searched for buttons that Windows isn't told about
NAMELESS = 30  # buttons without a name that are listed, those beside a text box first
PICTURE, PICTURES = (100, 60), 10  # smaller pictures are icons, and nobody asks for those
PRESSABLE = {"button", "splitbutton", "menuitem", "link"}
BARE = PRESSABLE | {"image", "other", "checkbox", "tab", "listitem"}  # what an icon button can call itself
LIMIT = 150
CURIOUS = 0.04  # seconds: reading a window costs less than this, or it is only read when that is needed
CALM = 0.3  # seconds something must look the same before a list of its controls is worth keeping
SHEET_CELL = re.compile(r"[A-Z]{1,3}\d+")
GRID = re.compile(r"[A-Z]{1,3}\d*|\d+")  # Excel's names for cells, columns and rows
HEAVY = {"excel.exe", "winword.exe", "powerpnt.exe", "outlook.exe"}  # slow to read, so done in parts
SCROLL_WAIT, GLIDE = 0.75, 0.3  # longest wait after a scroll; an update before GLIDE is only the start of it
REST = 60.0  # seconds before a page that couldn't be read to its end is tried again
HUGE = 0.35  # seconds; a web page that takes longer than this to read is read in part from then on
OUTER, CROWD, TOO_FEW = 5, 40, 12  # for such pages: layers always opened, unless this many share one; too few to believe
STARTING = 1.5  # seconds a large program gets to say what it shows. While it starts or calculates it takes many; the next look waits longer
BLANK = 0.4  # seconds without a page before a browser window is taken to have come up blank
PAGE_WAIT = 1.0  # seconds a browser gets to list what is on a page for the first time
TURN = 10.0  # seconds one question may keep the reader from all others. None is given as long
SHELL = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}  # the taskbar and the desktop


@dataclass(frozen=True)
class Element:
    id: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    enabled: bool = True
    focused: bool = False
    password: bool = False
    value: str = ""
    near: str = ""  # what else is in its row, for controls that share a name
    guess: str = ""  # what a control without a name seems to be for, going by its icon
    state: str = ""  # "on" or "off" for a tick box or switch, "selected" for the chosen one of several
    text: str = ""  # what is in a box that holds more than a line, as it is written there
    made: bool = False  # a plain box that can be clicked; its name is the words that are in it

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


BRIEF, MOST = 80, 2500  # letters of a box's content that its own line shows, and that are shown apart at most
ADDRESS = re.compile(r"[\w.+-]+:\S*$")


def tidy(value: str) -> str:
    """What is in a box, on one line. An open last line stays visible: it tells that Enter did not send the text."""
    text = " ".join(value.split())
    return text + "\n" if text and value.rstrip(" ").endswith(("\n", "\r")) else text


_kept_valid: list = []


LONGEST = 200_000  # letters of one page


def plain(text: str) -> str:
    """The words of a page without the marks for pictures and the empty lines."""
    lines = (re.sub(r"[ \t\xa0]+", " ", re.sub(r"[\ufffc\u200b\ufeff]", "", x)).strip() for x in re.split(r"[\r\n\v\f]+", text or ""))
    return "\n".join(x for x in lines if x)


SHOWS = {50036: "table", 50028: "table", 50006: "picture"}
ROLE, SAID_TYPE, HEADING = 30101, 30004, 30173


@dataclass
class Part:
    """Something on a page, in the order it is read: words, a table, a picture, or a figure that holds one of them."""
    kind: str
    name: str
    rect: tuple
    heading: int = 0  # 1 for a main heading, 2 below that
    el: object = None


def is_figure(p: Part) -> bool:
    wide, high = p.rect[2] - p.rect[0], p.rect[3] - p.rect[1]
    return p.kind != "text" and wide >= PICTURE[0] and high >= (30 if p.kind == "table" else PICTURE[1])


def within(a: tuple, b: tuple) -> tuple:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def overlaps(a: tuple, b: tuple) -> bool:
    x = within(a, b)
    return x[0] < x[2] and x[1] < x[3]


def belongs(parts: list[Part], words: str) -> tuple[Part, str] | None:
    """The table or picture that these words name, caption or lead to, and the words as they stand there."""
    plain = lambda t: " ".join(re.findall(r"[^\W_]+", t.casefold()))  # noqa: E731
    want = plain(words)
    if not want:
        return None
    holds = lambda a, b: a.rect[0] - 2 <= b.rect[0] and a.rect[1] - 2 <= b.rect[1] and a.rect[2] + 2 >= b.rect[2] and a.rect[3] + 2 >= b.rect[3]  # noqa: E731
    figures = [(i, p) for i, p in enumerate(parts) if is_figure(p)]

    def inner(p: Part, caption: Part | None = None) -> Part:
        """A figure also holds its caption, which a report writes afresh. Browsers don't tell of pictures that nobody has described."""
        own = [q for _, q in figures if q is not p and q.kind != "figure" and holds(p, q)] if p.kind == "figure" else []
        if len(own) == 1:
            return own[0]
        if p.kind != "figure" or own or caption is None:
            return p
        (l, t, r, b), (_, top, _, bottom) = p.rect, caption.rect
        cut = (l, t, r, top) if top + bottom > t + b else (l, bottom, r, b)
        return replace(p, rect=cut) if cut[3] - cut[1] >= PICTURE[1] else p

    said = [plain(p.name) for p in parts]
    asked = set(want.split())
    hits = [i for i, t in enumerate(said) if f" {want} " in f" {t} "] or \
        [i for i, t in enumerate(said) if len(asked & set(t.split())) >= max(2, 0.7 * len(asked))]  # not quite the words on the page
    if not hits:  # words in several pieces, such as a caption with a part in bold
        run = [(i, t) for i, t in enumerate(said) if t and parts[i].kind == "text"]
        for n in range(len(run)):
            joined = ""
            for _, t in run[n:n + 8]:
                joined = f"{joined} {t}".strip()
            if f"{joined} ".startswith(f"{want} "):
                hits.append(run[n][0])
    ranked = []
    for i in hits:
        p, first = parts[i], not f"{said[i]} ".startswith(f"{want} ")
        if is_figure(p):
            ranked.append((0, first, 0, i, inner(p)))
            continue
        if p.kind != "text":
            continue
        around = [q for _, q in figures if holds(q, p)]
        if around:
            q = min(around, key=lambda q: (q.rect[2] - q.rect[0]) * (q.rect[3] - q.rect[1]))
            ranked.append((1 if q.kind == "figure" else 4, first, 0, i, inner(q, p)))
            continue
        gap = lambda q: max(q.rect[1] - p.rect[3], p.rect[1] - q.rect[3], 0)  # noqa: E731
        near = [q for q in (next((q for j, q in reversed(figures) if j < i), None), next((q for j, q in figures if j > i), None)) if q]
        if p.heading:  # what comes below it, before the next one like it
            end = next((j for j in range(i + 1, len(parts)) if 0 < parts[j].heading <= p.heading), len(parts))
            near = [q for j, q in figures if i < j < end][:1]
        else:
            near = [q for q in near if gap(q) < 250]
            if said[i].startswith("table"):
                near = [q for q in near if inner(q).kind == "table"] or near
            elif said[i].startswith("fig"):
                near = [q for q in near if inner(q).kind != "table"]
        if near:
            q = min(near, key=gap)
            ranked.append((2 if gap(q) < 60 and not p.heading and not first else 3 if p.heading else 5, first, gap(q), i, inner(q)))
    if not ranked:
        return None
    best = min(ranked, key=lambda r: r[:4])
    return best[4], parts[best[3]].name


def named(parts: list[Part]) -> list[str]:
    """The tables and pictures there are, by their own words or else by the last ones before them."""
    out, last = [], ""
    for p in parts:
        if is_figure(p) and p.kind != "figure":
            out.append(p.name[:70] or f"{p.kind} after “{last[:50]}”")
        elif p.kind == "text" and p.name:
            last = p.name
    return list(dict.fromkeys(out))[:12]


def keep_windows_objects_valid() -> None:
    """Windows drops the machinery behind these objects when the last thread that uses them ends. An object that is
    cleared away after that would crash the app, so the machinery is kept until the app closes."""
    if not _kept_valid:
        cookie = ctypes.c_void_p()
        try:
            ctypes.OleDLL("ole32").CoIncrementMTAUsage(ctypes.byref(cookie))
        except OSError:
            pass
        _kept_valid.append(cookie)


class _Session:
    """Lives on the worker thread only."""

    def __init__(self) -> None:
        sys.coinit_flags = 0  # multithreaded, set before comtypes is first imported
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as lib

        self.lib = lib
        try:
            self.auto = comtypes.client.CreateObject(lib.CUIAutomation8, interface=lib.IUIAutomation2)
            self.auto.ConnectionTimeout = 1000
            self.auto.TransactionTimeout = 2500
        except Exception:
            self.auto = comtypes.client.CreateObject(lib.CUIAutomation, interface=lib.IUIAutomation)
        self.cache = self.auto.CreateCacheRequest()
        for prop in (NAME, TYPE, RECT, ENABLED, FOCUS, PASSWORD, VALUE, TOGGLED, SELECTED):
            self.cache.AddProperty(prop)
        self.pressable = self.cache.Clone()  # and whether it can be pressed
        self.pressable.AddProperty(30031)
        kinds = None
        for type_id in TYPES:
            cond = self.auto.CreatePropertyCondition(TYPE, type_id)
            kinds = cond if kinds is None else self.auto.CreateOrCondition(kinds, cond)
        clickable = self.auto.CreateAndCondition(  # web pages and newer programs also make buttons out of plain boxes
            self.auto.CreateOrCondition(self.auto.CreatePropertyCondition(TYPE, 50026), self.auto.CreatePropertyCondition(TYPE, 50025)),
            self.auto.CreateAndCondition(self.auto.CreatePropertyCondition(30031, True), self.auto.CreatePropertyCondition(NAME, "")))
        self.cond = self.auto.CreateAndCondition(
            self.auto.CreatePropertyCondition(OFFSCREEN, False), self.auto.CreateOrCondition(kinds, clickable))
        empty_cell = self.auto.CreateAndCondition(
            self.auto.CreatePropertyCondition(TYPE, 50029), self.auto.CreatePropertyCondition(VALUE, ""))
        self.filled = self.auto.CreateAndCondition(self.cond, self.auto.CreateNotCondition(empty_cell))
        self.walker = self.auto.ControlViewWalker
        self.shown = self.auto.CreatePropertyCondition(OFFSCREEN, False)
        self.boxes = self.shown
        for kind in (50026, 50025, 50033):  # group, custom, pane
            self.boxes = self.auto.CreateOrCondition(self.boxes, self.auto.CreatePropertyCondition(TYPE, kind))
        self.woken: set[int] = set()  # Firefox windows that have been asked to list their controls
        self.tracked: dict[int, object] = {}  # controls that something on the screen is pointing at
        self.shown_figure, self.cut = None, (0, 0)  # what is being captured, and how much of its top and bottom isn't wanted
        self.huge: set[tuple[int, str]] = set()  # windows showing a site whose pages are slow to read
        self.stuck: dict[tuple[int, str], float] = {}  # pages that never came to an end, and until when they aren't read whole again

    def read(self, el, index: int = 0) -> Element:
        r = el.CachedBoundingRectangle
        password = bool(el.CachedIsPassword)
        value = "" if password else el.GetCachedPropertyValue(VALUE)
        kind = TYPES.get(el.CachedControlType, "other")
        name = " ".join(win32.whole(el.CachedName).split())
        if not name and kind in BARE and is_icon((r.left, r.top, r.right, r.bottom)):
            name = self.clue(el)
        value = value if isinstance(value, str) else ""
        return Element(index, kind, name, (r.left, r.top, r.right, r.bottom),
                       bool(el.CachedIsEnabled), bool(el.CachedHasKeyboardFocus), password,
                       tidy(value), state=self.state(el, kind), text=self.written(el, value) if kind in ("edit", "document") else "")

    @staticmethod
    def _is_chromium(el) -> bool:
        """Asked which lines of a long text are in view, Chrome, Edge and programs made with them can hang for seconds, and then
        answer nothing else either. One such box made every step take ten seconds."""
        try:
            return el.CurrentFrameworkId == "Chrome"
        except Exception:
            return True

    def written(self, el, value: str) -> str:
        """The content of a note or a longer message, line by line: whole if it is short, and otherwise the part in view."""
        if len(value) <= BRIEF and not re.search(r"[\r\n]", value.strip()) or ADDRESS.match(value):
            return ""
        if len(value) > MOST and not self._is_chromium(el):
            try:
                seen = el.GetCurrentPattern(TEXT_PATTERN).QueryInterface(self.lib.IUIAutomationTextPattern).GetVisibleRanges()
                value = "".join(seen.GetElement(j).GetText(MOST) for j in range(min(seen.Length, 200))) or value
            except Exception:
                pass  # it can't tell what is in view, so the beginning has to do
        return "\n".join(x.rstrip() for x in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip("\n")[:MOST]

    @staticmethod
    def clue(el) -> str:
        """What else the program says about an icon button that has no name. About 0.1 ms each."""
        def said(prop) -> str:
            try:
                return " ".join(str(el.GetCurrentPropertyValue(prop) or "").split())
            except Exception:
                return ""
        for prop in (HELP, DESCRIPTION):
            if 1 < len(text := said(prop)) <= 60:
                return text
        return icons.words(said(INNER_ID)) or icons.from_classes(said(CLASS))

    @staticmethod
    def state(el, kind: str) -> str:
        if kind == "checkbox":
            return {0: "off", 1: "on", 2: "partly on"}.get(el.GetCachedPropertyValue(TOGGLED), "")
        if kind == "button":  # such as Bold, or a switch; most buttons are neither
            return {0: "off", 1: "on"}.get(el.GetCachedPropertyValue(TOGGLED), "")  # 2 also stands for “not a switch”
        return "selected" if kind in CHOSEN and el.GetCachedPropertyValue(SELECTED) is True else ""

    def whole(self, hwnd: int, wait: float = 2.5) -> str:
        """All the words in a window, also those that have to be scrolled to: a web page, a PDF, an email, a note.
        Browsers put a page together for this only once asked, so an empty one gets a moment."""
        self.wake(hwnd)
        kinds = self.auto.CreateOrCondition(self.auto.CreatePropertyCondition(TYPE, 50030), self.auto.CreatePropertyCondition(TYPE, 50004))
        cond = self.auto.CreateAndCondition(kinds, self.auto.CreatePropertyCondition(PASSWORD, False))
        end, best = time.monotonic() + wait, ""
        while True:
            try:
                found = self.auto.ElementFromHandle(hwnd).FindAllBuildCache(7, cond, self.cache)
                items = [found.GetElement(i) for i in range(min(found.Length, 60))]
            except Exception:
                items = []
            sized = []
            for el in items:
                try:
                    r = el.CachedBoundingRectangle
                    sized.append(((r.right - r.left) * (r.bottom - r.top), el.CachedControlType == 50030, el))
                except Exception:
                    continue
            pages = [x for x in sized if x[1]] or sized
            most, out = max((x[0] for x in pages), default=0), []
            for area, _, el in sorted(pages, key=lambda x: -x[0]):
                if area < most * 0.15:  # a notice beside the page
                    break
                try:
                    said = el.GetCurrentPattern(TEXT_PATTERN).QueryInterface(self.lib.IUIAutomationTextPattern).DocumentRange.GetText(LONGEST)
                except Exception:
                    continue
                said = plain(said)
                if said and not any(said in x or said[:200] in x for x in out):  # a page inside the page comes with it
                    out.append(said)
            now = "\n\n".join(out)
            left, top, right, bottom = win32.window_rect(hwnd)
            if now and len(now) <= len(best) * 1.02 and most > 0.2 * (right - left) * (bottom - top):  # the page itself, not a notice over it
                return best  # nothing more is coming
            best = max(best, now, key=len)
            if time.monotonic() > end:
                return best
            time.sleep(0.12)

    def wake(self, hwnd: int) -> None:
        """Firefox and Thunderbird list nothing but their title bar until something asks the way screen readers used to."""
        if hwnd in self.woken or win32.class_name(hwnd) != "MozillaWindowClass":
            return
        self.woken.add(hwnd)
        import comtypes

        found = ctypes.POINTER(comtypes.IUnknown)()
        accessible = comtypes.GUID("{618736E0-3C3D-11CF-810C-00AA00389B71}")
        try:
            ctypes.oledll.oleacc.AccessibleObjectFromWindow(
                w.HWND(hwnd), ctypes.c_ulong(0xFFFFFFFC), ctypes.byref(accessible), ctypes.byref(found))
        except OSError:
            return
        page = self.auto.CreatePropertyCondition(TYPE, 50030)
        end = time.monotonic() + 1.5
        while time.monotonic() < end:  # it answers at once and fills in the list a moment later
            try:
                if self.auto.ElementFromHandle(hwnd).FindFirst(4, page):
                    return
            except Exception:
                pass
            time.sleep(0.05)

    def elements(self, hwnd: int, tries: int = 1, sheet: bool = False) -> list[Element]:
        """Every control in one window, or one part of a window. For a `sheet`, without its empty cells."""
        self.wake(hwnd)
        site = page_site(win32.describe(hwnd).title) if win32.is_browser(hwnd) else ""
        if site and (hwnd, site) in self.huge and (out := self.in_view(hwnd)):
            return out
        if time.monotonic() < self.stuck.get((hwnd, win32.describe(hwnd).title), 0):
            return []  # all of it takes too long, and the part in view says too little. There is the picture
        begun = time.monotonic()
        for _ in range(tries):  # the first contact with a newly opened app can time out or come back empty
            try:
                found = self.auto.ElementFromHandle(hwnd).FindAllBuildCache(
                    7, self.filled if sheet else self.cond, self.cache)
                items = [found.GetElement(i) for i in range(min(found.Length, 1500))]
            except Exception:
                items = []
            if items:
                break
        out = []
        for item in items:
            try:
                out.append(self.read(item))
            except Exception:
                continue
        if site and win32.class_name(hwnd).startswith("Chrome_") and any(e.kind == "document" for e in out) and time.monotonic() - begun > HUGE:
            self.huge.add((hwnd, site))
        return self.terminal(hwnd, out) if win32.is_terminal(win32.class_name(hwnd)) else out

    def terminal(self, hwnd: int, out: list[Element]) -> list[Element]:
        """What a terminal shows, letter by letter, as the value of its text area. In a picture 0 and O, or 1 and l, look the same."""
        try:
            found = self.auto.ElementFromHandle(hwnd).FindAll(4, self.auto.CreatePropertyCondition(HAS_TEXT, True))
            def size(el) -> int:
                r = el.CurrentBoundingRectangle
                return 0 if el.CurrentIsOffscreen and found.Length > 1 else (r.right - r.left) * (r.bottom - r.top)  # 0: another tab

            # Windows Terminal has text in its tabs too, so take the largest. The rest are only tried if that one can't be read.
            for el in sorted((found.GetElement(i) for i in range(found.Length)), key=size, reverse=True):
                if not size(el):
                    continue
                seen = el.GetCurrentPattern(TEXT_PATTERN).QueryInterface(self.lib.IUIAutomationTextPattern).GetVisibleRanges()
                lines = "".join(seen.GetElement(j).GetText(20000) for j in range(seen.Length)).replace("\r\n", "\n").replace("\r", "\n").split("\n")
                text = "\n".join(x.rstrip() for x in lines).strip("\n")
                r = el.CurrentBoundingRectangle
                place = (r.left, r.top, r.right, r.bottom)
                area = Element(0, "document", "Terminal", place, focused=bool(el.CurrentHasKeyboardFocus), value=text)
                return [e for e in out if e.rect != place or e.kind not in ("document", "text", "other")] + [area]
        except Exception:
            pass
        return out

    def in_view(self, hwnd: int) -> list[Element]:
        """Like `elements`, but skips the parts of the page that are out of view. On a long article that is
        several times quicker. It can miss a thing or two, so ordinary pages aren't read this way.

        A page's outermost boxes are always opened: browsers can place them out of view when what they hold
        isn't. Returns nothing if it found so little that it can't be trusted."""
        out, end, inside = [], time.monotonic() + 2.5, 0
        try:
            waiting = [(self.auto.ElementFromHandleBuildCache(hwnd, self.pressable), 0, False)]
        except Exception:
            return []
        while waiting and len(out) < 1500 and time.monotonic() < end:
            el, outer, page = waiting.pop()
            try:
                e = self.read(el)
                if e.kind != "other" or not e.name and el.GetCachedPropertyValue(30031) is True:
                    out.append(e)
                    inside += page and e.kind != "other"
                if e.kind == "text":
                    continue
                if e.kind == "document":
                    outer, page = OUTER, True
                kids = el.FindAllBuildCache(2, self.boxes if outer else self.shown, self.pressable)
                if outer and kids.Length > CROWD:  # the content itself, not boxes around it
                    outer, kids = 0, el.FindAllBuildCache(2, self.shown, self.pressable)
                waiting += [(kids.GetElement(i), max(0, outer - 1), page) for i in reversed(range(kids.Length))]
            except Exception:
                continue
        return out if inside >= TOO_FEW else []

    def chain(self, el) -> list[Element]:
        """The element and its nearest parents, so text inside a button is seen as the button."""
        out = []
        for _ in range(4):
            if not el:
                break
            e = self.read(el)
            out.append(e)
            if e.kind in PRESSABLE:
                break
            el = self.walker.GetParentElementBuildCache(el, self.cache)
        return out

    def at(self, x: int, y: int) -> list[Element]:
        point = w.POINT(x, y)
        return self.chain(self.auto.ElementFromPointBuildCache(point, self.cache))

    def presser(self, x: int, y: int, want: Element):
        """The way to press the control here without the mouse, or None if it hasn't one."""
        el = self.auto.ElementFromPointBuildCache(w.POINT(x, y), self.cache)
        for _ in range(4):
            if not el:
                return None
            e = self.read(el)
            if (e.kind, e.name) == (want.kind, want.name):
                pattern = el.GetCurrentPattern(10000) if e.enabled else None
                return pattern.QueryInterface(self.lib.IUIAutomationInvokePattern) if pattern else None
            el = self.walker.GetParentElementBuildCache(el, self.cache)
        return None

    def scrolling(self, hwnd: int, percent: float | None = None) -> float | None:
        """How far down the biggest scrolling part of a window is, after going to `percent` if given. None if nothing scrolls."""
        found = self.auto.ElementFromHandle(hwnd).FindAll(7, self.auto.CreatePropertyCondition(30058, True))
        best, size = None, 0
        for i in range(min(found.Length, 40)):
            r = found.GetElement(i).CurrentBoundingRectangle
            if (area := (r.right - r.left) * (r.bottom - r.top)) > size:
                best, size = found.GetElement(i), area
        pattern = best and best.GetCurrentPattern(10004)
        if not pattern:
            return None
        pattern = pattern.QueryInterface(self.lib.IUIAutomationScrollPattern)
        if percent is not None:
            pattern.SetScrollPercent(-1, percent)
        return pattern.CurrentVerticalScrollPercent

    def focus(self, hwnd: int, want: Element) -> bool:
        """Put the cursor in a text box, even one that something lies over."""
        named = self.auto.CreatePropertyCondition(NAME, want.name)
        found = self.auto.ElementFromHandle(hwnd).FindAllBuildCache(4, named, self.cache)
        for i in range(min(found.Length, 50)):
            el = found.GetElement(i)
            e = self.read(el)
            if (e.kind, e.rect) == (want.kind, want.rect) and e.enabled and not e.password:
                el.SetFocus()
                return True
        return False

    def reveal(self, hwnd: int, text: str) -> tuple[str, int] | None:
        """Bring something into view by the words on it, however far down it is: what it says, and how many
        others matched. None if nothing here has those words or can be scrolled to."""
        has = self.auto.CreatePropertyConditionEx(NAME, text, 3)  # anywhere in the name, capitals or not
        found = self.auto.ElementFromHandle(hwnd).FindAllBuildCache(4, has, self.cache)
        left, top, right, bottom = win32.window_rect(hwnd)
        choices = []
        for i in range(min(found.Length, 300)):
            try:
                el = found.GetElement(i)
                e = self.read(el)
            except Exception:
                continue
            if e.kind not in ("document", "tab", "other") and not (e.kind == "edit" and e.name.lower().startswith("address")):
                (x, y), size = e.center, e.rect[2] - e.rect[0]
                if size > 0:  # what can be seen already isn't what they're looking for, unless there is nothing else
                    seen = left <= x < right and top <= y < bottom
                    choices.append((e.name.lower() != text.lower(), seen, e.kind not in PRESSABLE, len(e.name), i, el, e))
        choices.sort(key=lambda c: c[:5])
        for *_, el, e in choices[:5]:
            holder = el
            for _ in range(3):  # the words themselves can't always be scrolled to, but what holds them can
                pattern = holder.GetCurrentPattern(10017)
                if pattern:
                    break
                holder = self.walker.GetParentElement(holder)
                if not holder:
                    break
            if not holder or not pattern:
                continue
            pattern.QueryInterface(self.lib.IUIAutomationScrollItemPattern).ScrollIntoView()
            last, end = None, time.monotonic() + 0.8
            while time.monotonic() < end:  # until it has stopped moving
                r = el.CurrentBoundingRectangle
                now = (r.left, r.top, r.right, r.bottom)
                x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
                if now == last and r.right > r.left and left <= x < right and top <= y < bottom:
                    return e.name, len(choices) - 1
                last = now
                time.sleep(0.04)
        return None

    def figure(self, hwnd: int, words: str) -> tuple[str, str] | list[str]:
        """The table or picture on a page that some words belong to: what it is, and the words. Or else what there is."""
        cache = self.auto.CreateCacheRequest()
        for prop in (NAME, TYPE, RECT, HEADING):
            cache.AddProperty(prop)
        cond = self.auto.CreateOrCondition(self.auto.CreatePropertyCondition(ROLE, "figure"), self.auto.CreatePropertyCondition(SAID_TYPE, "figure"))
        for kind in (50020, *SHOWS):
            cond = self.auto.CreateOrCondition(cond, self.auto.CreatePropertyCondition(TYPE, kind))
        found = self.auto.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, cache)
        parts = []
        for i in range(min(found.Length, 6000)):
            try:
                el = found.GetElement(i)
                r, kind = el.CachedBoundingRectangle, el.CachedControlType
                level = el.GetCachedPropertyValue(HEADING) or 0
                parts.append(Part(SHOWS.get(kind, "text" if kind == 50020 else "figure"), " ".join((el.CachedName or "").split()), (r.left, r.top, r.right, r.bottom),
                                  level - 80050 if isinstance(level, int) and 80051 <= level <= 80059 else 0, el))
            except Exception:
                continue
        self.shown_figure = None
        if not (hit := belongs(parts, words)):
            return named(parts)
        own = hit[0].el.CachedBoundingRectangle
        self.shown_figure, self.cut = hit[0].el, (hit[0].rect[1] - own.top, own.bottom - hit[0].rect[3])
        return hit[0].kind, hit[1][:100]

    def figure_at(self, hwnd: int, row: float | None) -> tuple[tuple, tuple]:
        """Scrolls until this row of the figure is in the middle, or all of it, if row is None. Where the figure is then, and what part of the screen shows the page."""
        el = self.shown_figure
        box = lambda e: (lambda r: (r.left, r.top, r.right, r.bottom))(e.CurrentBoundingRectangle)  # noqa: E731
        whole = lambda: (lambda b: (b[0], b[1] + self.cut[0], b[2], b[3] - self.cut[1]))(box(el))  # noqa: E731  without its caption
        outer, holder, scroll = win32.window_rect(hwnd), el, None
        for _ in range(60):
            holder = self.auto.RawViewWalker.GetParentElement(holder)
            if not holder:
                break
            if pattern := holder.GetCurrentPattern(10004):
                pattern = pattern.QueryInterface(self.lib.IUIAutomationScrollPattern)
                if pattern.CurrentVerticallyScrollable:
                    scroll = pattern
                    break
        view = within(box(holder), outer) if scroll else outer

        def settled() -> tuple:
            last, end = None, time.monotonic() + 1.2
            while (now := whole()) != last and time.monotonic() < end:
                last = now
                time.sleep(0.09)
            return now
        now = whole()
        for _ in range(2):  # the second time in case more of the page has loaded
            if not scroll:
                break
            middle = now[1] + ((now[3] - now[1]) / 2 if row is None else row)
            high, part = view[3] - view[1], scroll.CurrentVerticalViewSize
            hidden = high * 100 / max(part, 0.01) - high
            off = middle - (view[1] + view[3]) / 2
            if hidden < 1 or abs(off) < 3:
                break
            to = min(100.0, max(0.0, scroll.CurrentVerticalScrollPercent + off * 100 / hidden))
            if abs(to - scroll.CurrentVerticalScrollPercent) * hidden / 100 < 1:
                break
            scroll.SetScrollPercent(-1, to)
            now = settled()
        if row is None and not overlaps(now, view) and (pattern := el.GetCurrentPattern(10017)):
            pattern.QueryInterface(self.lib.IUIAutomationScrollItemPattern).ScrollIntoView()  # it is in a part that scrolls by itself
            now = settled()
        return now, view

    def furthest(self, hwnd: int) -> tuple[int, str] | None:
        """Bring the last thing on a web page into view, which makes feeds load more. How much there is now and what
        that last thing says, or None if there is no page. Uses no mouse wheel, which would zoom a map."""
        window = self.auto.ElementFromHandle(hwnd)
        pages = window.FindAllBuildCache(4, self.auto.CreatePropertyCondition(TYPE, 50030), self.cache)
        best, size = None, 0
        for i in range(min(pages.Length, 20)):
            r = pages.GetElement(i).CachedBoundingRectangle
            if (r.right - r.left) * (r.bottom - r.top) > size:
                best, size = pages.GetElement(i), (r.right - r.left) * (r.bottom - r.top)
        if best is None:
            return None
        named = self.auto.CreateNotCondition(self.auto.CreatePropertyCondition(NAME, ""))
        inside = best.FindAllBuildCache(4, named, self.cache)
        if not inside.Length:
            return None
        for i in range(inside.Length - 1, max(inside.Length - 12, -1), -1):
            el = inside.GetElement(i)
            pattern = el.GetCurrentPattern(10017)
            if pattern:
                pattern.QueryInterface(self.lib.IUIAutomationScrollItemPattern).ScrollIntoView()
                return inside.Length, el.CachedName or ""
        return None

    def track(self, key: int, hwnd: int, kind: str, name: str, near: tuple) -> tuple[tuple | None, bool]:
        """Where one control is now and whether it can be seen. (None, False) if it isn't there any more."""
        def where(el) -> tuple[tuple, bool]:
            r = el.CurrentBoundingRectangle
            return (r.left, r.top, r.right, r.bottom), r.right > r.left and r.bottom > r.top and not el.CurrentIsOffscreen

        if known := self.tracked.get(key):
            el, called = known
            try:
                if el.CurrentName == called:
                    return where(el)
            except Exception:
                pass
            del self.tracked[key]
        if len(self.tracked) > 60:
            self.tracked.clear()
        self.wake(hwnd)
        window, best = self.auto.ElementFromHandle(hwnd), None
        for cond in (self.auto.CreatePropertyCondition(NAME, name), self.cond):  # what we call it isn't always its exact name
            found = window.FindAllBuildCache(7, cond, self.cache)
            for i in range(min(found.Length, 1500)):
                e = self.read(found.GetElement(i))
                if (e.kind, e.name) == (kind, name) and (best is None or far(e.rect, near) < far(best[1], near)):
                    best = found.GetElement(i), e.rect
            if best:
                break
        else:
            return None, False
        self.tracked[key] = best[0], best[0].CurrentName
        return where(best[0])

    def focused(self) -> list[Element]:
        el = self.auto.GetFocusedElementBuildCache(self.cache)
        found = self.chain(el)
        # The page of a document or slide being edited on the web calls itself a group. That its text can be edited is all that tells.
        if found and found[0].kind == "other" and el.GetCurrentPropertyValue(EDITS_TEXT) and "multiline=true" in str(el.GetCurrentPropertyValue(ARIA)):
            found[0] = replace(found[0], state=WRITING)
        return found


def far(a: tuple, b: tuple) -> int:
    return sum(abs(x - y) for x, y in zip(a, b))


def page_site(title: str) -> str:
    """The part of a browser's title that stays the same from page to page: “Wikipedia - Microsoft Edge”."""
    parts = re.split(r" [-—–] ", title)
    return " - ".join(parts[1:]) if len(parts) > 2 and parts[1] != "Personal" else title


def choose(found: list[Element], bounds, include_text: bool, limit: int = LIMIT) -> list[Element]:
    """What the model gets to see, numbered: only what is in view, and not so much that it drowns."""
    left, top, right, bottom = bounds
    seen, controls, cells, texts, pictures, bare = set(), [], [], [], [], []
    worded, used = made_of_words(found)
    sheet = any(e.kind == "cell" and SHEET_CELL.fullmatch(e.name) for e in found)  # in a calendar, plain numbers are the days
    for e in found:
        l, t, r, b = e.rect
        cx, cy = e.center
        if r - l < 3 or b - t < 3 or not (left <= cx < right and top <= cy < bottom):
            continue
        if id(e) in worded or id(e) in used:
            continue
        if e.kind in BARE and is_icon(e.rect) and (not e.name or e.kind in ("image", "other")):
            bare.append(e)
            continue
        if e.kind == "other" or not e.name and e.kind not in ("edit", "document", "combobox", "checkbox"):
            continue
        if e.kind == "image" and (r - l < PICTURE[0] or b - t < PICTURE[1]):
            continue
        key = (e.kind, e.name, e.rect)
        if key in seen or (sheet and e.kind == "cell" and not e.value and GRID.fullmatch(e.name)):
            continue  # a sheet has hundreds of empty cells
        seen.add(key)
        (texts if e.kind == "text" else pictures if e.kind == "image" else cells if e.kind == "cell" else controls).append(e)
    twice = Counter(e.name for e in controls if e.kind in ("button", "splitbutton"))
    boxes = [e for e in controls if e.kind == "combobox"]  # its arrow is called “Open” too, like the button that opens the file
    controls = [e for e in controls if not (e.kind in ("button", "splitbutton") and twice[e.name] > 1 and any(opens_list(e, box) for box in boxes))]
    controls += [e for e in worded.values() if left <= e.center[0] < right and top <= e.center[1] < bottom]
    room = max(limit - len(cells), limit // 2)  # a big toolbar mustn't push the cells out
    chosen = controls[:room] + cells[:limit - len(controls[:room])]
    chosen += pictures[:PICTURES] + [replace(e, guess=labelled(e, texts, controls)) for e in nameless(bare, controls)]
    if include_text:
        chosen += texts[:limit]
    twins = Counter((e.kind, e.name) for e in chosen if e.kind in PRESSABLE | {"checkbox", "radio", "edit", "combobox"})
    return [replace(e, id=i, near=beside(e, texts + cells, controls if not e.name else ()) if not e.name and e.kind in BARE or twins[e.kind, e.name] > 1 else "")
            for i, e in enumerate(chosen, 1)]


def opens_list(button: Element, box: Element) -> bool:
    """Whether this is the little arrow at the end of a box with a list."""
    (l, t, r, b), (bl, bt, br, bb) = button.rect, box.rect
    return bl <= l and r <= br + 2 and bt - 2 <= t and b <= bb + 2 and r - l < (br - bl) / 2 and br - r < (br - bl) / 4


WORDS, BOX = 120, (900, 240)  # letters and pixels, above which a box that can be clicked is a part of the page, not a button


def made_of_words(found: list[Element]) -> tuple[dict[int, Element], set[int]]:
    """Sites also make days, seats and cards out of plain boxes that can be clicked. Those have no name, but there are
    words in them. Returns them as buttons with those words, by the box each was, and which texts were used up."""
    boxes = [e for e in found if e.kind == "other" and not e.name and 3 <= e.rect[2] - e.rect[0] <= BOX[0] and 3 <= e.rect[3] - e.rect[1] <= BOX[1]]
    if not boxes:
        return {}, set()
    holds = lambda o, e: o.rect[0] <= e.center[0] < o.rect[2] and o.rect[1] <= e.center[1] < o.rect[3]  # noqa: E731
    small = [c for c in found if c.name and c.kind in PRESSABLE | {"edit", "combobox", "spinner", "checkbox", "radio", "tab", "listitem"} and c.rect[3] - c.rect[1] <= BOX[1]]
    texts = [e for e in found if e.kind == "text" and e.name.strip()]
    out, used = {}, set()
    for box in sorted(boxes, key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1])):  # the innermost box has a word to itself
        own = [t for t in texts if id(t) not in used and holds(box, t)]
        own = [t for t in own if not any(holds(c, t) and c.rect != box.rect for c in small)]
        words = " ".join(dict.fromkeys(" ".join(t.name.split()) for t in own))
        if not re.search(r"\w", words) or len(words) > WORDS or re.search("[\ue000-\uf8ff]", words):
            continue
        if is_icon(box.rect):
            if not words.isdigit() and labelled(box, texts, small):
                continue  # an icon with its hint
            if all(abs(t.center[0] - box.center[0]) > 2 + 0.2 * (box.rect[2] - box.rect[0]) for t in own):
                continue  # an icon with a count in its corner
        out[id(box)] = replace(box, kind="button", name=words, made=True)
        used |= {id(t) for t in own}
    return out, used


def is_icon(rect: tuple) -> bool:
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    return icons.SMALLEST <= min(w, h) and max(w, h) <= icons.LARGEST and max(w, h) <= 2.2 * min(w, h)


def nameless(bare: list[Element], controls: list[Element]) -> list[Element]:
    """Icon buttons without a name of their own, each once. Those nearest to a text box come first, as they act on it."""
    boxes = [c for c in controls if c.kind in ("edit", "document")]
    rows = [c for c in controls if c.kind in PRESSABLE | CHOSEN]
    out: list[Element] = []
    for e in sorted(bare, key=lambda e: (e.kind in ("image", "other"), (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]))):
        x, y = e.center
        inside = lambda o: o.rect[0] <= x < o.rect[2] and o.rect[1] <= y < o.rect[3]  # noqa: E731
        if any(inside(o) or o.rect[0] <= e.rect[0] and o.rect[2] >= e.rect[2] and o.rect[1] <= e.rect[1] and o.rect[3] >= e.rect[3] for o in out):
            continue
        if any(o.name and inside(o) for o in rows):
            continue  # the picture on a button that does have a name
        if e.kind == "image" and not any(abs(y - b.center[1]) < max(40, (b.rect[3] - b.rect[1]) // 2 + 30) for b in boxes):
            continue  # decoration, unless it is in line with a text box
        if any(o.rect[0] >= e.rect[0] and o.rect[2] <= e.rect[2] and o.rect[1] >= e.rect[1] and o.rect[3] <= e.rect[3] for o in out):
            continue
        out.append(e)
    out.sort(key=lambda e: min((abs(e.center[1] - b.center[1]) + max(0, e.center[0] - b.rect[2], b.rect[0] - e.center[0]) for b in boxes), default=0))
    return sorted(out[:NAMELESS], key=lambda e: (e.rect[1], e.rect[0]))


def labelled(e: Element, texts: list[Element], controls: list[Element]) -> str:
    """The word that belongs to an icon: on it, or starting right after it, such as “Polygon (P)”. A page can also
    keep the hint of each icon ready there, out of sight."""
    l, t, r, b = e.rect
    own = [x for x in texts if (x.rect[1] + x.rect[3]) // 2 in range(t, b) and l <= x.rect[0] <= r + max(24, r - l) and x.rect[3] - x.rect[1] <= max(40, b - t)
           and not any(c.name and c.rect[0] <= x.center[0] < c.rect[2] and c.rect[1] <= x.center[1] < c.rect[3] and c.rect[2] - c.rect[0] < 400 for c in controls)]
    said = {h for x in own if (h := icons.hint(x.name))}
    return said.pop() if len(said) == 1 else ""


def beside(e: Element, words: list[Element], boxes: list[Element] | tuple = ()) -> str:
    """The words in the same row, or failing that just above: how a person tells two “Edit” buttons apart.
    For a button without a name, a text box it stands next to says the most."""
    (x, y), height = e.center, e.rect[3] - e.rect[1]
    boxes = [b for b in boxes if b.kind in ("edit", "document", "combobox") and b.rect[3] - b.rect[1] < 400
             and b.rect[1] - 60 < y < b.rect[3] + 60 and b.rect[0] - 200 < x < b.rect[2] + 200]
    if boxes:
        box = min(boxes, key=lambda b: abs(b.center[1] - y) + max(0, x - b.rect[2], b.rect[0] - x))
        side = "right of" if x > box.center[0] + (box.rect[2] - box.rect[0]) // 4 else "left of" if x < box.center[0] else "at"
        return f"{side} the box {box.name[:40] or 'without a name'}"
    row = [t for t in words if t.name != e.name and abs(t.center[1] - y) <= max(8, height // 2)]
    if row:
        row = sorted(sorted(row, key=lambda t: abs(t.center[0] - x))[:4], key=lambda t: t.rect[0])
    else:
        above = [t for t in words if t.name != e.name and 0 < y - t.center[1] < 160 and t.rect[0] - 40 <= x <= t.rect[2] + 40]
        row = sorted(above, key=lambda t: y - t.center[1])[:1]
    return " ".join(t.name[:40] for t in row)[:80]


DIALOG = 12  # a window with more controls than this is more than a question


def in_front(listed: list[Element]) -> bool:
    """Do these belong to a question a browser is asking, rather than to a page or the browser's own frame?"""
    names = {e.name for e in listed}
    return any(e.kind == "button" for e in listed) and not any(e.kind == "document" for e in listed) \
        and not names & {"Minimize", "Minimise", "Close", "Restore", "Maximize", "Maximise"}


def _names(chain: list[Element] | None) -> list | None:
    return None if chain is None else [(e.kind, e.name, e.rect) for e in chain]


class Inspector:
    def __init__(self) -> None:
        self._cost: dict[int, float] = {}  # how long it took to read all of a window, in seconds
        self._mine = threading.local()  # what a thread's own questions came to, because several of them ask
        self._lock, self._reading = threading.Lock(), {}  # window -> what is being read of it now, on which picture, and the answer to come
        self._toolbars: tuple = (None, [])  # the same with how each button looked, and in which window
        self._searched: tuple = (None, [])  # the toolbars found in a picture, and which picture that was
        self.drawn = True  # also look for toolbars that a program draws without telling Windows
        self._late: set[int] = set()  # windows that get more time at the next look, because the last one was cut short
        self._loaded = False
        self._kept: dict[int, tuple] = {}  # window -> how it looks, since when, what is in it once that is certain
        self._huge: set[tuple[int, str]] = set()  # windows showing a site whose pages are slow to read. It outlives a reader that got stuck on one
        self._stuck: dict[tuple[int, str], float] = {}  # pages that never came to an end, and until when they aren't read whole again
        self._new_worker()

    def _new_worker(self) -> None:
        keep_windows_objects_valid()
        self._pool = cf.ThreadPoolExecutor(1, thread_name_prefix="uia")
        self._session: _Session | None = None
        self._began = time.monotonic()  # when the reader turned to the question it is at
        self._repainted: dict[int, float] = {}  # browser windows that had come up blank, and when they were woken

    @property
    def busy(self) -> bool:
        """Whether this thread's last look had to go on without a full answer."""
        return getattr(self._mine, "busy", False)

    def _call(self, name: str, *args, timeout: float, turn: float | None = None):
        """None if there is no answer in time. The time counts from when the reader turns to the question: waiting for others says
        nothing about the program. `turn` is how long to wait for that at most."""
        mine, asked, begun, new = self._mine, time.monotonic(), threading.Event(), []
        mine.late, mine.waited = False, 0.0

        def run():
            new.append(self._session is None)
            self._began = time.monotonic()
            begun.set()
            if self._session is None:
                self._session, self._loaded = _Session(), True
                self._session.huge, self._session.stuck = self._huge, self._stuck
            try:
                return getattr(self._session, name)(*args)
            except Exception:
                return None  # handing the error to another thread would take the Windows objects it holds along

        loaded, pool, job = self._loaded, None, None
        while not begun.wait(0.02 if job else 0):
            now = time.monotonic()
            if job is None or job.cancelled():  # new, or the reader was given up while this was waiting
                pool = self._pool
                try:
                    job = pool.submit(run)
                except RuntimeError:  # given up at this very moment
                    job = None
                    time.sleep(0.005)
            elif turn is not None and now - asked > turn:
                if job.cancel():
                    mine.waited = now - asked
                    return None
            elif now - max(self._began, asked) > TURN:
                self._give_up(pool)  # whoever asked that has gone away without doing so
        mine.waited = time.monotonic() - asked
        try:
            return job.result(timeout + (0 if not new[0] else 1 if loaded else 8))  # only the very first one loads Windows components
        except cf.TimeoutError:
            mine.late = True
            self._give_up(pool)
            return None
        except Exception:
            return None

    def _give_up(self, pool) -> None:
        with self._lock:
            if pool is self._pool:
                pool.shutdown(wait=False, cancel_futures=True)
                self._new_worker()

    def warm_up(self) -> None:
        """The first call loads Windows components, so do it before it is needed."""
        self._pool.submit(self._start)

    def _start(self) -> None:
        if self._session is None:
            self._session, self._loaded = _Session(), True
            self._session.huge, self._session.stuck = self._huge, self._stuck

    def elements(self, hwnd: int, bounds, include_text: bool, frame: Image.Image | None = None,
                 calm: bool = False, limit: int = 0) -> list[Element]:
        """Controls in the front window and any menus or popups it has open.

        With the picture they belong to in `frame`, parts that look the same as last time aren't read again.
        `calm` says the screen has been still for a while, so what is read now can be trusted later.
        """
        window = win32.describe(hwnd)
        popups = [x.hwnd for x in win32.list_windows(titled_only=False)
                  if x.hwnd != hwnd and (x.cls == "#32768" or (x.pid == window.pid and not x.title and x.cls not in SHELL))][:3]
        popups += win32.notifications()[:2]
        browser = win32.is_browser(hwnd)
        parts = win32.parts(hwnd) if window.process.lower() in HEAVY else [hwnd]
        found = []
        mine, gave_up, heavy = self._mine, False, window.process.lower() in HEAVY
        end = time.monotonic() + (STARTING if heavy and hwnd not in self._late else 60)
        for part in [x for x in popups if x not in parts] + parts:
            left = end - time.monotonic()
            if left < 0.05:
                gave_up = True
                break
            mine.late, mine.waited = False, 0.0
            found += self._part(part, bounds, None if browser else frame, calm, part == hwnd,
                                window.process.lower() == "excel.exe", min(5.5, left), shown=frame)
            gave_up, end = gave_up or mine.late, end + mine.waited
        mine.busy = heavy and gave_up
        (self._late.add if self.busy and hwnd not in self._late else self._late.discard)(hwnd)
        # Browsers only list what's on the page once somebody has asked, and need a moment to do it.
        begun = time.monotonic()
        while browser and begun > self._stuck.get((hwnd, window.title), 0) and not any(e.kind == "document" for e in found) and not in_front(found) \
                and time.monotonic() < begun + PAGE_WAIT:
            time.sleep(0.05)
            now = time.monotonic()
            if now > begun + BLANK and now > self._repainted.get(hwnd, -99) + 3 and win32.foreground() == hwnd:
                self._repainted[hwnd] = now
                win32.repaint(hwnd)
            found = self._part(hwnd, bounds, None, calm, main=True, shown=frame)
        chosen = choose(found, bounds, include_text, limit or LIMIT)
        if frame is None or heavy or win32.is_terminal(window.cls) or not self.drawn:
            return chosen
        return chosen + self._drawn(hwnd, frame, bounds, found, chosen)

    def _drawn(self, hwnd: int, frame: Image.Image, bounds, found: list[Element], chosen: list[Element]) -> list[Element]:
        """Buttons of toolbars that can be seen but that the program doesn't tell Windows about."""
        left, top = bounds[:2]
        l, t, r, b = win32.window_rect(hwnd)
        if pages := [e.rect for e in found if e.kind == "document" and (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]) > (r - l) * (b - t) * 0.3]:
            page = max(pages, key=lambda p: (p[2] - p[0]) * (p[3] - p[1]))
            l, t, r, b = max(l, page[0]), max(t, page[1]), min(r, page[2]), min(b, page[3])  # a page can go on below its window, where other things are
        told = {e.rect for e in found if (e.name or e.kind in ("edit", "combobox")) and e.rect[2] - e.rect[0] <= 480 and e.rect[3] - e.rect[1] <= 130}
        listed = [e.rect for e in chosen if not e.name]
        inside = [e for e in found if l <= e.center[0] < r and t + (0 if pages else 40) <= e.center[1] < b]
        silent = sum(not e.name and e.kind in BARE and is_icon(e.rect) and not e.guess for e in inside) - len(listed)
        named = sum(bool(e.name) and e.rect in told for e in inside)
        full = len(listed) >= NAMELESS and named > len(listed) + silent  # a page with many small pictures, of which only so many are listed
        if (silent < 3 or full) and named >= FEW:
            return []  # this program tells Windows what it shows, so there is no need to search the picture
        within = lambda x, y, boxes: any(o[0] <= x < o[2] and o[1] <= y < o[3] for o in boxes)  # noqa: E731
        l, t, r, b = max(l, left), max(t, top), min(r, left + frame.width), min(b, top + frame.height)  # the rest is on another screen
        if r - l < 60 or b - t < 60:
            return []
        out, area = [], (l - left, t - top, r - left, b - top)
        look = hash((hwnd, area, frame.crop(area).resize((64, 64)).convert("L").point(lambda v: v & 0xF0).tobytes()))
        if self._searched[0] != look:  # a toolbar stays where it is, so a small change elsewhere is no reason to search again
            new = toolbars.find(frame, area)
            if self._toolbars[0] == (hwnd, area):
                new = toolbars.steady(self._toolbars[1], new, frame)
            self._toolbars = (hwnd, area), [(line, toolbars.faces(frame, line)) for line in new]
            self._searched = look, new
        for line in self._searched[1]:
            spots = [((x0 + left, y0 + top, x1 + left, y1 + top), where) for (x0, y0, x1, y1), where in line]
            free = [(s, w) for s, w in spots if not within((s[0] + s[2]) // 2, (s[1] + s[3]) // 2, told)]
            if len(free) * 2 > len(spots):  # otherwise it is a toolbar with names, or a list
                out += [(s, w) for s, w in free if not within((s[0] + s[2]) // 2, (s[1] + s[3]) // 2, listed)]
        return [Element(i, "button", "", s, near=w) for i, (s, w) in enumerate(out[:NAMELESS], len(chosen) + 1)]

    def _part(self, hwnd: int, bounds, frame, calm: bool, main: bool, sheet: bool = False, within: float = 5.5,
              shown: Image.Image | None = None) -> list[Element]:
        left, top = bounds[:2]
        l, t, r, b = win32.window_rect(hwnd)
        look = None
        if frame:
            look = hash((l, t, r, b, frame.crop((l - left, t - top, r - left, b - top)).tobytes()))
            kept = self._kept.get(hwnd)
            if kept and kept[0] == look:
                if kept[2] is not None:
                    return kept[2]
                calm = calm or time.monotonic() - kept[1] > CALM
            else:
                self._kept[hwnd] = look, time.monotonic(), None
        found = self._shared(shown, (left, top), (l - left, t - top, r - left, b - top), hwnd, 4 if main else 2, sheet, within)
        if found is None and self._mine.late and win32.is_browser(hwnd) and (site := page_site(win32.describe(hwnd).title)):
            self._huge.add((hwnd, site))  # it never got to the end, so from now on it is read in part
            self._stuck[hwnd, win32.describe(hwnd).title] = time.monotonic() + REST
        found = found or []
        if look and calm and found:
            if len(self._kept) > 40:
                self._kept.clear()
            self._kept[hwnd] = look, 0, found
        return found

    def _shared(self, frame: Image.Image | None, screen: tuple, area: tuple, hwnd: int, tries: int, sheet: bool,
                within: float) -> list[Element] | None:
        """Reads a window, or waits for the answer if it is being read already and still looks the same."""
        with self._lock:
            under = self._reading.get(hwnd)
        if under and frame and under[0] == (screen, area, tries, sheet) and under[1].size == frame.size \
                and not ImageChops.difference(under[1].crop(area), frame.crop(area)).getbbox():
            begun = time.monotonic()
            with contextlib.suppress(cf.TimeoutError):
                found, self._mine.late = under[2].result(TURN + within)
                self._mine.waited = time.monotonic() - begun
                return found
        answer: cf.Future = cf.Future()
        if frame:
            with self._lock:
                self._reading[hwnd] = (screen, area, tries, sheet), frame, answer
        found, self._mine.late = None, False
        try:
            found = self._call("elements", hwnd, tries, sheet, timeout=within)
        finally:
            answer.set_result((found, self._mine.late))
            with self._lock:
                if self._reading.get(hwnd, (0, 0, 0))[2] is answer:
                    del self._reading[hwnd]
        return found

    def after_scroll(self, hwnd: int) -> None:
        """Browsers glide, and only say where things ended up once the page has stopped, about 0.6 s later.
        Until then their list holds old positions. Returns once it has caught up."""
        def places():
            return [(e.name, e.rect) for e in self._call("elements", hwnd, timeout=1.0) or []]

        begun = time.monotonic()
        last = places()
        while time.monotonic() - begun < SCROLL_WAIT:
            time.sleep(0.03)
            now = places()
            if now != last:
                last = now
                if time.monotonic() - begun > GLIDE:
                    return

    def question(self, hwnd: int, spot: tuple[int, int] | None = None) -> tuple[str | None, bool]:
        """What is being asked, and whether it's in a small dialog of its own. In anything bigger,
        the words just above the button at `spot`. None instead of words means it could not be read:
        a dialog that has only just opened can take a moment to say what it is about."""
        end = time.monotonic() + 0.6
        while True:
            listed = self._call("elements", hwnd, timeout=1.0) or []
            texts = [e for e in listed if e.kind == "text"]
            if len(listed) - len(texts) > DIALOG:
                break
            if words := " ".join(e.name for e in texts).strip()[:400]:
                return words, True
            if time.monotonic() > end:
                return None, True
            time.sleep(0.05)
        if not spot:
            return "", False
        x, y = spot
        close = [e for e in texts if y - 260 < e.center[1] <= y + 12 and e.rect[0] - 300 < x < e.rect[2] + 300]
        return " ".join(e.name for e in sorted(close, key=lambda e: e.rect[1])[-6:])[:400], False

    def _over_page(self, x: int, y: int, found: list[Element] | None) -> list[Element] | None:
        """A browser draws its own questions, such as “Leave this page?”, over the page but still reports
        the page there. While one is open, its controls are the only ones listed."""
        if not found or found[0].kind != "document":
            return found
        listed = self._call("elements", win32.window_at(x, y), timeout=2.0) or []
        if not in_front(listed):
            return found
        return [e for e in listed if e.kind != "text" and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]] or None

    def glance(self, x: int, y: int) -> list[Element] | None:
        """Like `at` but without checking twice, for when being wrong does no harm."""
        return self._call("at", x, y, timeout=0.3, turn=0.3)

    def at(self, x: int, y: int) -> list[Element] | None:
        """None means Windows could not tell us."""
        found = self._call("at", x, y, timeout=1.0)
        if win32.is_browser_at(x, y):
            # A browser answers at once with what it last knew, and looks up the truth meanwhile. Believing
            # that first answer could let a click on Send pass as something harmless.
            for tries in range(6):
                time.sleep(0.03)
                before, found = found, self._call("at", x, y, timeout=1.0)
                if tries and _names(before) == _names(found):
                    return self._over_page(x, y, found)
            return None
        return found

    def hints(self, x: int, y: int) -> set[str]:
        """Short texts that hang near a spot, among which a tooltip will turn up."""
        near = lambda e: e.name and len(e.name) <= 60 and abs(e.center[1] - y) < 90 and e.rect[0] - 160 < x < e.rect[2] + 160  # noqa: E731
        out = set()
        for win in win32.list_windows(titled_only=False)[:12]:
            l, t, r, b = win32.window_rect(win.hwnd)
            if win.cls == "tooltips_class32" or r - l < 420 and b - t < 90 and abs((t + b) // 2 - y) < 110:
                out |= {e.name for e in self._call("elements", win.hwnd, timeout=0.4) or [] if e.name}
                if win.title and len(win.title) <= 60:
                    out.add(win.title)
        return out | {e.name for e in self._call("elements", win32.window_at(x, y), timeout=0.6) or [] if e.kind in ("text", "other", "tooltip") and near(e)}

    def words_at(self, rect: tuple[int, int, int, int]) -> str:
        """The text in one part of the screen, if the program tells Windows about it."""
        l, t, r, b = rect
        found = self._call("elements", win32.window_at((l + r) // 2, (t + b) // 2), timeout=0.6) or []
        return next((e.name for e in found if e.kind in ("text", "other", "tooltip") and 1 < len(e.name) <= 60 and l <= e.center[0] < r and t <= e.center[1] < b
                     and e.rect[2] - e.rect[0] <= 1.5 * (r - l)), "")

    def texts(self, hwnd: int) -> set[str]:
        """The plain text in a window, to see what a click has changed."""
        return {e.name for e in self._call("elements", hwnd, timeout=0.8) or [] if e.kind == "text" and e.name}

    def inside(self, hwnd: int) -> list[Element] | None:
        """Everything in one small window, such as a notification. None if it didn't answer, which doesn't mean that nothing is there."""
        begun = time.monotonic()
        found = self._call("elements", hwnd, timeout=1.5)
        if len(self._cost) > 60:
            self._cost.clear()
        self._cost[hwnd] = time.monotonic() - begun - getattr(self._mine, "waited", 0.0)
        return found

    def cheap(self, hwnd: int) -> bool:
        """Whether reading all of this window takes no time worth mentioning, so that it may be done out of curiosity.
        Unknown until it has been read once."""
        return self._cost.get(hwnd, 0.0) < CURIOUS

    def whole(self, hwnd: int) -> str:
        """All the words in a window, also below what is in view."""
        return self._call("whole", hwnd, timeout=8.0) or ""

    def places(self, hwnd: int) -> list[tuple]:
        """What is where in a window, to tell whether anything has moved."""
        return [(e.name, e.rect) for e in self._call("elements", hwnd, timeout=1.5) or []]

    def reveal(self, hwnd: int, text: str) -> tuple[str, int] | None:
        """Scroll straight to something by the words on it."""
        return self._call("reveal", hwnd, text, timeout=5.0)

    def figure(self, hwnd: int, words: str) -> tuple[str, str] | list[str]:
        """Finds the table or picture that some words belong to, or tells which ones there are."""
        return self._call("figure", hwnd, words, timeout=8.0)

    def figure_at(self, hwnd: int, row: float | None = None) -> tuple[tuple, tuple]:
        return self._call("figure_at", hwnd, row, timeout=5.0)

    def furthest(self, hwnd: int) -> tuple[int, str] | None:
        """Go to the end of a web page, so that it loads more if there is more."""
        return self._call("furthest", hwnd, timeout=3.0)

    def focus(self, hwnd: int, want: Element) -> bool:
        return bool(self._call("focus", hwnd, want, timeout=0.5))

    def scrolling(self, hwnd: int, percent: float | None = None) -> float | None:
        return self._call("scrolling", hwnd, percent, timeout=2.0)

    def press(self, x: int, y: int, want: Element) -> bool:
        """Press a button without touching the mouse. False means nothing was pressed, so a click is still safe.

        A button that opens a dialog can keep Windows waiting until the dialog closes, so this doesn't wait long.
        """
        presser = self._call("presser", x, y, want, timeout=0.5)
        if not presser:
            return False
        failed: list[Exception] = []

        def run() -> None:
            import comtypes
            try:
                comtypes.CoInitializeEx(0)
                presser.Invoke()
            except Exception as exc:
                failed.append(exc)

        thread = threading.Thread(target=run, daemon=True, name="press")
        thread.start()
        thread.join(0.15)
        if failed:
            raise OSError("the button didn't take the press; look at the screen before trying again")
        return True

    def focused(self) -> list[Element] | None:
        return self._call("focused", timeout=1.0)
