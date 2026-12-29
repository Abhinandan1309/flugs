"""Understands requests that only move windows, such as “put Excel on screen 2 and Notepad on the left”, without asking the model.

A window is known by what its program calls itself, so no program is listed here. The whole sentence has to be clear,
every window has to be open, and there has to be exactly one that fits. Otherwise the model decides."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import win32
from .instant import BROWSERS, tidy
from .win32 import Monitor, Window, side

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "first": 1, "second": 2, "third": 3, "fourth": 4}
_SHOW = "(?:screen|monitor|display)"
_ON = r"(?:(?:over|back|up|down|across) )?(?:to|on|onto|on to|in|at|into|of)(?: the| my)? "
_SIDE = r"(?P<side{0}>(?:top |bottom |upper |lower )?(?:left|right)|top|bottom|upper|lower)(?:[ -]hand)?(?! {1})(?: side| half| corner| quarter| part)?"
_SCREEN = (r"(?:{1} (?:number )?(?P<num{0}>\d|one|two|three|four)|(?P<which{0}>other|second|2nd|third|3rd|next|left|right|main|primary|first|1st|this|current|same)(?:[ -]hand)? {1})")
_FULL = r"(?P<full{0}>(?:in |to )?full ?(?:screen|size)|maximi[sz]ed?|filling (?:it|the screen))"
PLACE = re.compile("|".join((
    _ON + _SCREEN.format("A", _SHOW) + "(?: (?:and )?" + _FULL.format("A") + ")?" + "(?: " + _ON + _SIDE.format("A", _SHOW) + ")?",
    _ON + _SIDE.format("B", _SHOW) + "(?: " + _ON + _SCREEN.format("B", _SHOW) + ")?",
    _FULL.format("C") + "(?: " + _ON + _SCREEN.format("C", _SHOW) + ")?",
    _SIDE.format("D", _SHOW),
    r"(?P<hereE>(?:over |back )?here|(?:on|to|onto) this (?:one|side))")))
FRONTED = re.compile(r"(?:(?:bring|put|get|move|pull|show) (?P<a>.+?) (?:up )?(?:(?:back )?to the (?:front|top)|(?:back )?on top|in front|forward|up)|(?:switch|change|go|jump) (?:over |back )?to (?P<b>.+)|(?:show me|bring up) (?P<c>.+))")
REST = re.compile(r"(?P<how>minimi[sz]e|hide|close) (?:everything|all(?: the)?(?: other)? windows?|all of them|everything else|the rest)(?: (?:except|but|apart from|other than)(?: for)? (?P<name>.+))?")
VERB = r"(?:move|put|send|throw|bring|take|drag|shift|snap|dock|place|show|have|keep|make|get|push)"
MANY = re.compile(r"(?:everything|(?:all|every)(?: of)?(?: the| my)?(?: open)? windows?|all of them|them all)")
FRONT = re.compile(r"(?:this|it|that|this one|that one|(?:this|the|that|the current) (?:window|app|program))")
SIZE = re.compile(r"(?P<how>minimi[sz]e|maximi[sz]e|restore|hide) (?P<name>.+)")
BACK = re.compile(r"(?:put|bring|move|send|take) (?:it|that|this|them|everything|the windows?) back(?: (?:here|again|there|where (?:it|they) (?:was|were)(?: before)?))?")
BESIDE = re.compile(rf"(?:{VERB} )?(?P<a>.+?) and (?P<b>.+?) (?:side by side|next to each other|beside each other)(?: {_ON}{_SCREEN.format('S', _SHOW)})?")


@dataclass(frozen=True)
class Move:
    window: Window
    where: str = ""  # one of win32.PLACES, or empty to only change the screen
    screen: int | None = None


def numbered(text: str) -> str:
    """“Screen too” and “screen to” are how a listener writes down screen two."""
    return re.sub(rf"\b({_SHOW}) (?:too|to)\b(?=\W*(?:$|[,.;!?]| and | please| then |full|maxi))", r"\1 two", text, flags=re.I)


def _pieces(text: str) -> list[str]:
    """The parts of a request that each move something."""
    out = []
    for part in re.split(r"[,;.!?\n]+(?=\s|$)", text):
        out += re.split(r" (?:and then|then|and|while|with) ", tidy(part))
    return [p for p in (tidy(x) for x in out) if p and p not in ("please", "thanks", "thank you", "for me", "now", "ok", "okay")]


def called(window: Window) -> set[str]:
    """What a person may call this window's program."""
    names = {window.process.lower().removesuffix(".exe")}
    if about := win32.described(window.pid).lower().strip():
        names.add(about)
        for n in range(1, about.count(" ") + 1):  # “Microsoft Excel” is also “Excel”, and “Visual Studio Code” also “Code”
            names.add(about.split(" ", n)[-1])
    last = re.split(r" [-–—|] ", window.title)[-1].lower().strip(" \u200b")
    if len(last) < 30:
        names |= {last, last.split(" ", 1)[-1]} if last.startswith("microsoft") else {last}
    if window.process.lower() in BROWSERS:
        names |= {"browser", "web browser", "internet"}
    return {n.replace("\u200b", "") for n in names if n}


def _find(name: str, windows: list[Window]) -> list[Window]:
    name = re.sub(r"^(?:the|my|that|this|our) ", "", name)
    bare = re.sub(r" (?:window|app|program|application|one|sheet|workbook|spreadsheet|file|document|doc|presentation|slides|deck|page)$", "", name)
    return [w for w in windows if {name, bare} & called(w)] if bare else []


def _screen(num: str | None, which: str | None, window: Window, screens: tuple[Monitor, ...], of, front: Monitor | None = None) -> int | None:
    """Its number, 0 if it isn't clear or not connected."""
    here = of(window.hwnd)
    if num:
        n = NUMBERS.get(num) or int(num)
        return n if 1 <= n <= len(screens) else 0
    others = [m for m in screens if m != here]
    if which in ("this", "current", "same"):
        return screens.index(front) + 1 if front in screens else 0
    if which in ("main", "primary", "first", "1st"):
        fits = [m for m in screens if m.main]
    elif which in ("second", "2nd") and len(screens) == 2:
        fits = [m for m in screens if not m.main]
    elif which in ("third", "3rd", "second", "2nd"):
        fits = [screens[NUMBERS[which] - 1]] if len(screens) >= NUMBERS[which] else []
    elif which in ("left", "right"):
        fits = [m for m in others if side(m, here) == which] or ([here] if len(screens) == 2 and side(here, others[0]) == which else [])
    else:
        fits = others
    return screens.index(fits[0]) + 1 if len(fits) == 1 else 0


def _spot(said: str) -> dict | None:
    m = PLACE.fullmatch(said)
    if not m or said == "on top":  # that is about what covers what
        return None
    got = {k[:-1]: v for k, v in m.groupdict().items() if v}
    where = got.get("side", "").replace("upper", "top").replace("lower", "bottom").replace(" ", "-")
    return {"where": where or ("maximize" if "full" in got else ""), "num": got.get("num"), "which": "this" if "here" in got else got.get("which")}


def wants_back(text: str) -> bool:
    return bool(BACK.fullmatch(tidy(text)))


def read(text: str, front: Window, windows: list[Window], screens: tuple[Monitor, ...], of=None) -> list[Move] | None:
    """The moves asked for, or None if there is anything in the request that isn't surely one."""
    text = numbered(text)
    if m := FRONTED.fullmatch(tidy(text)):
        named = m["a"] or m["b"] or m["c"]
        these = [] if FRONT.fullmatch(named) else _find(named, windows)
        return [Move(these[0], "front")] if len(these) == 1 else None
    if m := REST.fullmatch(tidy(text)):
        stays = [front] if m["name"] and FRONT.fullmatch(m["name"]) else _find(m["name"], windows) if m["name"] else []
        if m["how"] == "close" or m["name"] and not stays or not m["name"] and re.search(r" (?:else|rest|other)\b", text, re.I):
            return None
        return [Move(w, "minimize") for w in windows if w not in stays] or None
    if len(text) > 400 or not re.search(rf"\b(?:{_SHOW}|left|right|top|bottom|upper|lower|here|this side|side by side|each other|full ?screen|(?:mini|maxi)mi[sz]e|restore|hide)\b", text, re.I):
        return None
    of = of or win32.monitor_of
    here = of(front.hwnd) if front.hwnd else None
    if m := BESIDE.fullmatch(tidy(text)):
        pair = [front] if FRONT.fullmatch(m["a"]) else _find(m["a"], windows), [front] if FRONT.fullmatch(m["b"]) else _find(m["b"], windows)
        if any(len(p) != 1 for p in pair) or pair[0] == pair[1]:
            return None
        one, two = pair[0][0], pair[1][0]
        there = _screen(m["numS"], m["whichS"], one, screens, of, here) if m["numS"] or m["whichS"] else screens.index(of(one.hwnd)) + 1
        return [Move(one, "left", there), Move(two, "right", there)] if there else None
    out: list[Move] = []
    waiting: list[Window] = []  # “Excel and Word on screen 2”: named, but not yet where to
    for i, piece in enumerate(_pieces(text)):
        named, spot = None, None
        if m := SIZE.fullmatch(piece):
            named, spot = m["name"], {"where": {"mi": "minimize", "hi": "minimize", "ma": "maximize", "re": "restore"}[m["how"][:2]], "num": None, "which": None}
            if cut := re.search(rf" {_ON}{_SCREEN.format('Z', _SHOW)}$", named):
                named, spot["num"], spot["which"] = named[:cut.start()], cut["numZ"], cut["whichZ"]
        elif spot := _spot(piece):
            if waiting or not out:
                return None  # a place, but nothing to put there
            last = out.pop()  # “on screen 2, left half”
            n = _screen(spot["num"], spot["which"], last.window, screens, of, here) if spot["num"] or spot["which"] else last.screen
            if n == 0:
                return None
            out.append(Move(last.window, spot["where"] or last.where, n))
            continue
        else:
            words = re.sub(rf"^{VERB} ", "", piece).split(" ")
            for n in range(1, len(words)):
                if spot := _spot(" ".join(words[n:])):
                    named = " ".join(words[:n])
                    break
            if not spot:
                named = " ".join(words)
        if MANY.fullmatch(named):
            these = [w for w in windows]
        elif FRONT.fullmatch(named):
            these = [out[-1].window] if out else [front]
        elif named in ("them", "both", "both of them"):
            these = waiting or [m.window for m in out]
        else:
            these = _find(named, windows)
            if len(these) != 1:
                return None
        if not these or not all(w.hwnd for w in these):
            return None
        if not spot:
            waiting += these
            continue
        for w in dict.fromkeys(waiting + these):
            n = _screen(spot["num"], spot["which"], w, screens, of, here) if spot["num"] or spot["which"] else None
            if n == 0:
                return None
            if spot["where"] or n:
                out.append(Move(w, spot["where"], n))
        waiting = []
    if waiting or not out:
        return None
    if len(out) == 2 and {out[0].where, out[1].where} == {"left", "right"} and out[0].screen is None and out[1].screen:
        out[0] = Move(out[0].window, out[0].where, out[1].screen)  # “Excel on the left and Word on the right on screen 2”
    return out
