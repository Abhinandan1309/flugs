"""Everyday commands that need no thinking, so they skip the model.

Only a whole request that fits exactly counts. Anything longer or unclear returns None and goes to the
model as usual, because a wrong guess here costs more than the second it saves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .safety import is_messaging, is_shell, normalise
from .uia import Element
from .win32 import VK, Monitor, Window, side

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
HEAVY = {"excel.exe", "winword.exe", "powerpnt.exe"}
CLICKABLE = {"button", "splitbutton", "link", "menuitem", "tab", "checkbox", "radio", "combobox", "edit",
             "listitem", "treeitem"}
KINDS = {"button": {"button", "splitbutton"}, "link": {"link"}, "tab": {"tab", "listitem"}, "menu": {"menuitem"},
         "checkbox": {"checkbox"}, "box": {"checkbox", "edit", "combobox"}, "field": {"edit", "combobox"},
         "option": {"radio", "listitem", "menuitem"}}
FILLER = re.compile(r"^(?:(?:please|now|ok|okay|and|just|then|so|alright|right so|hey|hey flugs|flugs|u+m+|u+h+|e+r+m?|h+m+|go ahead and|let's|i want you to|i need you to|i'd like you to"
                    r"|can you|could you|will you|would you)\s+)+|(?:\s+(?:please|now|for me|thanks|thank you|would you|will you|u+m+|u+h+))+$")
REPEAT = re.compile(r"(?:once |one )?(?:again|more)|(?:do (?:it|that) )?again|keep going|a (?:bit|little) more")

# what is said -> keys. Each table holds only where those keys surely mean this.
ANYWHERE = {
    "copy": "ctrl+c", "copy this": "ctrl+c", "copy it": "ctrl+c",
    "paste": "ctrl+v", "paste it": "ctrl+v", "paste that": "ctrl+v", "paste here": "ctrl+v",
    "select all": "ctrl+a", "select everything": "ctrl+a",
}
NOT_FILES = {"undo": "ctrl+z", "redo": "ctrl+y",
             "cut": "ctrl+x", "cut that": "ctrl+x"}  # in File Explorer, undoing can delete a copied file
DOCUMENTS = {"save": "ctrl+s", "save it": "ctrl+s", "save this": "ctrl+s", "save the file": "ctrl+s",
             "save the document": "ctrl+s"}
IN_BROWSER = {
    "go back": "alt+left", "back": "alt+left", "go forward": "alt+right", "refresh": "f5", "reload": "f5",
    "refresh the page": "f5", "reload the page": "f5", "new tab": "ctrl+t", "open a new tab": "ctrl+t",
    "close the tab": "ctrl+w", "close this tab": "ctrl+w", "close tab": "ctrl+w",
    "reopen the tab": "ctrl+shift+t", "reopen the closed tab": "ctrl+shift+t",
    "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab",
    "zoom in": "ctrl+plus", "make it bigger": "ctrl+plus", "zoom out": "ctrl+minus", "make it smaller": "ctrl+minus",
    "reset the zoom": "ctrl+0", "search this page": "ctrl+f", "find on this page": "ctrl+f",
    "address bar": "ctrl+l", "go to the address bar": "ctrl+l",
}
WHILE_WRITING = {"bold": "ctrl+b", "make it bold": "ctrl+b", "italic": "ctrl+i", "make it italic": "ctrl+i",
             "underline": "ctrl+u", "underline it": "ctrl+u", "find": "ctrl+f"}
WINDOWS = {"show the desktop": "win+d", "show desktop": "win+d", "volume up": "volumeup", "turn it up": "volumeup",
           "turn the volume up": "volumeup", "volume down": "volumedown", "turn it down": "volumedown",
           "turn the volume down": "volumedown"}
PLACING = re.compile(
    r"(?P<size>minimi[sz]e|maximi[sz]e)(?: (?:this|the|it|that))?(?: window)?"
    r"|(?:move|put|snap|dock|place) (?:this|it|that|this window|the window|that window|this app)"
    r"(?: (?:to|on|in|at))?(?: the)? (?P<side>(?:top |bottom )?(?:left|right))(?: side| half| corner| quarter)?(?: of the screen)?"
    r"|make (?:this|it|the window) (?P<full>full ?(?:screen|width|size)|(?:left|right) half)")
TO_SCREEN = re.compile(
    r"(?:move|put|send|throw|bring|take) (?:this|it|that|this window|the window|that window|this app)"
    r"(?: over)? (?:to|on|onto|on to) (?:the |my )?(?P<which>other|second|2nd|next|left|right|main|first|big|external|laptop)(?:[ -]hand)? (?:screen|monitor|display)"
    r"(?P<full> (?:and )?(?:full ?screen|maximi[sz]ed?(?: it)?))?")
ENDS = re.compile(r"(?:(?:go|scroll|jump|back|move) )?(?:all the way )?(?:up |down )?(?:to )?(?:the )?(?:very )?(top|bottom|end)(?: of (?:the|this) (?:page|document))?")
PART = re.compile(r"scroll (?:down )?(?:to )?(?:(\d{1,3}) ?(?:%|percent)|(?:the )?(half ?way|middle|half))(?: down)?(?: of the page)?")
KEEP = re.compile(r"(?:keep|carry on|continue|start) scrolling(?: (down|up))?(?: slowly)?|scroll (?:(down|up) )?slowly|slowly scroll(?: (down|up))?")
ONWARD = re.compile(r"(up|down)(?: \1)*")
SHOTS = re.compile(r"(?:take|grab|make) a (?:screen ?shot|picture of the screen)(?: of (?:the |my )?(?:whole |entire )?(?P<of>screen|(?:this |the )?window|this(?: window)?))?|screen ?shot(?: this)?")
REPEATABLE = {"ctrl+plus", "ctrl+minus", "ctrl+tab", "ctrl+shift+tab", "volumeup", "volumedown", "alt+left"}
SCROLL = {
    "scroll down": 5, "scroll up": -5, "scroll down a bit": 2, "scroll down a little": 2, "scroll up a bit": -2,
    "scroll up a little": -2, "page down": 8, "page up": -8, "scroll right": (5,), "scroll left": (-5,),
}
KEY_NAMES = {"escape": "esc", "return": "enter", "page down": "pagedown", "page up": "pageup", "space bar": "space",
             "the space bar": "space", "spacebar": "space", "down arrow": "down", "up arrow": "up",
             "left arrow": "left", "right arrow": "right"}


@dataclass(frozen=True)
class Press:
    """Press the one control on screen with this name."""
    name: str
    kinds: frozenset[str]


@dataclass(frozen=True)
class Launch:
    app: str


def which_screen(action: dict, own: Monitor, screens: tuple[Monitor, ...]) -> dict | None:
    """Turn “the other screen” into its number. None if it isn't clear which one that is."""
    said, others = action["screen"], [m for m in screens if m != own]
    if said in ("main", "first"):
        found = [m for m in screens if m.main]
    elif said in ("left", "right"):
        found = [m for m in others if side(m, own) == said]
    elif said in ("other", "second", "2nd", "next"):
        found = others
    else:
        found = []  # which one is the laptop's own, or the big one, is for the model to work out
    return {**action, "screen": screens.index(found[0]) + 1} if len(found) == 1 and found[0] != own else None


def tidy(text: str) -> str:
    text = " ".join(re.sub(r"[.,!?…]+(?=\s|$)", " ", text.lower().replace("’", "'")).split())
    while (shorter := FILLER.sub("", text).strip()) != text:
        text = shorter
    return text


def _keys(name: str) -> str | None:
    name = re.sub(r"^the | key$", "", name.strip())
    keys = normalise(re.sub(r"\s*(?:\+|plus|\s)\s*", "+", KEY_NAMES.get(name, name)))
    parts = keys.split("+")
    known = all(p in VK or (len(parts) > 1 and re.fullmatch(r"[a-z0-9]", p)) for p in parts)
    # deleting, closing and Windows shortcuts can do harm, so the model gets to look first
    # and “Home” or “Menu” is as likely to be a button
    if not known or keys in ("home", "end", "insert", "menu", "capslock", "printscreen") or parts[-1] in ("delete", "ctrl", "alt", "shift", "win") or "win" in parts or keys == "alt+f4":
        return None
    return keys


POWER = re.compile(r"(?:(?P<what>shut ?down|restart|reboot|lock)|(?P<off>turn off|switch off|power off)) (?:(?:the|my|this) )?(?:pc|computer|laptop|machine|windows)")
TIDY_UP = re.compile(r"close (?:everything|all|all the (?:apps|windows|programs)|the (?:apps|windows|programs)|whatever|what)(?: that)?"
                     r" you(?:'ve| have)?(?: just)? opened")


def read(text: str, win: Window, last: dict | None = None) -> dict | Press | Launch | None:
    """What to do, or None to let the model decide. `last` is the instant action just before, if recent."""
    said = tidy(text)
    process = win.process.lower()
    if REPEAT.fullmatch(said):
        return last if last and (last["do"] == "scroll" or last.get("keys") in REPEATABLE) else None
    if TIDY_UP.fullmatch(said):
        return {"do": "close", "opened": True}
    if m := POWER.fullmatch(said):
        return {"do": "power", "what": m["what"] or m["off"] and "shut down"}
    if said in WINDOWS:
        return {"do": "key", "keys": WINDOWS[said]}
    if m := TO_SCREEN.fullmatch(said):
        return {"do": "place", "where": "maximize" if m["full"] else "", "screen": m["which"]}
    if m := PLACING.fullmatch(said):
        if m["full"]:
            return {"do": "place", "where": m["full"].split()[0] if "half" in m["full"] else "maximize"}
        return {"do": "place", "where": m["side"].replace(" ", "-") if m["side"] else m["size"].replace("mise", "mize")}
    if m := PART.fullmatch(said):
        return {"do": "scroll", "to": min(100, int(m[1])) if m[1] else 50}
    if m := KEEP.fullmatch(said):
        return {"do": "scroll", "amount": -1 if "up" in m.groups() else 1, "keep": True}
    if m := ONWARD.fullmatch(said):
        return {"do": "scroll", "amount": min(15, 3 * len(said.split())) * (1 if m[1] == "down" else -1)}
    if (m := ENDS.fullmatch(said)) and " " in said and process in BROWSERS:
        return {"do": "scroll", "to": 0 if m[1] == "top" else 100}
    if m := SHOTS.fullmatch(said):
        return {"do": "capture", "of": "window"} if m["of"] and "screen" not in m["of"] else {"do": "capture"}
    if said in SCROLL:
        amount = SCROLL[said]
        return {"do": "scroll", "amount": amount[0], "sideways": True} if isinstance(amount, tuple) \
            else {"do": "scroll", "amount": amount}
    if m := re.fullmatch(r"(?:open|launch|start)(?: up)? (?:the )?(.+?)(?: app)?", said):
        if not re.search(r" (?:menu|tab|link)$", m[1]):
            return Launch(m[1])
    if (m := re.fullmatch(r"(?:scroll|jump)(?: down| up)? to (?:the )?(.{3,60})", said)) and not is_shell(win) \
            and not re.fullmatch(r"(?:very )?(?:top|bottom|end|start|beginning|next|last|first|middle)\b.*", m[1]):
        return {"do": "find", "text": m[1]}
    if is_shell(win):
        return None  # there, Ctrl+C stops a program and pasting can run one
    tables = [ANYWHERE]
    if process != "explorer.exe":
        tables.append(NOT_FILES)
    if process not in BROWSERS and process != "explorer.exe" and not is_messaging(win):
        tables.append(DOCUMENTS)
    if process in BROWSERS:
        tables.append(IN_BROWSER)
    if process in HEAVY:
        tables.append(WHILE_WRITING)
    for table in tables:
        if said in table:
            return {"do": "key", "keys": table[said]}
    m = re.fullmatch(r"(click|press|tap|hit|push|open|go to)(?: on)? (.+)", said)
    if not m:
        return None
    verb, name = m[1], m[2]
    if verb in ("press", "hit") and (keys := _keys(name)):
        return {"do": "key", "keys": keys}
    kind = re.fullmatch(r"(?:the )?(.+?) (button|link|tab|menu|checkbox|box|field|option)", name)
    if kind:
        return Press(kind[1], frozenset(KINDS[kind[2]]))
    if verb in ("open", "go to"):
        return None
    return Press(re.sub(r"^the ", "", name), frozenset(CLICKABLE))


def _label(name: str) -> str:
    """“Save As… (F12)” and “&Save” the way a person would say them."""
    name = re.sub(r"\s*\((?:ctrl|alt|shift|win|f\d+)[^)]*\)|\t.*$", "", name, flags=re.I).replace("&", "")
    return tidy(name)


def fits(want: Press, elements: list[Element]) -> list[Element]:
    return [e for e in elements if e.kind in want.kinds and _label(e.name) == tidy(want.name)]


def find(want: Press, elements: list[Element]) -> Element | None:
    """The one control that fits, or None when there is no such control or more than one."""
    hits = fits(want, elements)
    return hits[0] if len(hits) == 1 and hits[0].enabled and not hits[0].password else None
