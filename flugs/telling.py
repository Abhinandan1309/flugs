"""The few words the person sees: what is being done right now, and what they could ask for."""
from __future__ import annotations

import colorsys
import re

from . import safety
from .win32 import Window

KEYS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "esc": "Esc", "enter": "Enter", "tab": "Tab", "backspace": "Backspace",
        "delete": "Delete", "pageup": "Page Up", "pagedown": "Page Down", "up": "↑", "down": "↓", "left": "←", "right": "→", "space": "Space"}

MEANS = {"ctrl+a": "Selecting all of it", "ctrl+c": "Copying", "ctrl+x": "Cutting", "ctrl+v": "Pasting", "ctrl+z": "Undoing", "ctrl+y": "Redoing", "ctrl+s": "Saving"}


def _named(words: object, most: int = 28) -> str:
    text = " ".join(str(words or "").split())
    return f"“{text[:most - 1].rstrip()}…”" if len(text) > most else f"“{text}”" if text else ""


def _target(target: str) -> str:
    """A page by its site, a file by its name, and anything else as it is."""
    if site := re.match(r"https?://(?:www\.)?([^/\s?#]+)", target):
        return site[1]
    name = re.split(r"[\\/]", target.rstrip("\\/"))[-1] if re.match(r"[A-Za-z]:[\\/]|\\\\", target) else target
    return name[:39].rstrip() + "…" if len(name) > 40 else name


def doing(action: dict, target: str = "", box: str = "", shell: bool = False, window: str = "") -> str:
    """What this step is, while it is being done. Empty for steps that nobody needs to hear about.
    Never says what is typed, because someone may be looking over their shoulder."""
    kind, window = action.get("do"), _named(window.partition(" - ")[0] or window)
    if kind == "click":
        what = _named(target)
        return (f"Opening the menu of {what}" if action.get("button") == "right" else f"Clicking {what}") if what else "Clicking"
    if kind == "type":
        return "Typing a command" if shell else f"Writing in {_named(box)}" if box else "Writing"
    if kind == "key":
        if not shell and (means := MEANS.get(re.sub(r"\s+", "", str(action.get("keys") or "")).lower())):
            return means
        keys = [k for k in re.split(r"\s*\+\s*", str(action.get("keys") or "")) if k]
        return "Pressing " + "+".join(KEYS.get(k.lower(), k.upper() if len(k) == 1 else k.capitalize()) for k in keys) if keys else ""
    if kind == "scroll":
        amount = action.get("amount")
        return "Scrolling up" if isinstance(amount, (int, float)) and amount < 0 else "Scrolling"
    if kind == "open":
        return f"Opening {_target(str(action.get('target') or ''))}".rstrip()
    if kind == "capture" and action.get("of") not in (None, "", "window", "screen"):
        return f"Taking a picture of {_named(action['of'])}"
    if kind == "find":
        return f"Looking for {_named(action.get('text'))}"
    if kind == "wait":
        return f"Waiting for {_named(action.get('for'))}" if action.get("for") else "Waiting"
    return {"drag": "Drawing" if action.get("points") else "Dragging", "move": "Pointing", "switch": f"Switching to {window}" if window else "Switching windows",
            "close": f"Closing {window}" if window else "Closing a window",
            "place": f"Moving {window}" if window else "Arranging windows", "zoom": "Zooming", 
            "power": f"Asking Windows to {action.get('what') or 'do that'}", "read": "Reading", "capture": "Taking a screenshot",
            "hints": "Reading what the buttons are called", "called": "Noting what the buttons are called"}.get(kind, "")


# what went wrong, in words for the person. What the model is told is more exact, and means nothing to them
WHY = [(re.compile(p, re.I), why) for p, why in (
    (r"greyed out", "it's greyed out"), (r"did not appear|didn't come|nothing new came", "it didn't show up"), (r"keeps moving", "it keeps moving"),
    (r"no longer there|there is no element", "it's not on the screen any more"), (r"would not move", "Windows didn't move it"),
    (r"must be places on the picture|must be between 0 and 1000", "the spot was off the screen"), (r"was already there and nothing", "nothing new came up"),
    (r"doesn't say how far it can scroll", "this window doesn't say how long it is"), (r"doesn't tell its words", "this window can't be read as text"),
    (r"stored online", "the file is stored online"),
    (r"is too small", "it's too small"), (r"next row|another column", "the cursor went to another cell"),
    (r"web pages stay open", "web pages stay open for you"), (r"notification covers", "a notification is in front of it"),
    (r"covered by the Flugs", "Flugs's own window is in front of it"), (r"\bcovers?\b|is in front there", "something is in front of it"),
    (r"front window changed|window changed|is in front now|would not bring", "another window came to the front"),
    (r"box open", "a box is open there that needs an answer"), (r"not responding|didn't answer in time", "that program isn't responding"), (r"no installed app", "no app with that name is installed"), (r"there is no file “", "there is no such file"), (r"no program here opens", "no program here opens such files"),
    (r"as administrator", "Windows didn't allow it"), (r"^nothing in this window says|no window is open|no such window", "it isn't there"),
    (r"no text box has the cursor|into the wrong box|still looks empty", "the text box wasn't ready"), (r"key is held down", "a key is being held down on the keyboard"),
    (r"left no mark|no mark on the picture", "the line didn't show up"), (r"never been saved|aren't saved", "the file has to be saved first"),
    (r"only one screen|there are only \d+ screens", "that screen isn't connected"), (r"not an? .*file|couldn't be read|can't be read", "the file can't be read"),
    (r"CHECK:", "a second look found something that didn't match what you asked"))]
VERBS = {"Clicking": "click", "Opening": "open", "Typing": "type", "Writing": "write", "Pressing": "press", "Scrolling": "scroll", "Looking for": "find", "Waiting for": "see",
         "Waiting": "wait", "Drawing": "draw", "Dragging": "drag", "Pointing": "point there", "Switching": "switch", "Closing": "close", "Arranging": "arrange", "Moving": "move",
         "Zooming": "zoom", "Asking": "ask", "Reading": "read", "Taking": "take", "Noting": "note",
         "Selecting": "select", "Copying": "copy", "Cutting": "cut", "Pasting": "paste", "Undoing": "undo", "Redoing": "redo", "Saving": "save"}


def _infinitive(said: str) -> str:
    """“Clicking “Save”” becomes “click “Save””."""
    verb = next((v for v in sorted(VERBS, key=len, reverse=True) if said.startswith(v)), "")
    return VERBS[verb] + said[len(verb):] if verb else "do that"


def failed(said: str, problem: object) -> str:
    """What went wrong with the step called `said`. The assistant finds another way by itself, so it needs nothing from the person."""
    why = next((why for pattern, why in WHY if pattern.search(str(problem))), "")
    if why == "something is in front of it" and (m := re.search(r"“([^”]{2,60})[^”]*” (?:is in front there|(?:now )?covers)", str(problem))):
        why = f"“{m[1]}” is in front of it"
    if "did not allow" in str(problem) or "the user said" in str(problem):
        return "Not done, as you asked"
    if m := re.search(r"because “([^”]+)” already holds text that isn't yours", str(problem)):
        return f"Left your text in {_named(m[1].partition(' - ')[0], 40)} alone. Starting a new page instead"
    if "nothing was typed, because" in str(problem):
        return "The text is there already, so it wasn't typed again"
    if why.startswith("a second look"):
        return f"Held back: {why}. Checking again"
    does = _infinitive(said + " there" if said == "Clicking" else said)
    return f"Couldn't {does}{f': {why}' if why else ''}. Trying another way" if does != "do that" else "One step didn't work. Trying another way"


HUES = ((15, "red"), (42, "orange"), (68, "yellow"), (160, "green"), (195, "teal"), (255, "blue"), (290, "purple"), (335, "pink"), (361, "red"))


def colour(code: str) -> str:
    """A colour such as e07a1f in a word."""
    h, light, strong = colorsys.rgb_to_hls(*(int(code[i:i + 2], 16) / 255 for i in (0, 2, 4)))
    if strong < 0.12 or light < 0.07 or light > 0.95:
        return "black" if light < 0.2 else "white" if light > 0.9 else "grey"
    name = next(n for limit, n in HUES if h * 360 < limit)
    return "brown" if name == "orange" and light < 0.35 else f"dark {name}" if light < 0.3 else f"light {name}" if light > 0.75 else name


# what browsers put behind the name of a page
BROWSER = re.compile(r"(?: and \d+ more pages?)?(?: [-—–] (?:Profile \d+|Personal|Work|Person \d+))?(?: [-—–] (?:Microsoft\W* Edge|Google Chrome|Mozilla Firefox|Brave|Opera|Vivaldi))+”")


def finished(result: str) -> str:
    """What a step led to. The hints for the model that follow the first sentence are left out."""
    if m := re.match(r"(“.+?”) says, word for word:", result):  # the words themselves are for the model, and may be private
        part = re.search(r"\((?:That was|The end,) part (\d+) of (\d+)\)?", result[-120:])
        return f"Read {BROWSER.sub("”", m[1])}" + (f", part {part[1]} of {part[2]}" if part and part[2] != "1" else "")
    result = BROWSER.sub("”", re.sub(r"https?://[^\s,”]+", lambda u: _target(u[0]), result))
    if m := re.match(r"clicked the button without a name[^(]*(?:\(it looks like (“[^”]+”)\))?", result):
        return f"Clicked what looks like {m[1]}" if m[1] else "Clicked an icon without a name"
    result = re.sub(r"colours ([0-9a-f]{6})\b", lambda c: colour(c[1]), result).replace("with 0 things lined up and ", "with ")
    if m := re.match(r"asked Windows to open (.+?), but its window", result):
        return f"Waiting for {m[1]} to open"
    if result.startswith("dragged, but what changed"):
        return "Dragged, and something that was selected moved"
    if result.startswith("dragged, but nothing new"):
        return "Dragged, but nothing new shows in the picture there"
    if result.startswith("moved along the line"):
        return "The line didn't show up. Trying another way"
    if re.match(r"asked .+ to close, but it is still open", result):
        return result.split(" but ")[0][:1].upper() + result.split(" but ")[0][1:].rstrip(",") + ". It's still open"
    quoted: list[str] = []  # a name such as “6. Results” is no end of a sentence
    held = re.sub(r"“[^”]*”", lambda q: quoted.append(q[0]) or f"“{len(quoted) - 1}”", result)
    first = re.split(r"(?<=[^.])\. (?=[A-Z])|, and the message has left its box|; \d+ more match| \(it worked this time", held)[0]
    first = re.sub(r"“(\d+)”", lambda q: quoted[int(q[1])], first)
    first = re.sub(r"\s\((?:opening|cards|compare|closing|quote|points|steps|numbers|[a-z]+)\)(?= “)", "", first)  # the layout's own name
    first = re.sub(r"[A-Za-z]:\\[^,;:]*\\([^\\,;:]+)", r"\1", first)  # only the file's name
    return first[:1].upper() + first[1:]


def stuck(said: str, problem: str, window: str) -> str:
    """The question when it can't get on by itself."""
    why = next((why for pattern, why in WHY if pattern.search(problem)), "")
    where = _named(window.partition(" - ")[0] or window, 40)
    return (f"I tried several ways, but I can't {_infinitive(said) if said else 'get any further'}{f' in {where}' if where else ''}"
            f"{f', because {why}' if why else ''}. How should I go on?")


def circled(steps: list[str], window: str, plan: tuple[int, int]) -> str:
    """The honest end of a job that went round in circles. `steps` are its most common ones, as in “click “Insert””."""
    clicked = [m[1] for s in steps if (m := re.match(r"click (“.+”)$", s))][:3]
    acts = ([f"clicking {' and '.join(clicked)}"] if clicked else []) + (["typing"] if any(s.startswith("type") for s in steps) else []) \
        + (["undoing it again"] if "undo" in steps else [])
    where = _named(window.partition(" - ")[0] or window, 40)
    return (f"I went round in circles{f' in {where}' if where else ''}{f': {', '.join(acts)}' if acts else ''}. So I stopped, and it isn't finished. "
            + (f"{plan[0]} of {plan[1]} steps of my plan are done. " if plan[1] else "")
            + "The last bit may be half done, so please have a look. How should I go on?")


def same_answer(text: str, before: str) -> bool:
    """Does this say again what was just said?"""
    words, there = (re.findall(r"\w+", x.casefold()) for x in (text, before))
    return bool(words) and (words == there or len(words) > 4 and sum(w in there for w in words) >= 0.85 * len(words))


# What can be asked in each kind of program. “…” is where the person fills something in.
MAIL = ("Summarise this email", "Draft a reply, but don't send it", "Find the last email from …")
CHAT = ("Summarise this chat", "Draft a reply, but don't send it", "Find the message about …")
SHEET = ("Add up this column", "Make a chart from this table", "Explain this formula")
WRITING = ("Fix the spelling and grammar", "Make this shorter", "Save this as a PDF")
SLIDES = ("Add a slide about …", "Make the text on this slide shorter", "Save this as a PDF")
READING = ("Summarise this document", "Find where it mentions …", "Explain this page simply")
FILES = ("Find the newest file here", "Make a new folder called …", "Zip the selected files")
SHELL = ("Explain this output", "Go to the folder …", "Which program is using port …?")
CODE = ("Explain this error", "Find where … is used", "Explain this file")
PAINT = ("Draw a house with a tree", "Make this picture half the size", "Write … on the picture")
MAPS = ("Show me the way from here to …", "Find a restaurant near …", "Zoom in on …")
VIDEO = ("Pause the video", "Turn on the subtitles", "Make it full screen")
WEB = ("Summarise this page", "Find … on this page", "Show me where to click to …")
START = ("Open …", "Put two windows side by side", "Show me how to …")

PROGRAMS = {"excel.exe": SHEET, "winword.exe": WRITING, "powerpnt.exe": SLIDES, "notepad.exe": WRITING, "notepad++.exe": WRITING, "wordpad.exe": WRITING,
            "code.exe": CODE, "devenv.exe": CODE, "pycharm64.exe": CODE, "idea64.exe": CODE, "cursor.exe": CODE, "mspaint.exe": PAINT,
            "acrobat.exe": READING, "acrord32.exe": READING, "sumatrapdf.exe": READING, "vlc.exe": VIDEO,
            "outlook.exe": MAIL, "olk.exe": MAIL, "thunderbird.exe": MAIL}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
SITES = ((re.compile(r"\bgmail\b|\boutlook\b|\bmail\b|\binbox\b", re.I), MAIL), (re.compile(r"google sheets|\bexcel\b", re.I), SHEET),
         (re.compile(r"google docs|\bword\b.*(?:online|microsoft)", re.I), WRITING), (re.compile(r"google slides|\bpowerpoint\b", re.I), SLIDES),
         (re.compile(r"google maps|\bmaps?\b.*bing", re.I), MAPS), (re.compile(r"\byoutube\b|\bvimeo\b", re.I), VIDEO),
         (re.compile(r"\.pdf\b", re.I), READING))


def examples(win: Window | None) -> tuple[str, ...]:
    """Three things to ask that make sense in this window. Goes by the program and its title, on this PC only."""
    if not win or not win.hwnd:
        return START
    program = win.process.lower()
    if program == "explorer.exe":
        return FILES if win.cls == "CabinetWClass" else START  # the desktop and the taskbar belong to it as well
    if program in PROGRAMS:
        return PROGRAMS[program]
    if program in BROWSERS:
        return next((asks for title, asks in SITES if title.search(win.title)), CHAT if safety.is_messaging(win) else WEB)
    return SHELL if safety.is_shell(win) else CHAT if safety.is_messaging(win) else START
