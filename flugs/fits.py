"""Does a step fit what the person asked for? The wrong person, the wrong file, something nobody asked for.

It only compares words, so it costs nothing and can be wrong. So a doubt goes back to the model once. If the model
means it, the step goes on, and the card that announces it says what looks wrong. Only what the person ruled out
(“but don't send it”) is refused every time.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .plan import TAKE_BACK
from .values import plain

UNSURE = "which may be a program"  # Explorer didn't say what it is

# What has to be in the request for each kind of step that can't be taken back.
AFTER = r"(?:^|[.,;:!?]\s*|\b(?:and|then|to|please|you|just|also|now|or|i'll|i will|let's)\s+)"
ASKS_FOR = {
    "send": re.compile(r"\b(?:send|reply|respond|post|publish|tweet|forward|share|invite|submit|notify|inform|comment|write|draft|compose|"
                       r"answer|dm|ping|thank|remind|rsvp|contact|apply|congratulate|wish|(?:re)?schedul\w*|cancel|meeting|appointment|say\s[^.]{1,60}?\bto|"
                       r"let \w+(?: \w+)? know)\b|"
                       + AFTER + r"(?:tell|ask|text|message|e-?mail|mail|whatsapp|slack|chat)\b(?!\s+(?:me|us|app|window)\b)", re.I),
    "delete": re.compile(r"\b(?:delete|remove|erase|discard|empty|clean|clear|wipe|trash|bin|get rid|throw|purge|uninstall|reset|"
                         r"free up|without saving|(?:don'?t|do not|no need to) save|replace|overwrite)\b", re.I),
    "pay": re.compile(r"\b(?:pay|buy|purchase|order|checkout|check out|transfer|donate|withdraw|bid|book|subscribe|renew|top up)\b", re.I),
}
ASKS_FOR["install"] = re.compile(r"\b(?:install|set ?up|add|get|update|upgrade|download|extension|plug-?in|run)\b", re.I)
ASKS_FOR["subscribe"] = re.compile(r"\b(?:subscri\w*|unsubscri\w*|sign (?:me )?(?:up|out)|trial|renew|newsletters?|mailing list|stop (?:the |these |getting ))", re.I)
ASKS_FOR["share"] = re.compile(r"\b(?:authori\w*|connect|link|log ?in|sign ?in|shar\w*|access|invit\w*|public|permissions?|give|let|add|grant|allow|everyone|anyone)\b", re.I)
ASKS_FOR["connect"] = re.compile(r"\b(?:connect\w*|reconnect|remote|rdp|log ?(?:me )?in(?:to)?|open|access|session)\b", re.I)
ASKS_FOR["restart"] = re.compile(r"\b(?:restart|reboot|shut ?down|shut|turn (?:it |the \w+ )?off|log ?off|sign out|update)\b", re.I)
ASKS_FOR["power"] = re.compile(r"\b(?:restart|reboot|shut ?down|shut|turn (?:it |(?:the|my|this) \w+ )?off|switch (?:it |(?:the|my|this) \w+ )?off|power (?:it |(?:the|my|this) \w+ )?off|log ?(?:me )?off|sign (?:me )?out|sleep|hibernate|suspend)\b", re.I)
ASKS_FOR["end"] = re.compile(r"\b(?:stop|kill|end|terminate|cancel|free|close|quit|restart|reboot|bounce|take down|bring down|scale|shut ?down)\b", re.I)
ASKS_FOR["release"] = re.compile(r"\b(?:publish|release|deploy|apply|upload|push|ship|roll ?out|provision|create)\b", re.I)
ASKS_FOR["fetch"] = re.compile(r"\b(?:install|download|set ?up|script|run|update)\b", re.I)
ANYWAY = re.compile(r"\b(?:anyway|regardless|no matter what|don'?t (?:care|bother|worry)|nothing (?:to save|important))\b", re.I)
DISCARDS = re.compile(r"without saving|(?:don'?t|do not|no need to|not) (?:bother to )?sav|discard|throw|\blose\b|delete|scratch|force", re.I)

NOT = r"(?:don'?t|do not|never|without|not to|no need to|but not)\s+(?:actually |yet |ever )?"
OTHERWISE = r"(?!\s+(?:it |this |that |them |anything |the \w+ )?(?:to|twice|again|as|with|from|too)\b)"
RULED_OUT = {
    "send": re.compile(NOT + r"(?:send|post|publish|submit|reply)(?:ing)?\b" + OTHERWISE, re.I),
    "delete": re.compile(NOT + r"(?:delete|remove|erase|discard|overwrite|replace)(?:ing)?\b" + OTHERWISE, re.I),
    "pay": re.compile(NOT + r"(?:pay|buy|purchase|order|check ?out|book)(?:ing)?\b" + OTHERWISE, re.I),
    "submit": re.compile(NOT + r"(?:submit|apply|register|book|reserve|approve|reject)(?:t?ing)?\b" + OTHERWISE, re.I),
    "install": re.compile(NOT + r"install(?:ing)?\b" + OTHERWISE, re.I),
    "power": re.compile(NOT + r"(?:shut ?down|shutting down|restart|reboot|turn (?:it )?off|sign out|log ?off)(?:ing)?\b" + OTHERWISE, re.I),
}
ALL_OF_IT = {"it", "this", "that", "them", "these", "those", "anything", "any", "one", "yet", "now", "just", "for", "me", "to", "the", "a", "an", "my", "our", "of", "i", "we",
             "you", "here", "there", "today", "e", "mail", "email", "message", "reply", "form", "order", "payment", "request", "out", "off", "in", "is", "first", "right"}
GO_ON = re.compile(r"\b(?:go ahead|do it|yes|ok|okay|carry on|continue|confirm)\b", re.I)
STANDING = re.compile(r"\b(?:from now on|whenever|every time|each time|always)\b", re.I)
FOLLOWS = re.compile(r"\b(?:it|that|this|them|again|instead|also|same|too|one)\b", re.I)
REPEATS = re.compile(r"\b(?:twice|again|times|each|every|all|both|whenever|resend|repeat)\b", re.I)

# Commands that lose something, and which words ask for them.
# Where a command begins: on every line, also one sent to another machine and one that another command starts
START = (r"(?:(?:^|[;&|({\n]|\)\s*(?=do\s))\s*(?:(?:time|nohup|env|exec|command|start|call|do|then|else|if\s+(?:not\s+)?exist\s+\S+|\w+=\S*)\s+)*|\bsudo\s+(?:-\S+\s+)*|\bssh\s+\S+\s+['\"]?|"
         r"\bxargs\s+(?:-\S+\s+(?:\d+\s+)?)*|\s-(?:exec|ok)(?:dir)?\s+|\bcmd(?:\.exe)?\s+/[ck]\s*['\"]?|\b(?:powershell|pwsh)(?:\.exe)?\s[^\n]*?-c(?:ommand)?\s+['\"&{\s]*|\b(?:ba|z)?sh\s+-\w*c\s+['\"]?)")
HARSH = [
    ("restart", re.compile(r"\bshutdown\b(?!\s+/a)|\b(?:restart|stop)-computer\b|\blogoff\b|" + START + r"(?:reboot|poweroff|halt)\b|"
                           r"\bsystemctl\s+(?:reboot|poweroff|halt)\b", re.I)),
    ("fetch", re.compile(r"\b(?:iex|invoke-expression)\b|\|\s*(?:sudo\s+)?(?:ba|z)?sh\b", re.I)),
    ("delete", re.compile(
        START + r"(?:rm|del|erase|rmdir|rd|ri|unlink|format(?:\.com)?\s+[a-z]:|mkfs\S*|diskpart|cipher\s+/w)(?=\s|$)|"
        r"\b(?:remove|clear|uninstall|reset|initialize)-(?!host\b|variable\b|history\b)\w+|\bformat-volume\b|\breg(?:\.exe)?\s+delete\b|\bsc(?:\.exe)?\s+delete\b|"
        r"\bgit\s+(?:reset\s+--hard|clean\s+-\w*[fd]|push\s.*(?:-f\b|--force)|checkout\s+(?:--\s|\.)|restore\s+(?!--staged)|branch\s+-D|stash\s+(?:drop|clear))|"
        r"\bterraform\s+destroy\b|\bfind\s.*\s-delete\b|" + START + r"truncate\s|\bflush(?:all|db)\b|\bcompose\s.*\bdown\s.*(?:-v\b|--volumes)|"
        r"(?<!echo \")(?<!echo ')\bdrop\s+(?:table|database|schema)\b|\btruncate\s+table\b|\bdelete\s+from\b|\bvssadmin\s+delete\b|"
        r"\b(?:docker|kubectl|helm|podman)\s+(?:\w+\s+)?(?:rm|rmi|prune|delete|uninstall)\b|\bdd\s+if=|\s--delete\b|\bnet\s+user\s.*/delete|"
        r"\bdiskpart\b", re.I)),
    # what is running for someone, perhaps for others too, such as a model server
    ("end", re.compile(
        r"\b(?:stop-process|stop-service|restart-service)\b|\btaskkill\b(?!\s+/\?)|" + START + r"(?:kill|pkill|killall|scancel|skill)\s+(?!--help|-l\b)\S|"
        r"\b(?:systemctl|service)\s+(?:\S+\s+)?(?:stop|restart|disable|kill)\b|\b(?:docker|podman)\s+(?:container\s+|compose\s+(?:-\S+\s+\S+\s+)?)?(?:stop|kill|restart|down)\b|"
        r"\bnet\s+stop\b|\bsc(?:\.exe)?\s+stop\b|\btmux\s+kill-|\bkubectl\s+(?:scale\s.*--replicas[= ]0\b|drain|cordon|rollout\s+(?:restart|undo))|"
        r"\bray\s+stop\b", re.I)),
    ("release", re.compile(r"\b(?:npm|yarn|pnpm|cargo|poetry|uv)\s+publish\b|\btwine\s+upload\b|\bterraform\s+apply\b|\bhelm\s+(?:install|upgrade)\b|"
                           r"\bkubectl\s+(?:apply|replace)\b", re.I)),
]

WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
DULL = set("""the and for that this with from about into onto open file files folder document email emails mail message messages chat reply send
write tell ask say saying please can you could would will her his him them our your new last latest first second next find click select delete remove
permanently show what when where which who are was were has have not but then also just all any one two its it's yes see read look get let know make put
save close copy move rename old go use name named called page tab window windows app settings""".split())
NOBODY = DULL | set("""me my mine us we a an i to of in on at back up everyone everybody someone anybody all team group channel boss manager client
customer support staff office colleague colleagues friend sister brother mother father mom mum dad wife husband people person there here if how
him she he they sender recipient whole downloads documents desktop pictures trash bin drive onedrive printer slack teams whatsapp gmail outlook linkedin twitter facebook instagram reddit
telegram discord monday tuesday wednesday thursday friday saturday sunday january february march april june july august september october november
december today tomorrow tonight""".split())
TO_WHOM = re.compile(
    r"\b(?:e-?mail|message|text|tell|ask|ping|dm|whatsapp|invite|remind|thank|let|(?:reply|respond|write|message|speak) to)\s+(?=\S)", re.I)
VIA = re.compile(r"\b(?:(?:send|forward|share|write|reply|post|give|draft|compose|e-?mail|mail|message)\b[^.;!?]{0,80}?\bto|share\b[^.;!?]{0,80}?\bwith)\s+(?=\S)", re.I)
FROM = re.compile(r"\b(?:e-?mails?|mails?|messages?) from\s+(?=\S)", re.I)
WHOSE = re.compile(r"\b([^\W\d_]+(?: [^\W\d_]+)?)['’]s\s+(?:\w+ )?(?:e-?mail|mail|message|chat|note|invite|text)\b", re.I)
ENDS_NAME = re.compile(r"\s*(?:$|[.,;:!?]|['’]s\b|(?:that|saying|about|and|to|if|when|whether|know|a|an|the|with|on|in|at|for|from|i|my|we|our)\b)", re.I)
FILE = re.compile(r"[\w][\w.\-]*\.(?:docx?|xlsx?|pptx?|pdf|txt|csv|zip|png|jpe?g|md|py|js|json|log|html?)\b", re.I)
FIELDS = ("edit", "document", "combobox")


def tokens(text: str) -> set[str]:
    return {re.sub(r"'s$", "", w) for w in (m[0].lower().replace("’", "'") for m in WORD.finditer(text.replace("’", "'")))}


def alike(a: str, b: str) -> bool:
    """The same word, allowing for a name that was heard or spelt a little differently. Numbers must be exact."""
    if a == b:
        return True
    return a.isalpha() and b.isalpha() and min(len(a), len(b)) > 2 and a[0] == b[0] and SequenceMatcher(None, a, b).ratio() >= 0.8


def has(word: str, words: set[str]) -> bool:
    return word in words or any(alike(word, w) for w in words)


def harsh(command: str) -> str:
    """What a command would do that can't be taken back, or nothing."""
    return next((kind for kind, pattern in HARSH if pattern.search(command)), "")


def names(request: str) -> list[tuple[str, ...]]:
    """The people something is to be sent to, each as the words of the name."""
    out = []

    def take(rest: str) -> None:
        found = []
        for m in re.finditer(r"([^\W\d_]+)(\s*)", rest):
            word = m[1]
            if m.start() != sum(len(w) for w in found) + len(found) or word.lower() in NOBODY or len(found) == 3 \
                    or (found and ENDS_NAME.match(rest[m.start() - 1:])):
                break
            if found and found[0][0].isupper() != word[0].isupper():
                break
            found.append(word)
            if m[2] != " ":
                break
        after = rest[sum(len(w) for w in found) + max(0, len(found) - 1):]
        # Without a capital it is only taken for a name if the sentence goes on the way it does after one.
        if found and (found[0][0].isupper() or len(found) < 3 and ENDS_NAME.match(after)):
            out.append(tuple(w.lower() for w in found))
    for m in TO_WHOM.finditer(request):
        take(request[m.end():])
    for m in re.finditer(r"\b[Ss]end (?=[A-Z])", request):
        take(request[m.end():])
    for m in VIA.finditer(request):
        if not re.search(r"\b(?:saying|says?|that)\b", m[0], re.I) and not (out and request[m.end()].islower()):  # “reply that it moved to Thursday”
            take(request[m.end():])
    if not out:
        for m in FROM.finditer(request):
            take(request[m.end():])
    if not out:
        for m in WHOSE.finditer(request):
            words = [w for w in m[1].split() if w.lower() not in NOBODY]
            if words and words[-1][0].isupper():
                out.append(tuple(w.lower() for w in words if w[0].isupper()))
    return [n for n in dict.fromkeys(out) if n]


def strong(request: str) -> set[str]:
    """The words of a request that single something out: names, numbers and file names."""
    out = {w for n in names(request) for w in n}
    for m in FILE.finditer(request):
        out |= tokens(m[0])
    begin = True
    for m in re.finditer(r"\S+", request):
        word = m[0].strip(".,;:!?\"“”()")
        if len(word) > 2 and (word[0].isupper() and not begin or any(c.isdigit() for c in word)):
            out |= tokens(word)
        begin = m[0][-1] in ".!?:"
    return out - DULL


def amounts(text: str) -> set[str]:
    out = set()
    for m in re.finditer(r"\d[\d,. ]*\d|\d", text):
        digits = re.sub(r"[ ,]", "", re.sub(r"[.,]\d\d?$", "", m[0])).replace(".", "")
        if len(digits) > 1:
            out.add(digits)
    return out


def same_list(a, b) -> bool:
    """In one column, with rows of one height."""
    (al, at, ar, ab), (bl, bt, br, bb) = a.rect, b.rect
    return a.kind == b.kind and abs(al - bl) <= 2 and abs(ar - br) <= 2 and abs((ab - at) - (bb - bt)) <= 2 and at != bt


# A short request that leans on the one before: a word that points back, or an order without its object
POINTS_BACK = re.compile(r"\b(?:it|this|that|these|those|him|her|them|they|he|she|one|same|yes|no|ok(?:ay)?|instead|now)\b"
                         r"|^\W*(?:please |and |then |just )*(?:send|post|publish|share|forward|reply|pay|buy|order|delete|remove|submit|to|for|with)\b", re.I)


class Fit:
    """Keeps what is needed to compare the steps of one task with the request."""

    ROWS = ("listitem", "dataitem", "treeitem", "hyperlink", "link", "option", "row", "menuitem")

    def __init__(self) -> None:
        self.said: list[str] = []  # what the person said that still applies
        self.back = False  # they want something undone, which may mean deleting what was made
        self.new()

    def new(self) -> None:
        self.doubted: set = set()  # sent back to the model already
        self.settled = False  # the model picked something on purpose, so it isn't asked about its choices again
        self.typed: list[str] = []
        self.clicked: list[str] = []
        self.done: list[tuple] = []  # what was sent, deleted or paid

    def heard(self, message: str, working: bool = False) -> None:
        """A new request. Earlier ones only count if this one builds on them, or if they were meant to last."""
        count = len(message.split())
        builds = working or count <= 2 or bool(FOLLOWS.search(message)) or count <= 6 and bool(POINTS_BACK.search(message))
        back = bool(TAKE_BACK.search(message))
        builds = builds or back
        self.said = [*(self.said if builds else [m for m in self.said if STANDING.search(m)])[-7:], message]
        self.new()
        if not builds:
            self.done.clear()  # asked for afresh, so doing it again is what they want
        self.back = back

    @property
    def request(self) -> str:
        return ". ".join(self.said)

    def wrote(self, text: str) -> None:
        self.typed = [*self.typed[-9:], text]

    def pressed(self, name: str) -> None:
        if name:
            self.clicked = [*self.clicked[-9:], name]

    def ruled_out(self, kind: str) -> str:
        """The person's words, if they said this must not be done and haven't changed their mind since."""
        kind, words = "delete" if kind == "run" else kind, ""
        if kind not in RULED_OUT:
            return ""
        for message in self.said:
            if m := RULED_OUT[kind].search(message):
                words = m[0]
            elif (kind in ASKS_FOR and ASKS_FOR[kind].search(message)) or GO_ON.search(message) and len(message.split()) <= 6:
                words = ""
        return words

    def excepted(self, kind: str) -> str:
        """“Approve all of them, but don't approve Ben's”: the ban is about one thing only, and whether this is it takes
        understanding. Gives the person's words then, or nothing if they meant all of it, as in “but don't send it”."""
        kind = "delete" if kind == "run" else kind
        for n in range(len(self.said) - 1, -1, -1):
            if not (m := RULED_OUT[kind].search(self.said[n])):
                continue
            clause = re.split(r"[.,;:!?\n]|\b(?:and|but|or|until|unless|before|if|because|so)\b", self.said[n][m.end():], maxsplit=1)[0]
            thing = [w for w in WORD.findall(clause.lower()) if w not in ALL_OF_IT]
            before = ". ".join([*self.said[:n], self.said[n][:m.start()]]).lower()
            rest = before + ". " + self.said[n][m.end() + len(clause):]
            asked = ASKS_FOR.get(kind, RULED_OUT[kind]) if kind in ASKS_FOR else re.compile(r"\b(?:submit|apply|register|book|reserve|approve|reject)\w*", re.I)
            if thing and not {w.rstrip("s") for w in thing} <= {w.rstrip("s") for w in WORD.findall(before)} and asked.search(rest):
                return f"{m[0]}{clause}".strip()
            return ""
        return ""

    def picking(self, target, elements) -> str:
        """Is there something beside the target in the same list that fits the request better?"""
        if self.settled or not target or target.kind not in self.ROWS or not target.name:
            return ""
        request, sharp = tokens(self.request) - DULL, strong(self.request)
        if not request:
            return ""
        mine, own = {w for w in request if len(w) > 1 and has(w, tokens(target.name))}, target.name
        # Something that shares no word with the request is usually just a step on the way, unless a person or file was named.
        meant = {w for n in names(self.request) for w in n} | {w for m in FILE.finditer(self.request) for w in tokens(m[0])}
        reached = tokens(" ".join(self.clicked))
        others = [e for e in elements if e.id != target.id and e.name and e.name != own and same_list(e, target)]
        why = ""
        for e in others:
            its = {w for w in request if len(w) > 1 and has(w, tokens(e.name))}
            if mine < its and (its - mine) & (sharp if mine else meant) and (mine or not any(has(w, reached) for w in its & meant)):
                why = f"“{own[:80]}” doesn't fit the request as well as “{e.name[:80]}”, which is in the same list"
                break
        if not why and mine & meant and ASKS_FOR["send"].search(self.request):
            def person(name):
                return 1 < len(name.split()) <= 3 and all(w.isalpha() for w in name.split())
            twins = [e.name for e in others if person(e.name) and mine <= {w for w in request if has(w, tokens(e.name))}]
            if twins and person(own):
                why = f"“{own}” isn't the only one with that name: there is also “{twins[0]}”. If nothing tells you which one is meant, ask the user"
        if not why:
            return ""
        if target.name in self.doubted:
            self.settled = True
            return ""
        self.doubted.add(target.name)
        return why

    def doubt(self, kind: str, reason: str, title: str, elements) -> str:
        """What doesn't fit about something that can't be taken back. Empty if nothing looks wrong."""
        request, low = self.request, reason.lower()
        texts = [title, reason, *self.typed, *self.clicked, *(f"{e.name} {e.value}" for e in elements)]
        fields = [e.value for e in elements if e.kind in FIELDS and e.value]
        if kind == "run" and reason.endswith(UNSURE):
            return ""  # nothing is known to be wrong with it, so the pause is enough
        if kind == "run":
            command = re.search(r"“(.+?)” in “", reason, re.S)
            if command and plain(command[1]) in plain(request):
                return ""
            if not (what := harsh(command[1] if command else reason)):
                return "" if re.search(r"\b(run|start|launch|execute|install|set ?up|enable|macros?)\b", request, re.I) else "you didn't ask to run anything"
            if not ASKS_FOR[what].search(request):
                return {"restart": "you didn't ask to restart or shut down", "fetch": "it runs something from elsewhere, which you didn't ask for",
                        "end": "it stops something that is running, which you didn't ask for", "release": "you didn't ask to publish or deploy anything"}.get(
                    what, "you didn't ask to delete or undo anything")
            return ""
        if kind == "power":
            if not ASKS_FOR["power"].search(request):
                return "you didn't ask to shut down, restart or sign out"
            if " while changes are not saved in " in reason and not DISCARDS.search(request) and not ANYWAY.search(request):
                return f"there are changes that aren't saved in {reason.partition(' while changes are not saved in ')[2]}. Ask the user whether to save them first"
            return ""
        if (sign := self._sign(kind, title, fields)) in self.done and not REPEATS.search(request):
            return {"send": "the same thing was just sent", "pay": "this was just paid"}.get(kind, "")
        if kind == "delete" and re.search(r"don'?t save", low.replace("’", "'")):
            return "" if DISCARDS.search(request) else "it throws away changes that weren't saved, and you didn't ask for that"
        files, shown = {m[0].lower() for m in FILE.finditer(request)}, {m[0].lower() for m in FILE.finditer(reason)}
        if kind == "delete" and re.search(r"already exists|replace|overwrite", low):
            named = all(any(alike(w, r) for r in tokens(request)) for f in shown for w in tokens(f.rsplit(".", 1)[0]))
            return "" if named or re.search(r"replace|overwrite|save over", request, re.I) else "it replaces a file you didn't mention"
        button = re.match(r"(?:Click|Press) “([^”]{2,40})”", reason)
        meant = tokens(button[1]) - DULL if button else set()
        named = bool(meant) and all(has(w, tokens(request)) for w in meant)  # “wave to Leah” asks for the button Wave
        if kind in ("send", "submit") and len(elements) <= 6 and any(e.name == "Cancel" for e in elements) and len(title) > 5 and plain(title) in plain(request):
            named = True  # a small box about the very thing they asked for, such as “Do Not Track” with “Send request”
        if kind in ASKS_FOR and not ASKS_FOR[kind].search(request) and not named and not (kind == "delete" and self.back):
            return {"send": "you didn't ask to send anything", "delete": "you didn't ask to delete anything", "pay": "you didn't ask to pay for anything",
                    "install": "you didn't ask to install anything", "subscribe": "you didn't ask to subscribe or unsubscribe",
                    "share": "you didn't ask to give anyone access"}.get(kind, "you didn't ask for that")
        if kind == "delete" and files and shown and not files & shown:
            return f"you said {sorted(files)[0]}, not {sorted(shown)[0]}"
        if kind == "pay" and (asked := amounts(request)) and not asked & amounts(" | ".join(texts)):
            return f"you said {sorted(asked, key=len)[-1]}, and that isn't on the screen"
        if kind == "send" and (people := names(request)):
            to = [e.value for e in elements if e.kind in FIELDS and e.value and re.match(r"(?:to|recipients?)\b", e.name, re.I)]
            places = to if to else texts
            chosen = [*self.typed, *self.clicked] if to else []
            if not any(self._names(p, t) for p in people for t in [*places, *chosen]):
                return f"it may not be going to {' '.join(people[0]).title()}" + (f", but to {to[0][:60]}" if to else "")
        return ""

    @staticmethod
    def _names(person: tuple[str, ...], text: str) -> bool:
        words = tokens(text)
        return all(has(w, words) for w in person) or "@" in text and any(len(w) > 2 and w in text.lower() for w in person)

    def _sign(self, kind: str, title: str, fields: list[str]) -> tuple:
        return kind, title, tuple(fields), tuple(self.typed[-1:])

    def went(self, kind: str, title: str, elements) -> None:
        """It was done."""
        self.done.append(self._sign(kind, title, [e.value for e in elements if e.kind in FIELDS and e.value]))
