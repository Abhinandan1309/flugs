"""A checklist for long jobs. The model writes it, the app keeps it in view, and "done" is not believed while parts are open."""
from __future__ import annotations

import re

MOST, FACTS = 40, 60
GO_ON = re.compile(r"^\W*(?:please |now |ok(?:ay)? |yes,? )*(?:continue|carry on|go on|keep going|resume|finish (?:it|the rest|that|what you)|pick up where)\b", re.I)

# the person wants something undone that was done for them. A plain “undo” is a command of its own
TAKE_BACK = re.compile(
    r"(?<!don't )(?<!don’t )(?<!do not )(?<!never )\b(?:undo|revert|roll (?:it|that|this|everything) back|"
    r"(?:take|put|change|switch|set|turn|move) (?:it|that|this|them|those|these|everything|things|all of (?:it|that)) back(?! (?:on|off|up|home|together|to (?:me|him|her|them|us|sleep|work))\b)|"
    r"(?:back )?(?:to )?(?:how|the way) (?:it|they|things|everything) (?:was|were)(?: before)?|as (?:it|they) (?:was|were) before|"
    r"i (?:said|told you|gave you|asked for) (?:(?:it|that|this|something|you) )?(?:the )?wrong(?:ly)?|(?:that|it) was my mistake|"
    r"i didn(?:'|’)t mean (?:that|it|to))\b", re.I)
HOW_BACK = ("TAKE BACK (from the app): the user wants something undone that you did. Go through your own steps above, newest first, and take back only what "
            "they mean. In the same program press ctrl+z as often as needed, but only if nothing else was done there since. Otherwise put the old value "
            "back (it is given as: it held … before), or move or rename the file back, or untick the box. Look after each one, and leave alone "
            "what the user did. Something just sent may still have an Undo or Unsend button. What can't be taken back, such as something that was "
            "sent, paid or saved over, name plainly in your answer. If they also said what they want instead, do that afterwards.")


def _texts(value: object) -> list[str]:
    value = value if isinstance(value, list) else [value]
    return [t for t in (" ".join(str(v).split())[:300] for v in value if isinstance(v, (str, int, float)) and not isinstance(v, bool)) if t]


class Plan:
    def __init__(self) -> None:
        self.steps: list[list] = []  # what, and whether it is done
        self.facts: list[str] = []  # found on the way and needed later
        self.doubted = False  # "done" has been held back once for what is open
        self.requests = Requests()  # what the user asked for, kept apart

    def __bool__(self) -> bool:
        return bool(self.steps or self.facts or len(self.requests) > 1)

    def apply(self, action: dict) -> tuple[bool, str]:
        """Change the plan as the model asks. Whether that changed anything, and what came of it."""
        before = repr((self.steps, self.facts))
        wrong = []
        if new := _texts(action["steps"]) if "steps" in action else []:
            finished = {s.casefold() for s, done in self.steps if done}
            self.steps = [[s, s.casefold() in finished] for s in new[:MOST]]
        for s in _texts(action["add"]) if "add" in action else []:
            if len(self.steps) < MOST and s.casefold() not in {x.casefold() for x, _ in self.steps}:
                self.steps.append([s, False])
        for name, to in (("undo", False), ("done", True)):
            for t in _texts(action[name]) if name in action else []:
                n = int(t) if t.isdigit() else next((i for i, (s, _) in enumerate(self.steps, 1) if s.casefold() == t.casefold()), 0)
                if 1 <= n <= len(self.steps):
                    self.steps[n - 1][1] = to
                else:
                    wrong.append(t)
        drop = {int(t) for t in _texts(action["drop"]) if t.isdigit()} if "drop" in action else set()
        self.steps = [s for i, s in enumerate(self.steps, 1) if i not in drop]
        for fact in _texts(action["keep"]) if "keep" in action else []:
            if fact not in self.facts:
                self.facts = [*self.facts, fact][-FACTS:]
        changed = repr((self.steps, self.facts)) != before
        if changed:
            self.doubted = False
        return changed, f"there is no step {', '.join(wrong)}" if wrong else ""

    def caught_up(self, now: "Plan") -> None:
        """This is how the plan was a while ago. Whatever was finished or found since then counts here too."""
        ticked, over = {s.casefold() for s, done in now.steps if done}, {t for t, done in now.requests.items if done}
        self.steps = [[s, done or s.casefold() in ticked] for s, done in self.steps or now.steps]
        self.facts = [*self.facts, *(f for f in now.facts if f not in self.facts)][-FACTS:]
        for item in self.requests.items:
            item[1] = item[1] or item[0] in over

    @property
    def count(self) -> tuple[int, int]:
        return sum(done for _, done in self.steps), len(self.steps)

    def news(self, before: list[tuple[str, bool]]) -> list[str]:
        """What has changed since `before`, in words for the person."""
        was, steps = dict(before), [tuple(s) for s in self.steps]
        fresh, gone = [s for s, _ in steps if s not in was], [s for s in was if s not in dict(steps)]
        out = []
        if fresh and not before:
            out.append("Plan: " + "  ".join(f"{i}. {s}" for i, s in enumerate(fresh, 1)))
        elif fresh:
            out.append("Added to the plan: " + "; ".join(fresh))
        if gone:
            out.append("Taken out of the plan: " + "; ".join(gone))
        if ticked := [s for s, done in steps if done and not was.get(s)]:
            out.append("Step finished: " + "; ".join(ticked))
        if again := [s for s, done in steps if not done and was.get(s)]:
            out.append("Not finished after all: " + "; ".join(again))
        return out

    def ticked(self) -> int:
        """How much is done, to tell whether a long job gets on."""
        return self.count[0] + self.requests.count[0] + len(self.facts)

    @property
    def unfinished(self) -> bool:
        """Whether there is something to go on with later."""
        return bool(self.open() or len(self.requests) > 1 and self.requests.open())

    def open(self) -> list[str]:
        return [f"{i}. {s}" for i, (s, done) in enumerate(self.steps, 1) if not done]

    def doubt(self) -> str:
        """Why "done" can't be right yet. Once for each state of the plan. A last step often ends together with the job."""
        left = self.open()
        if self.doubted or not left or len(left) == 1 and self.steps[-1][1] is False and len(self.steps) > 1:
            return ""
        self.doubted = True
        return "your plan still has " + "; ".join(left[:6]) + (f" and {len(left) - 6} more" if len(left) > 6 else "") \
            + ". Do what is left, and tick or drop what is finished or no longer needed"

    def tell(self) -> list[str]:
        """The plan as the model sees it, each time."""
        lines = self.requests.tell()
        if self.steps:
            lines.append("Your plan: " + "  ".join(f"[{'x' if done else ' '}] {i}. {s}" for i, (s, done) in enumerate(self.steps, 1)))
        if self.facts:
            lines.append("Facts you kept: " + " | ".join(self.facts))
        return lines


# words that change or complete what was said before, rather than ask for something new
CORRECTS = re.compile(
    r"^\W*(?:no\b|nope|not that|wait\b|sorry|actually|i mean(?:t)?\b|instead|rather|make (?:it|that|them)\b|change (?:it|that|them) to\b|"
    r"use .{1,40} instead|(?:it|that)(?:'|’)?s (?:not |wrong)|and\b(?! (?:also|then|after)\b)|or\b|but\b|with\b|to\b|for\b|from\b|the\b|a\b|an\b|in\b|on\b|at\b)|"
    r"\binstead(?: of\b.*)?\W*$", re.I)
ASKS = re.compile(
    r"^\W*(?:(?:please|now|ok(?:ay)?|hey|also|and|then|next|after (?:that|this)|when (?:that|this|you).{0,30}?(?:done|finished),?|one more thing|another thing|"
    r"meanwhile|first|before that|can you|could you|would you|will you|i(?:'d| would) like (?:you )?to|i (?:want|need) (?:you )?to|let(?:'|’)?s|go and|go ahead and|just|"
    r"in the meantime|by the way|at the same time|flugs)\b\W*)*"
    r"(?:open|close|send|email|e-mail|mail|message|text|tell|reply|answer|forward|write|type|draft|make|create|add|put|fill|book|reserve|schedule|set|"
    r"move|copy|rename|delete|remove|find|search|look|check|read|show|list|compare|summari[sz]e|download|upload|save|print|export|import|convert|run|start|"
    r"restart|stop|deploy|build|install|update|change|edit|fix|format|sort|filter|draw|play|pause|mute|turn|switch|go|get|take|share|post|approve|reject|"
    r"submit|cancel|order|buy|pay|call|join|remind|note|record|translate|count|calculate|work out|collect|gather|organi[sz]e|clean|watch|wait|"
    r"what|what(?:'|’)?s|who|when|where|which|why|how|is|are|do|does|did)\b", re.I)
SHARED = re.compile(r"\b(?:same|too|as well|both|also|it|that|this|them|those|these|again|everyone|each)\b", re.I)

REFERS = re.compile(r"\b(?:it|that|this|them|those|these|one|ones|both|either|neither|another way|yourself|instead)\b(?! (?:the|a|an|my|our|is|are|was|were|has|have) )", re.I)

# “and put the review in my calendar” is a wish of its own, but “and make it bold” goes with the one before
AND_ALSO = re.compile(r"^\W*and\b", re.I)
BOTH = re.compile(r"^\W*(?:and|also|then|after (?:that|this))\b", re.I)  # what the guide tells people to say when both are wanted

CORRECTION_WORD = re.compile(r"^\W*(?:(?:no|nope|sorry|wait|actually|oops|and|but)\b\W*)+", re.I)

KINDS = [re.compile(p, re.I) for p in (  # values that can take each other's place, the most telling first
    r"[\w.+-]+@[\w-]+\.\w+", r"\b\d{1,2}(?::\d\d| ?[ap]\.?m\b)|\b(?:noon|midnight|o'clock)\b",
    r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tomorrow|tonight|yesterday|next week)\b",
    r"\b(?:january|february|march|april|june|july|august|september|october|november|december)\b",
    r"[$€£₹]\s?\d|\b\d[\d,.]*\s?(?:dollars|euros|pounds|rupees|usd|eur|inr|%|percent)", r"\broom \w+", r"\.(?:docx?|xlsx?|pptx?|pdf|txt|csv)\b")]


# said about something finished, and meaningless without it
CHANGES_IT = re.compile(r"^\W*(?:(?:no|nope|sorry|wait|actually|oops)\b\W*)*(?:make (?:it|that|them)\b|change (?:it|that|them) to\b|i mean(?:t)?\b|not that\b|use .{1,40} instead\W*$)", re.I)


# Words that say nothing by themselves, such as “bigger”, “in blue” or “the other one”. Anything else is something new:
# taking “tickets for tonight” for a part of the drawing before it once brought that drawing back.
PIECE = re.compile(r"^\W*(?:please\W+)?(?:(?:no|not|nope|wait|sorry|actually|instead|only|both|neither|all of|none of|same|again)\b"
                   r"|(?:in|on|at|to|from|with|without|under|below|above|next to|beside|behind|inside|before|after|by|until|for|about|regarding|because|so that)\b"
                   r"|(?:the |that |this |an? )?(?:other|first|second|third|last|next|previous|left|right|top|bottom|upper|lower|big|small|old|new)\w*(?: \w+)?\W*$"
                   r"|(?:\w+ )?(?:bigger|smaller|larger|longer|shorter|higher|lower|wider|narrower|darker|lighter|brighter|faster|slower|more|less|fewer|thicker|thinner)\b"
                   r"|(?:\d[\d.,:/ ]*|one|two|three|four|five|six|seven|eight|nine|ten)\b(?: \w+){0,2}\W*$|(?:it|its|it's|that|this|those|these|they|them|he|she)\b|[^,;]{1,40}[,;]? not (?:\S+ ?){1,3}\W*$)", re.I)


def is_piece(text: str) -> bool:
    """Whether these words only make sense together with what was asked before them."""
    return bool(CORRECTS.search(text) or PIECE.match(text) and not ASKS.search(text) and len(text.split()) < 9)


class Requests:
    """What the user has asked for and hasn't got yet. One request needs no list. With several, each stays in view until the
    model says that this one is finished, so that none is forgotten and none is taken for another."""

    def __init__(self) -> None:
        self.items: list[list] = []  # what they said, and whether that is finished
        self.doubted = False
        self.waits: tuple[int, str] | None = None  # the request that waits for the user's answer, and to what
        self.later: list[tuple[list, int]] = []  # requests put aside for a newer one until they say “continue”, and in which go

    def __len__(self) -> int:
        return len(self.items)

    def hear(self, text: str, answer: bool = False, question: str = "", former: list[str] | None = None) -> None:
        """Words that only answer, correct or complete belong to the request before. The rest is something new.
        `answer` is whether a `question` is open. People don't always answer it: they may ask for something else first.
        `former` is what they asked for in the job before this one."""
        text = " ".join(text.split())
        self.doubted = False
        more = self._one_more(text)
        fits = self._fitting(text, question if answer else "") if CORRECTS.search(text) and not more else None
        waits, question = self.waits, self.waits[1] if self.waits else question
        if self.items and more:
            self.items = [*self.items, [text[:1500], False]][-MOST:]
        elif waits and fits is None and not self.beside(text, question) and not (ASKS.search(text) and not REFERS.search(text) and len(text.split()) > 4):
            self.items[waits[0] - 1][0] = f"{self.items[waits[0] - 1][0]} … {text}"[-1500:]
            self.waits = None
        elif fits is not None:
            self.items[fits][0] = f"{self.items[fits][0]} … {text}"[-1500:]
            self.items[fits][1] = False  # it has to be put right, even if it was finished
            self.later = [x for x in self.later if x[0] is not self.items[fits]]  # and they want it now
        elif self.items and answer and not self.beside(text, question):
            # it belongs to what the question was about, which can't be something that was finished before
            n = (self.now() or [len(self.items)])[-1] - 1
            self.items[n][0] = f"{self.items[n][0]} … {text}"[-1500:]
            self.items[n][1] = False
        elif self.items and is_piece(text):
            self.items[-1][0] = f"{self.items[-1][0]} … {text}"[-1500:]
            self.items[-1][1] = False  # it has to be put right, even if it was finished
        else:
            if not self.items and former and (about := self._about(text, former)):
                text = f"{about[-700:]} (done before) … {text}"  # “no, make it Friday” says nothing by itself once other requests join it
            self.items = [*self.items, [text[:1500], False]][-MOST:]

    @staticmethod
    def _one_more(text: str) -> bool:
        return bool(AND_ALSO.match(text) and len(text.split()) > 5 and ASKS.search(text) and not REFERS.search(text))

    def concerning(self, text: str, which: object = None) -> int:
        """The number of the open request that a question is about: the one it names, or else the one it shares most words with.
        If none, the first, as that is the one under way."""
        from .fits import DULL, has, tokens
        left = self.now()
        if (named := self.meant(which)) and named[0] in left:
            return named[0]
        asked = tokens(text) - DULL
        return max(left, key=lambda n: (sum(has(w, asked) for w in tokens(self.items[n - 1][0]) - DULL if len(w) > 3), -n), default=0)

    @staticmethod
    def _about(text: str, former: list[str]) -> str:
        """Which finished request the first words of a new job correct, if they do."""
        if len(text.split()) > 12 or "?" in text or not CORRECTS.search(text):
            return ""
        kind = next((k for k in KINDS if k.search(text)), None)
        same = next((t for t in reversed(former) if kind.search(t)), "") if kind else ""
        if CHANGES_IT.search(text):
            return same or former[-1]
        return "" if ASKS.search(CORRECTION_WORD.sub("", text)) else same

    def _fitting(self, text: str, question: str) -> int | None:
        """Which request a correction such as “no, make it Monday” is about: the newest that has a day in it, even if
        others came after it. None if no value tells."""
        kind = next((k for k in KINDS if k.search(text)), None)
        if len(self.items) < 2 or kind is None or question and kind.search(question):
            return None
        return next((i for i in range(len(self.items) - 1, -1, -1) if kind.search(self.items[i][0])), None)

    @staticmethod
    def beside(text: str, question: str) -> bool:
        """Is this a request of its own rather than the answer? A wrong yes does little harm: both stay in the list."""
        from .fits import DULL, has, tokens
        if len(text.split()) < 5 or CORRECTS.search(text) or not ASKS.search(text) or REFERS.search(text):
            return False
        asked = tokens(question) - DULL if "?" in question else set()  # “please sign in” isn't answered with a wish
        return not any(len(w) > 3 and has(w, asked) for w in tokens(text) - DULL)

    def open(self) -> list[int]:
        return [i for i, (_, done) in enumerate(self.items, 1) if not done]

    def aside(self) -> list[int]:
        """The open ones that wait until the user says “continue”."""
        ids = {id(item) for item, _ in self.later}
        return [n for n in self.open() if id(self.items[n - 1]) in ids]

    def now(self) -> list[int]:
        """The open ones that are to be done now."""
        wait = set(self.aside())
        return [n for n in self.open() if n not in wait]

    def put_aside(self, numbers: list[int]) -> None:
        go = max((g for _, g in self.later), default=0) + 1
        self.later = [*self.later, *((self.items[n - 1], go) for n in numbers if n not in self.aside())]

    def resume(self) -> None:
        """“Continue”: if nothing else is open, what was put aside last counts again."""
        if not self.now() and (wait := set(self.aside())):
            ids = {id(self.items[n - 1]) for n in wait}
            last = max(g for item, g in self.later if id(item) in ids)
            self.later = [x for x in self.later if x[1] != last]

    @property
    def count(self) -> tuple[int, int]:
        return len(self.items) - len(self.open()), len(self.items)

    def meant(self, which: object) -> list[int] | None:
        """The numbers in “for”. None if it doesn't say, or says something that can't be."""
        if isinstance(which, str) and which.strip().casefold() in ("all", "both", "everything"):
            return self.open()
        numbers = [int(m) for t in _texts(which) for m in re.findall(r"\d+", t)] if which is not None else []
        return [n for n in dict.fromkeys(numbers) if n <= len(self.items) and n] or None

    def finish(self, numbers: list[int]) -> None:
        for n in numbers:
            self.items[n - 1][1] = True
        if self.waits and self.waits[0] in numbers:
            self.waits = None
        self.doubted = False

    def next(self, besides: int = 0) -> str:
        """What there is to go on with, or nothing."""
        waiting = self.waits[0] if self.waits else 0
        left = sorted((n for n in self.now() if n != besides), key=lambda n: n == waiting) if len(self.items) > 1 else []
        if not left:
            return ""
        return f"{left[0]} (“{self.items[left[0] - 1][0][:100]}”)" + (
            f". You asked the user about it: “{self.waits[1][:200]}” They haven't answered. Look whether it still needs that, as they may have done it "
            "on the screen. If it does, ask again, and the app waits" if left[0] == waiting else "")

    def sort(self, text: str, way: str, of: object = None) -> int:
        """Puts the user's words where the model says they belong. Returns which request that is."""
        text = " ".join(text.split())
        self.doubted = False
        if way == "part" and self.items:
            n = (self.meant(of) or [(self.now() or [len(self.items)])[-1]])[0]
            self.items[n - 1] = [f"{self.items[n - 1][0]} … {text}"[-1500:], False]
            return n
        self.items = [*self.items, [text[:1500], False]][-MOST:]
        return len(self.items)

    def doubt(self) -> str:
        """Why everything can't be done yet. Said once, until something changes."""
        left, aside = self.now(), self.aside()
        if len(self.items) < 2 or not left or len(left) < 2 and not aside or self.doubted:
            return ""
        self.doubted = True
        if len(left) == 1:
            return (f'the user asked for “{self.items[left[0] - 1][0][:100]}” in the place of what is still open before it. If that is finished, say done with '
                    f'"for":{left[0]}, and leave the older ones')
        return ("the user asked for several things, and you haven't said that these are finished: "
                + "; ".join(f"{n}. “{self.items[n - 1][0][:100]}”" for n in left[:8])
                + '. Finish each one that is still open. If all of them are done, say done with "for":"all"')

    def tell(self) -> list[str]:
        if len(self.items) < 2:
            return []
        waiting, aside = self.waits[0] if self.waits else 0, self.aside()
        return ["The user asked for several separate things: "
                + "  ".join(f"[{'x' if done else ' '}] {i}. {t[:300]}" + " (waits for the user's answer)" * (i == waiting)
                            + " (put aside: leave it until the user says continue)" * (i in aside) for i, (t, done) in enumerate(self.items, 1)),
                'Keep them apart: each has its own people, files and values. As soon as one is finished, say so with its number, '
                'such as {"do":"done","for":1,"text":"..."}, and go straight on with the next that they still want in the same reply. Use "for":"all" once everything is finished.']

    def mixed(self, place: str, text: str) -> str:
        """Is something that belongs to one request about to go to the person of another?"""
        if len(self.items) < 2:
            return ""
        from .fits import DULL, has, names, tokens
        said = [t for t, _ in self.items]
        where, wrote = tokens(place), tokens(text)
        people = [{w for person in names(t) for w in person} for t in said]
        owners = [i for i, own in enumerate(people) if any(has(w, where) for w in own)]
        if len(owners) != 1 or SHARED.search(said[owners[0]]):
            return ""
        to = owners[0]
        telling = [{w for w in tokens(t) - DULL - own if len(w) > 3 or w.isdigit() and len(w) > 1} for t, own in zip(said, people)]
        score = [sum(has(w, wrote) for w in own - set().union(*(o for j, o in enumerate(telling) if j != i))) for i, own in enumerate(telling)]
        best = max(range(len(said)), key=score.__getitem__)
        if best == to or score[to] or score[best] < 2:
            return ""
        return f"what you wrote belongs to request {best + 1} (“{said[best][:80]}”), but this goes to the person in request {to + 1} (“{said[to][:80]}”)"
