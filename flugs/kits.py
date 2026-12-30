"""The instructions for one kind of work, given to the model only when that work is at hand.

Everything used to be sent with every request, and it had grown to three times what it once was. A model that has to
keep forty rules in mind follows each of them less well. So there is a small core, and these come with it when the
request, or the program in front, calls for them. The model can also ask for one with {"do":"guide"}.
"""
from __future__ import annotations

import re

# What belongs to each: how its lines in the full instructions begin. Long enough that a rule of the user's own, such as “In Excel, …”, stays in the core
LINES = {
    "sheets": ("- In Excel,",),
    "drawing": ("- To draw a picture",),
    "3d": ("- In 3D, simulation",),
    "teaching": ("- When the user wants to be shown",),
}
WORDS = {
    "sheets": r"\bexcel\b|\bxlsx?\b|\bcsv\b|spread ?sheet|\bsheets?\b|work ?book|pivot|\bcharts?\b|\bcolumns?\b|\brows?\b|formula|\bcells?\b|\btotals?\b",
    "drawing": r"\bpaint\b|\bdraw|sketch|doodle|\bpainting\b",
    "3d": r"\b3 ?d\b|rotat|\bax[ie]s\b|simulat|\bscene\b|timeline|\brender|\bcamera\b|top view|front view|side view",
    "teaching": r"\bteach|show me|\bhow (?:do|can|to|does|would)\b|guide me|walk me|\blearn\b|\bhelp me (?:with|understand)|where (?:is|are|do|can)\b|step by step",
}
BY_EYE = {"drawing", "marking", "3d"}  # work whose places have to be judged on the picture itself
FOUND = {name: re.compile(words, re.I) for name, words in WORDS.items()}
PROGRAMS = {"excel.exe": "sheets"}
TITLES = ((re.compile(r"\.xls[xm]?\b|\bexcel\b|google sheets", re.I), "sheets"),)
GUIDE = ('{"do":"guide","for":"drawing"}             get the instructions for one kind of work before you begin it, if they aren\'t here yet: sheets (Excel), '
         "drawing, 3d (also video timelines), teaching")


def wanted(request: str, window=None) -> set[str]:
    """What this request, or the program in front, is likely to need. One too many does no harm."""
    out = {name for name, words in FOUND.items() if words.search(request)}
    if window is not None:
        if kit := PROGRAMS.get(window.process.lower()):
            out.add(kit)
        from .executor import is_paper
        out |= {"drawing"} if is_paper(window) else set()
        out |= {kit for title, kit in TITLES if title.search(window.title)}
    return out


def split(text: str) -> tuple[str, dict[str, list[str]]]:
    """The full instructions as the core, and what belongs to each kind of work."""
    special = {start for starts in LINES.values() for start in starts}
    core, kits, lines = [], {name: [] for name in LINES}, text.split("\n")
    for line in lines:
        if not any(line.startswith(s) for s in special):
            core.append(line)
            continue
        for name, starts in LINES.items():
            if line.startswith(starts):
                kits[name].append(line)
    for i, line in enumerate(core):
        if line.startswith(('{"do":"plan"', "plan ")):
            core.insert(i, GUIDE)
            break
    return "\n".join(core), kits


def add(core: str, kits: dict[str, list[str]], names) -> str:
    """At the end, so that the server can go on using what it has already read of the core."""
    seen, out = set(), []
    for name in (n for n in LINES if n in names):
        new = [x for x in kits[name] if x not in seen]
        seen.update(new)
        out.append(f"For {name}:\n" + "\n".join(new))
    return core + ("\n\n" + "\n\n".join(out) if out else "")
