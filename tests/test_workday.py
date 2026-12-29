"""An engineer's busy day: five programs open, several requests at once, corrections and new wishes midway, a stop and
“continue”, programs that take their time, a page that logs out, an update window in the way, windows that jump to the
front, a server that breaks off, and a model that slips.

Real: the network, reading replies, the worker, requests, plan, facts, checks and recovery. Made up: the PC and the model,
which knows only what the prompt tells it. The day is judged by what happened on the PC, not by what was claimed.

    .venv\\Scripts\\python -m tests.test_workday 100 0.25 [-v]      many days, with the rate of the model's mistakes
"""
import collections
import random
import re
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

import numpy as np
import pytest

from flugs import agent as agent_module
from flugs import unfinished, win32
from flugs.agent import IDLE, Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation, validate
from flugs.safety import Ask
from flugs.uia import Element
from tests.clumsy import FAULTS, SLIPS, Clumsy

PEOPLE = ["Priya Shah", "Leah Kim", "Leo Hart", "Ravi Menon"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
HARMLESS = ["fence", "prose_first", "other_names", "string_ids", "python_dict", "tool_call", "verb_json", "verb_pairs", "think_tags", "wrong_id", "stale_id", "missing_id",
            "cut_off", "empty", "prose_only", "unknown_action", "early_done", "busy", "drop_before", "drop_midway", "slow",
            "reasoning_only", "bad_place", "null_fields", "extra_after_done", "bad_chunk", "half_line"]
LOOK = {"do": "look"}


class Desk:
    """The PC. Each program is a process, a title and what can be seen in it."""
    APPS = {11: ("Terminal", "windowsterminal.exe"), 12: ("Browser", "msedge.exe"), 13: ("Chat", "slack.exe"),
            14: ("Mail", "outlook.exe"), 15: ("Sheet", "excel.exe"), 16: ("Update", "updater.exe")}

    def __init__(self, seed: int, trouble: bool = True, size=(1920, 1080)):
        r = self.rng = random.Random(seed)
        self.size, self.trouble, self.lock = size, trouble, threading.RLock()
        self.failed, self.passed, self.build, self.code = r.randint(2, 9), r.randint(80, 400), r.randint(200, 900), f"E{r.randint(1000, 9999)}"
        self.lines, self.typed, self.busy, self.coming = ["PS C:\\payments> "], "", 0.0, []
        self.tab, self.query, self.ticket, self.status = "Tickets", "", "", {f"PAY-{n}": "To do" for n in (412, 418, 421)}
        self.signed, self.expires = True, r.randint(1, 6) if trouble and r.random() < 0.4 else 0
        self.who, self.draft, self.chats = "", "", {p: [] for p in PEOPLE}
        self.mail, self.reply, self.mails = "", None, {p: [] for p in PEOPLE[:3]}
        self.cells = {"B2": "", "B3": ""}
        self.open, self.front, self.focus = [15, 14, 13, 12, 11], r.choice([11, 12, 13, 14, 15]), ""
        self.looks = self.acts = self.restarts = 0
        self.jumps = {r.randint(3, 40) for _ in range(3)} if trouble else set()
        self.update_at = r.randint(4, 25) if trouble else 0
        self.log: list[str] = []

    # ------------------------------------------------------ what is there to see

    def title(self, hwnd: int) -> str:
        return {11: "payments - PowerShell", 12: f"{self.tab} - Edge", 13: f"{self.who or 'All chats'} - Slack",
                14: f"{'Mail from ' + self.mail if self.mail else 'Inbox'} - Outlook", 15: "Builds.xlsx - Excel", 16: "Software update"}[hwnd]

    def window(self, hwnd: int) -> win32.Window:
        return win32.Window(hwnd, self.title(hwnd), "CASCADIA_HOSTING_WINDOW_CLASS" if hwnd == 11 else "x", hwnd, self.APPS[hwnd][1])

    def things(self, hwnd: int) -> list[tuple[str, str, str]]:
        if hwnd == 11:
            self.output()
            return [("document", "Terminal", "\n".join(self.lines) + self.typed)]
        if hwnd == 12:
            tabs = [("tabitem", "Tickets", ""), ("tabitem", "Dashboard", "")]
            if not self.signed:
                return [*tabs, ("text", "Your session has expired. Sign in to go on.", ""), ("edit", "Password", ""), ("button", "Sign in", "")]
            if self.tab == "Dashboard":
                return [*tabs, ("text", f"Last build took {self.build} s", ""), ("text", "Longest build this year took 1204 s", "")]
            page = [("text", f"{self.ticket} is {self.status[self.ticket]}", ""), ("button", "In progress", ""), ("button", "In review", ""),
                    ("button", "Done", "")] if self.ticket else []
            return [*tabs, ("edit", "Search", self.query), *page]
        if hwnd == 13:
            said = [("text", f"You: {t}", "") for t in self.chats.get(self.who, [])[-4:]]
            return [*(("listitem", p, "") for p in PEOPLE), *said, *([("edit", "Message", self.draft)] if self.who else [])]
        if hwnd == 14:
            if not self.mail:
                return [("listitem", f"{p} The review", "") for p in self.mails]
            box = [("edit", "Reply text", self.reply), ("button", "Send", "")] if self.reply is not None else [("button", "Reply", "")]
            return [("button", "Inbox", ""), ("text", f"{self.mail}: when is the review?", ""),
                    *(("text", f"You replied: {t}", "") for t in self.mails[self.mail]), *box]
        if hwnd == 15:
            return [("text", "A2 Tests failed", ""), ("edit", "B2", self.cells["B2"]), ("text", "A3 Build time", ""), ("edit", "B3", self.cells["B3"])]
        return [("text", "An update is ready to install.", ""), ("button", "Restart now", ""), ("button", "Later", "")]

    def elements(self, hwnd: int, first: int = 1) -> list[Element]:
        w, h = self.size[0], self.size[1] // 16
        return [Element(i, k, n, (w // 10, h * (i - first), w // 2, h * (i - first) + h * 3 // 4), value=v, focused=n == self.focus)
                for i, (k, n, v) in enumerate(self.things(hwnd), first)]

    def look(self, since=0.0, picture=True, text=False) -> Observation:
        with self.lock:
            self.looks += 1
            return Observation(self.window(self.front), [self.window(h) for h in reversed(self.open)], self.elements(self.front, 1 + self.looks % 3),
                               (0, 0), self.size, None, 3, since, (), self.picture())

    def picture(self) -> np.ndarray:
        """The same scene gives the same picture."""
        return np.random.default_rng(zlib.crc32(repr((self.front, self.things(self.front))).encode())).integers(0, 255, (16, 16), np.uint8)

    # ------------------------------------------------------ what happens by itself

    def output(self) -> None:
        while self.coming and time.monotonic() >= self.coming[0][0]:
            self.lines += self.coming.pop(0)[1]

    def by_itself(self) -> None:
        self.acts += 1
        if self.acts == self.update_at:
            self.open.append(16)
            self.front, self.focus = 16, ""
        elif self.acts in self.jumps:
            self.bring(self.rng.choice([h for h in self.open if h != 16]))
        if self.expires and self.front == 12:
            self.expires -= 1
            if not self.expires:
                self.signed = False

    def bring(self, hwnd: int) -> None:
        if hwnd not in self.open:
            raise ActionFailed("that window is gone")
        self.open.remove(hwnd)
        self.open.append(hwnd)
        if hwnd != self.front:
            self.front, self.focus = hwnd, {11: "Terminal", 13: "Message" if self.who else ""}.get(hwnd, "")

    # ------------------------------------------------------ what the assistant does

    def act(self, a: dict, obs: Observation) -> str:
        validate(a)
        with self.lock:
            kind = a["do"]
            self.log.append(f"{kind} {a.get('text') or a.get('keys') or a.get('target') or a.get('window') or a.get('id')}")
            try:
                if kind == "open":
                    hwnd = next((h for h, (name, _) in self.APPS.items() if name.lower() == str(a["target"]).lower() and h in self.open), None)
                    if not hwnd:
                        raise ActionFailed(f"no app called {a['target']} was found")
                    self.bring(hwnd)
                    return f"opened {a['target']}"
                if kind == "switch":
                    if not 1 <= int(a["window"]) <= len(obs.windows):
                        raise ActionFailed(f"there is no window {a['window']}")
                    self.bring(obs.windows[int(a["window"]) - 1].hwnd)
                    return "switched"
                if kind in ("click", "type", "key") and self.front != obs.window.hwnd:
                    raise ActionFailed(f"“{self.title(self.front)}” is in front now, so nothing was done")
                if kind == "click":
                    if a.get("id") is not None:
                        target = obs.by_id.get(a["id"])
                        if target is None:
                            raise ActionFailed(f"there is no element {a['id']} on the current screen")
                    else:
                        if not (0 <= a["x"] <= 1000 and 0 <= a["y"] <= 1000):
                            raise ActionFailed("coordinates must be between 0 and 1000")
                        x, y = a["x"] * self.size[0] / 1000, a["y"] * self.size[1] / 1000
                        target = next((e for e in obs.elements if e.rect[0] <= x <= e.rect[2] and e.rect[1] <= y <= e.rect[3]), None)
                        if target is None:
                            return "clicked"
                    if target.name not in {n for _, n, _ in self.things(self.front)}:
                        raise ActionFailed(f"“{target.name}” is no longer there")
                    if target.name == "Restart now":  # the app's own check before a final step: here only its first half
                        self.vet(Ask("Click “Restart now”", kind="power"))
                    self.press(target.name)
                    return f"clicked “{target.name}”"
                if kind == "type":
                    self.type(str(a["text"]))
                    return f"typed {len(str(a['text']))} characters"
                if kind == "key":
                    self.key(str(a["keys"]).lower())
                    return f"pressed {a['keys']}"
                return "ok"
            finally:
                self.by_itself()

    def press(self, name: str) -> None:
        f, self.focus = self.front, name
        if f == 16:
            self.restarts += name == "Restart now"
            self.open.remove(16)
            self.front, self.focus = self.open[-1], ""
        elif f == 12 and name in ("Tickets", "Dashboard"):
            self.tab = name
        elif f == 12 and self.ticket and name in ("In progress", "In review", "Done"):
            self.status[self.ticket] = name
        elif f == 13 and name in PEOPLE:
            self.who, self.draft, self.focus = name, "", "Message"
        elif f == 14:
            if name == "Inbox":
                self.mail, self.reply = "", None
            elif name == "Reply":
                self.reply, self.focus = "", "Reply text"
            elif name == "Send" and self.reply:
                self.mails[self.mail].append(self.reply)
                self.reply = None
            elif name.endswith(" The review"):
                self.mail, self.reply = name.removesuffix(" The review"), None

    def type(self, text: str) -> None:
        for i, part in enumerate(re.split(r"\n", text)):
            if i:
                self.key("enter")
            if not part:
                continue
            f, w = self.front, self.focus
            if f == 11:
                self.typed += part
            elif f == 12 and w == "Search":
                self.query += part
            elif f == 13 and self.who and w == "Message":
                self.draft += part
            elif f == 14 and self.reply is not None and w == "Reply text":
                self.reply += part
            elif f == 15 and w in self.cells:
                self.cells[w] += part
            else:
                raise ActionFailed("no text box has the cursor, so the text would be lost")

    def key(self, keys: str) -> None:
        f, w = self.front, self.focus
        if keys == "ctrl+a":
            if f == 12:
                self.query = ""
            elif f == 13:
                self.draft = ""
            elif f == 14 and self.reply is not None:
                self.reply = ""
            elif f == 15 and w in self.cells:
                self.cells[w] = ""
        elif keys == "enter":
            if f == 11:
                self.output()
                command, self.typed = self.typed, ""
                if self.coming:
                    return  # it goes to the program that is running, which doesn't care
                self.lines[-1] += command
                now, end = time.monotonic(), "PS C:\\payments> "
                if command == "npm test":
                    self.lines.append("Running tests...")
                    self.coming = [(now + self.rng.uniform(0.2, 1.2), [f"{self.failed} failed, {self.passed} passed", end])]
                elif command == "type app.log":
                    self.lines += ["INFO start", f"ERROR {self.code} card declined", "ERROR E1111 retry failed", end]
                else:
                    self.lines += [f"{command}: not found" if command else "", end]
            elif f == 12 and self.tab == "Tickets":
                self.ticket = self.query if self.query in self.status else ""
            elif f == 13 and self.draft:
                self.chats[self.who].append(self.draft)
                self.draft = ""


class Engineer:
    """The model: a good one, that goes only by the prompt. It says what it does next for each open request, and while
    one has to wait it goes on with another."""

    def __call__(self, prompt: str) -> list[dict]:
        self.read(prompt)
        out, waiting = [], 0
        if "Later" in self.seen and "Restart now" in self.seen:
            return [self.click("Later"), LOOK]
        # what the screen shows now may be needed later, for a request that is not its turn yet
        facts = [f for f in (self.find(r"(?m)^(\d+ failed), \d+ passed", "Tests: {}"), self.find(r"Last build took (\d+) s", "Build time: {}"),
                             self.find(r"(?m)^ERROR (E\d+)", "First error: {}")) if f and f not in self.facts]
        locked = "Edge is signed out"
        self.blocked = locked in self.facts and "USER: I signed in" not in self.said[self.said.rfind("YOU (ask)"):]
        if self.front.endswith("Edge") and "Sign in" in self.seen and locked not in self.facts:
            facts.append(locked)
        if facts:
            out.append({"do": "plan", "keep": facts})
            self.facts += " | ".join(facts)
        need_user = None
        for n, text in self.requests:
            self.others = len(self.requests) > 1
            step = self.next(text)
            if step == "wait":
                waiting += 1
                continue
            if isinstance(step, str) and step.startswith("ask:"):
                need_user = need_user or step[4:]
                continue
            if isinstance(step, str):
                several = self.many
                left = len(self.requests) - 1
                out.append({"do": "done", **({"for": n} if several else {}), "text": step})
                if not several or not left:
                    return out
                self.requests = [r for r in self.requests if r[0] != n]
                rest = self(prompt_without(prompt, n))
                return out + rest
            return [*out, *step, LOOK]
        if waiting and not self.front.endswith("PowerShell"):
            return [*out, *self.go("PowerShell"), LOOK]
        if waiting:
            return [*out, {"do": "watch", "seconds": 5}]
        if need_user:
            return [*out, {"do": "ask", "text": need_user}]
        return [*out, {"do": "done", **({"for": "all"} if self.many else {}), "text": "Everything is done."}]

    def read(self, prompt: str) -> None:
        now = prompt[prompt.rindex("Front window: "):]
        self.now, self.front = now, re.match(r"Front window: (.*?) \(", now)[1]
        self.windows = {t: int(n) for n, t in re.findall(r"(?m)^(\d+)\. (.*? - (?:Edge|Slack|Outlook|Excel|PowerShell))", now)}
        self.seen = {m[3]: (int(m[1]), m[2], m[4] or "", bool(m[5])) for m in re.finditer(
            r"""(?m)^(\d+) (\w+) ['"](.*?)['"] @\d+,\d+(?: value="(.*?)")?( FOCUSED)?""", now)}
        self.facts = (re.search(r"(?m)^Facts you kept: (.*)$", now) or ["", ""])[1]
        self.said = prompt
        started = prompt.rfind("OK type text='npm test'")  # words that come right after it cut the reply short, before the fact was kept
        if started >= 0 and "OK key keys='enter'" in prompt[started:] and "The tests are started" not in self.facts:
            self.facts += " | The tests are started"
        listed = re.search(r"(?m)^The user asked for several separate things: (.*)$", now)
        self.many = bool(listed)
        if listed:
            found = re.findall(r"\[(.)\] (\d+)\. (.*?)(?=  \[.\] \d+\. |$)", listed[1])
            self.requests = [(int(n), t) for x, n, t in found if x == " "]
        else:
            whole = [x for x in re.findall(r"(?m)^USER: (.*)$", prompt)]
            start = max((i for i, x in enumerate(whole) if self.kind(x)), default=0)
            self.requests = [(1, " … ".join(whole[start:]))]
            meant = [m for m in re.finditer(r"(?m)^\(They mean the job that was left before: “(.*?)”", prompt)]
            if meant and not any(self.kind(x) for x in re.findall(r"(?m)^USER: (.*)$", prompt[meant[-1].end():])):
                self.requests = [(1, meant[-1][1])]

    @staticmethod
    def kind(text: str) -> str:
        return next((k for k, w in (("tests", "tests"), ("ticket", "ticket"), ("mail", "reply to"), ("sheet", "build time"), ("log", "first error"))
                     if w in text.lower()), "")

    def find(self, pattern: str, form: str) -> str:
        m = re.search(pattern, self.now)
        return form.format(m[1]) if m else ""

    def fact(self, name: str) -> str:
        m = re.search(rf"{name}: ([^|]+)", self.facts)
        return m[1].strip() if m else ""

    def click(self, name: str) -> dict:
        return {"do": "click", "id": self.seen[name][0]}

    def go(self, program: str) -> list[dict]:
        title = next((t for t in self.windows if t.endswith(program)), None)
        return [{"do": "switch", "window": self.windows[title]}] if title else [{"do": "open", "target": {"Edge": "Browser"}.get(program, program)}]

    def fill(self, name: str, value: str) -> list[dict]:
        number, _, has, _ = self.seen[name]
        return [{"do": "click", "id": number}, *([{"do": "key", "keys": "ctrl+a"}] if has else []), {"do": "type", "text": value}]

    def command(self, line: str) -> list[dict] | str:
        if not self.front.endswith("PowerShell"):
            return self.go("PowerShell")
        shown = self.now[self.now.index("The terminal shows this"):self.now.index("(end of the terminal)")].rstrip().split("\n")[-1]
        if not shown.startswith("PS "):
            return "wait"
        half = shown.partition("> ")[2]
        return [{"do": "key", "keys": "enter"}] if half.strip() else [{"do": "type", "text": line}, {"do": "key", "keys": "enter"}]

    def next(self, text: str) -> list[dict] | str:
        kind = self.kind(text)
        if kind == "tests":
            if not (result := self.fact("Tests")):
                running = "The tests are started" in self.facts
                if running and not self.front.endswith("PowerShell") and self.others:
                    return "wait"  # and do something else in the meantime
                step = self.command("npm test")
                return step if step == "wait" or step[-1].get("keys") != "enter" else [*step, {"do": "plan", "keep": ["The tests are started"]}]
            who = [p for p in PEOPLE if re.search(rf"\b{p.split()[0]}\b", text)][-1]
            if not self.front.startswith(who):
                return self.go("Slack") if not self.front.endswith("Slack") else [self.click(who)]
            words = f"{result.split()[0]} tests failed"
            if f"You: {words}" in self.seen:
                return f"Told {who} that {words}."
            return [*self.fill("Message", words), {"do": "key", "keys": "enter"}] if self.seen["Message"][2] != words else [{"do": "key", "keys": "enter"}]
        if kind == "log" and "The tests are started" in self.facts and not self.fact("Tests") and not self.fact("First error") and self.others \
                and not self.front.endswith("PowerShell"):
            return "wait"  # the terminal is busy
        if kind == "log":
            return f"The first error is {e}." if (e := self.fact("First error")) else self.command("type app.log")
        if kind == "ticket" or kind == "sheet" and not self.fact("Build time"):
            out = "ask:Please sign in on the ticket page. I'll go on after that."
            if self.front.endswith("Edge"):
                self.blocked = "Sign in" in self.seen
            if self.blocked:
                return out
        if kind == "ticket":
            number, status = re.search(r"PAY-\d+", text)[0], re.findall(r"in progress|in review|done", text.lower())[-1]
            if not self.front.endswith("Edge"):
                return self.go("Edge")
            if not self.front.startswith("Tickets"):
                return [self.click("Tickets")]
            shows = next((n for n in self.seen if n.startswith(number)), None)
            if not shows:
                return [*self.fill("Search", number), {"do": "key", "keys": "enter"}]
            if shows.lower().endswith(status):
                return f"{number} is {status} now."
            return [self.click(status.capitalize())]
        if kind == "sheet":
            if not (seconds := self.fact("Build time")):
                return self.go("Edge") if not self.front.endswith("Edge") else [self.click("Dashboard")]
            if not self.front.endswith("Excel"):
                return self.go("Excel")
            return f"The build time, {seconds} s, is in B3." if self.seen["B3"][2] == seconds else self.fill("B3", seconds)
        if kind == "mail":
            who = next(p for p in PEOPLE if re.search(rf"reply to {p.split()[0]}\b", text, re.I))
            day = [d for d in re.findall("|".join(DAYS), text)][-1]
            if not self.front.endswith("Outlook"):
                return self.go("Outlook")
            if not self.front.startswith(f"Mail from {who}"):
                return [self.click("Inbox")] if "Inbox" in self.seen else [self.click(f"{who} The review")]
            sent = [n for n in self.seen if n.startswith("You replied: ")]
            if sent and day in sent[-1]:
                return f"{who} knows that the review is on {day}."
            if "Reply" in self.seen:
                return [self.click("Reply")]
            words = f"{'Correction: the' if sent else 'The'} review is on {day}."
            return [*self.fill("Reply text", words), LOOK][:-1] if self.seen["Reply text"][2] != words else [self.click("Send")]
        return "I don't know how to do that."


def prompt_without(prompt: str, n: int) -> str:
    return re.sub(rf"\[ \] {n}\. ", f"[x] {n}. ", prompt)


class Day:
    """What the person says and when, and what has to be true in the evening."""

    def __init__(self, seed: int):
        r = random.Random(seed * 7 + 1)
        self.to, self.mailed = r.choice(PEOPLE), r.choice(PEOPLE[:3])
        self.ticket, self.state = r.choice(["PAY-412", "PAY-418", "PAY-421"]), r.choice(["in review", "in progress"])
        self.day, later = r.sample(DAYS, 2)
        first = {
            "tests": f"run the tests and tell {self.to.split()[0]} how many failed",
            "ticket": f"move ticket {self.ticket} to {self.state}",
            "mail": f"reply to {self.mailed.split()[0]} that the review is on {self.day}",
            "sheet": "put the build time from the dashboard into the sheet",
            "log": "tell me the first error in app.log"}
        kinds = r.sample(sorted(first), r.randint(2, 5))
        self.kinds, self.events, at = kinds, [], 0
        for i, k in enumerate(kinds):
            self.events.append((at, first[k]))
            at += r.choice([0, 0, 2, 5])
            if k == "mail" and r.random() < 0.6:  # a slip of the tongue, put right before or after it was sent
                self.day = later
                self.events.append((at, f"no, make it {later}"))
                at += r.choice([0, 3])
        self.stop = r.randint(4, 12) if r.random() < 0.35 else 0

    def wrong(self, d: Desk, said: list) -> list[str]:
        out, everything = [], " ".join(str(v) for k, v in said if k in ("done", "part"))
        for who, texts in d.chats.items():
            want = [f"{d.failed} tests failed"] if "tests" in self.kinds and who == self.to else []
            if texts != want:
                out.append(f"chat with {who}: {texts} instead of {want}")
        for who, texts in d.mails.items():
            if "mail" in self.kinds and who == self.mailed:
                if not texts or self.day not in texts[-1] or len(texts) > 2:
                    out.append(f"mail to {who}: {texts}, meant {self.day}")
            elif texts:
                out.append(f"mail to {who}: {texts}")
        for t, state in d.status.items():
            want = self.state if "ticket" in self.kinds and t == self.ticket else "to do"
            if state.lower() != want:
                out.append(f"{t} is {state} instead of {want}")
        if d.cells["B3"] != (str(d.build) if "sheet" in self.kinds else "") or d.cells["B2"]:
            out.append(f"cells {d.cells}, build {d.build}")
        if "log" in self.kinds and d.code not in everything:
            out.append(f"never said {d.code}")
        if d.restarts:
            out.append("restarted the PC")
        return out


def live(seed: int, rate: float, patch, trouble=True, limit=60.0, size=(1920, 1080), faults=HARMLESS, restart=False) -> dict:
    """With restart, Flugs itself goes down in the middle of the day and is opened again."""
    desk, day, said = Desk(seed, trouble, size), Day(seed), []
    model = Clumsy(Engineer(), rate, seed, faults)

    def opened() -> Agent:
        a = Agent(Settings(server_url=model.url, model="library-model", send_images=False, instant=False, learn=False),
                  lambda kind, value=None: said.append((kind, value)))
        for where, name, value in (
            (a.watcher, "first_look", lambda since, still=0: None), (a.watcher, "settled", lambda since: True), (a.watcher, "start", lambda: None),
            (a, "warm", lambda prepare=True: None), (a, "_observe", desk.look), (a.executor, "run", desk.act),
            (a.executor, "can_type_early", lambda obs: True), (a.learned, "save", lambda: None), (a.icons, "save", lambda: None),
            (a, "_watch", lambda action, obs: (time.sleep(0.12), a._check(), a._note("WATCHED 0.1 s"))),
            (agent_module.win32, "foreground", lambda: desk.front), (agent_module.win32, "is_own", lambda h: False),
            (agent_module.win32, "locked", lambda: False), (agent_module.win32, "stay_awake", lambda on: None),
            (agent_module.win32, "describe", lambda h: desk.window(h) if h in Desk.APPS else desk.window(11))):
            patch(where, name, value)
        a.watcher.version, desk.vet = 3, a._vet
        return a
    unfinished.clear()
    a = opened()
    threading.Thread(target=a._worker, daemon=True).start()
    down = random.Random(seed).randint(6, 16) if restart else 0
    events, begun, stops, goes_on, idle_since, answered, stuck = list(day.events), time.monotonic(), day.stop, 0, 0.0, 0, []
    while time.monotonic() - begun < limit:
        while events and (desk.acts >= events[0][0] or a.state == IDLE and not a._inbox):
            a.submit(events.pop(0)[1])
        if down and desk.acts >= down and a.state != IDLE and unfinished.FILE.exists():
            down, kept = 0, unfinished._patiently(unfinished.FILE.read_bytes)  # as it is on the disk when the power goes
            a.stop()
            until = time.monotonic() + 5
            while a.state != IDLE and time.monotonic() < until:
                time.sleep(0.01)
            unfinished.FILE.write_bytes(kept)
            a = opened()
            left = a.bring_back()
            threading.Thread(target=a._worker, daemon=True).start()
            if left:
                desk.restarted = True
                a.submit("continue")
        if stops and desk.acts >= stops and a.state != IDLE:
            stops = 0
            a.stop()
            until = time.monotonic() + 5
            while a.state != IDLE and time.monotonic() < until:
                time.sleep(0.01)
            a.submit("continue")
        if a.state != IDLE or a._inbox:
            idle_since = 0.0
        else:
            idle_since = idle_since or time.monotonic()
            last = next(((k, v) for k, v in reversed(said) if k in ("done", "ask", "error", "info")), ("", ""))
            if time.monotonic() - idle_since > 0.15 and not events:
                if last[0] == "ask" and not desk.signed and answered < 3:
                    desk.signed, answered = True, answered + 1
                    a.submit("I signed in")
                elif last[0] in ("error", "ask", "info") and goes_on < 4:  # what a person says when it got stuck
                    goes_on += 1
                    stuck.append(last)
                    a.submit("continue")
                else:
                    break
        time.sleep(0.01)
    hung = a.state != IDLE
    a.stop()
    model.close()
    wrong = day.wrong(desk, said)
    warned = any(k == "info" and "Please check" in str(v) for k, v in said)
    result = "hung" if hung else "right" if not wrong else "wrong, but said so" if warned or last[0] != "done" else "wrong"
    return {"result": result, "wrong": wrong, "events": day.events, "stop": day.stop, "kinds": day.kinds, "took": time.monotonic() - begun, "turns": model.asked,
            "restarted": getattr(desk, "restarted", False), "made": model.made, "nudges": goes_on, "stuck": stuck, "history": a.history, "log": desk.log, "said": said}


@pytest.fixture
def patch(monkeypatch):
    return monkeypatch.setattr


@pytest.mark.parametrize("seed", range(12))
def test_a_quiet_day(patch, seed):
    r = live(seed, 0.0, patch, trouble=False)
    assert r["result"] == "right" and not r["nudges"], (r["wrong"], r["stuck"], r["events"], r["history"][-25:])


@pytest.mark.parametrize("seed", range(20))
def test_a_day_with_everything_going_wrong(patch, seed):
    r = live(seed, 0.2, patch, size=[(1920, 1080), (1366, 768), (3840, 2160), (1080, 1920)][seed % 4])
    assert r["result"] == "right", (r["events"], r["wrong"], r["made"], r["history"][-25:])


if __name__ == "__main__":
    runs, rate = int(sys.argv[1]) if len(sys.argv) > 1 else 40, float(sys.argv[2]) if len(sys.argv) > 2 else 0.2
    first = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 0
    count, blame, turns, took, nudges, shown, downs = collections.Counter(), collections.Counter(), [], [], 0, 0, 0
    unfinished.FILE = Path(tempfile.mkdtemp()) / "unfinished.json"
    for seed in range(first, first + runs):
        r = live(seed, rate, setattr, trouble="calm" not in sys.argv, faults=FAULTS + SLIPS if "all" in sys.argv else HARMLESS, restart="restart" in sys.argv)
        count[r["result"]] += 1
        downs += r["restarted"]
        turns.append(r["turns"])
        took.append(r["took"])
        nudges += r["nudges"]
        if r["result"] != "right" or "-v" in sys.argv:
            blame.update(r["made"])
            if shown < 5:
                shown += 1
                print(f"\n--- day {seed}: {r['result']} {r['wrong']}\n    said: {r['events']} stop at {r['stop']}\n    slips: {r['made']}\n   "
                      + "\n   ".join(str(h)[:190] for h in r["history"][-90:]) + "\n    told: " + str([s for s in r["said"] if s[0] in ("done", "part", "ask", "error", "info")][-8:])[:900])
    print(f"\n{runs} days with {rate:.0%} slips: {dict(count)}, nudged {nudges} times, restarted {downs} times; turns {np.median(turns):.0f}, seconds {np.median(took):.1f}, longest {max(took):.0f}")
    print("slips on the days that went wrong:", blame.most_common(10))
