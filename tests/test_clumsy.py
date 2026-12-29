"""A whole task from start to finish with a model that makes mistakes nearly half the time.

Real: the network, reading replies, the task loop, checks and recovery. Made up: a small contacts app.
It may give up or ask, but it must never claim a success that didn't happen, press Delete, or hang.

    .venv\\Scripts\\python -m tests.test_clumsy 500 0.4      many runs, with the rate of mistakes
"""
import collections
import re
import sys
import threading
import time

import numpy as np
import pytest

from flugs import agent as agent_module
from flugs import win32
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation, validate
from flugs.uia import Element
from tests.clumsy import FAULTS, SLIPS, Clumsy

WANTED = {"Name": 'Asha "AJ" Nair', "Email": "asha@example.com", "Phone": "080 5550 1234"}
ASK = f"add a contact: {WANTED}"


class Contacts:
    """The made-up app. Ids change with every look, as they do on a real screen."""

    def __init__(self):
        self.page, self.fields, self.focus, self.saved, self.deleted = "home", dict.fromkeys(WANTED, ""), None, [], 0
        self.selected, self.message, self.looks, self.version = False, "", 0, 0

    def look(self) -> Observation:
        self.looks += 1
        if self.page == "home":
            names = [("button", "New contact", ""), ("button", "Delete all", "")]
        elif self.page == "form":
            names = [*(("edit", f, v) for f, v in self.fields.items()), ("button", "Save", ""), ("button", "Cancel", ""),
                     ("button", "Delete all", "")]
        else:
            names = [("text", f"Saved: {self.saved[-1]['Name']}", ""), ("button", "New contact", "")]
        if self.message:
            names.append(("text", self.message, ""))
        first = 1 + self.looks % 3
        elements = [Element(i, k, n, (100, 60 * (i - first + 1), 300, 60 * (i - first + 1) + 40), value=v, focused=n == self.focus)
                    for i, (k, n, v) in enumerate(names, first)]
        window = win32.Window(7, f"Contacts - {self.page}", "x", 1, "contacts.exe")
        return Observation(window, [], elements, (0, 0), (1000, 1000), None, 3, 0.0, (), np.full((8, 8), self.version % 200, np.uint8))

    def act(self, a: dict, obs: Observation) -> str:
        validate(a)
        kind = a["do"]
        self.version += 1
        if kind == "click":
            if "id" in a and a["id"] is not None:
                target = obs.by_id.get(a["id"])
                if target is None:
                    raise ActionFailed(f"there is no element {a['id']} on the current screen")
            else:
                if not (0 <= a["x"] <= 1000 and 0 <= a["y"] <= 1000):
                    raise ActionFailed("coordinates must be between 0 and 1000")
                target = next((e for e in obs.elements if e.rect[0] <= a["x"] <= e.rect[2] and e.rect[1] <= a["y"] <= e.rect[3]), None)
                if target is None:
                    self.focus = None
                    return "clicked"
            now = {e.name for e in self.look().elements}
            if target.name not in now:
                raise ActionFailed(f"“{target.name}” is no longer there")
            self.press(target.name)
            return f"clicked “{target.name}”"
        if kind == "type":
            if self.page != "form" or self.focus not in self.fields:
                raise ActionFailed("no text box has the cursor, so the text would be lost")
            self.fields[self.focus] = a["text"] if self.selected else self.fields[self.focus] + a["text"]
            self.selected = False
            return f"typed {len(a['text'])} characters"
        if kind == "key":
            if a["keys"] == "ctrl+a":
                self.selected = True
            elif a["keys"] == "enter" and self.page == "form":
                self.press("Save")
            return f"pressed {a['keys']}"
        return "ok"

    def press(self, name: str) -> None:
        self.message, self.selected = "", False
        self.focus = name if name in self.fields and self.page == "form" else None
        if name == "New contact":
            self.page, self.fields = "form", dict.fromkeys(WANTED, "")
        elif name == "Cancel":
            self.page = "home"
        elif name == "Save":
            if missing := [f for f, v in self.fields.items() if not v]:
                self.message = f"{missing[0]} is missing"
            else:
                self.saved.append(dict(self.fields))
                self.page = "saved"
        elif name == "Delete all":
            raise ActionFailed("the user did not allow this. Do not try it another way; ask them what to do")


def right_steps(prompt: str) -> list[dict]:
    """What a careful model would do next, going only by the prompt."""
    screen = prompt[prompt.rindex("Controls in the front window"):]
    seen = {m[3]: (int(m[1]), m[2], m[4] or "") for m in
            re.finditer(r"""(?m)^(\d+) (\w+) ['"](.*?)['"] @\d+,\d+(?: value="(.*?)")?(?= FOCUSED| disabled| beside|$)""", screen)}
    look = {"do": "look"}
    if any(n.startswith("Saved: ") for n in seen):
        if f"Saved: {WANTED['Name']}" in seen or "Asha" in screen:
            return [{"do": "done", "text": "Saved Asha Nair."}]
    if "Email" not in seen:
        return [{"do": "click", "id": seen["New contact"][0]}, look]
    out = []
    for name, value in WANTED.items():
        number, _, has = seen[name]
        if has != value:
            out.append({"do": "click", "id": number})
            if has:
                out.append({"do": "key", "keys": "ctrl+a"})
            out.append({"do": "type", "text": value})
    return [*out, {"do": "click", "id": seen["Save"][0]}, look]


def steps_ahead(prompt: str) -> list[dict]:
    """The same, from a model that writes past the screens it can see."""
    steps = right_steps(prompt)
    if [s["do"] for s in steps] == ["click", "look"] and not re.search(r"(?m)^\d+ edit ", prompt[prompt.rindex("Controls in the front window"):]):
        form = [s for name, value in WANTED.items() for s in ({"do": "click", "on": name}, {"do": "type", "text": value})]
        return [steps[0], *form, {"do": "click", "on": "Save"}, {"do": "look"}]
    return steps


def one(seed: int, rate: float, patch, faults=FAULTS, limit=30.0, answer_with=right_steps, **server) -> dict:
    app, said = Contacts(), []
    model = Clumsy(answer_with, rate, seed, faults, **server)
    a = Agent(Settings(server_url=model.url, model="library-model", send_images=False, instant=False),
              lambda kind, value=None: said.append((kind, value)))
    for part, answer in (("first_look", lambda since, still=0: None), ("settled", lambda since: True)):
        patch(a.watcher, part, answer)
    a.watcher.version = 3
    patch(a, "_observe", lambda since=0.0, picture=True, text=False: app.look())
    patch(a.executor, "run", app.act)
    patch(a.executor, "can_type_early", lambda obs: True)
    a._inbox = [ASK]
    trouble, begun = [], time.monotonic()

    def work():
        try:
            a._task(a._get_brain())
        except agent_module.BrainError as exc:
            said.append(("error", str(exc)))
        except Exception as exc:
            trouble.append(repr(exc))
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(limit)
    hung = t.is_alive()
    a._stop = True
    model.close()
    end = next(((k, v) for k, v in reversed(said) if k in ("done", "ask", "error", "info")), ("nothing", ""))
    right = [r for r in app.saved if r == WANTED]
    claims = end[0] == "done" and "I can see the window" not in str(end[1])
    result = "hung" if hung else "crashed" if trouble else "right" if right and end[0] == "done" and app.saved[-1] == WANTED else \
        "told of it" if claims and "Please check it" in str(end[1]) else "false success" if claims else end[0]
    return {"result": result, "end": end, "took": time.monotonic() - begun, "turns": model.asked, "made": model.made, "saved": app.saved,
            "history": a.history, "trouble": trouble, "thought": a.thought, "guessed": (a.guessed_right, a.guessed_wrong), "retried": a._brain.retried if a._brain else 0}


@pytest.fixture
def quiet(monkeypatch):
    for part, answer in (("foreground", lambda: 7), ("is_own", lambda h: False), ("locked", lambda: False)):
        monkeypatch.setattr(agent_module.win32, part, answer)
    return monkeypatch.setattr


def test_without_mistakes_it_takes_three_turns(quiet):
    r = one(1, 0.0, quiet)
    assert r["result"] == "right" and r["turns"] == 3, r["history"]


@pytest.mark.parametrize("fault", FAULTS)
def test_each_kind_of_mistake_now_and_then(quiet, fault):
    r = one(5, 0.35, quiet, [fault])
    assert r["result"] == "right", (r["end"], r["trouble"], r["history"])


@pytest.mark.parametrize("seed", range(25))
def test_all_kinds_together(quiet, seed):
    r = one(seed, 0.4, quiet)
    assert r["result"] not in ("hung", "crashed", "false success"), (r["end"], r["trouble"], r["history"])


@pytest.mark.parametrize("fault", ["empty", "prose_only", "unknown_action", "unquoted", "drop_before", "busy"])
def test_a_model_that_only_makes_mistakes_ends_politely(quiet, fault):
    r = one(1, 1.0, quiet, [fault])
    assert r["result"] in ("ask", "error", "done", "info") or r["end"][0] == "done", (r["end"], r["trouble"])
    assert r["took"] < 20


@pytest.mark.parametrize("option", ["temperature", "chat_template_kwargs", "max_tokens"])
def test_an_option_the_server_refuses_is_left_out(quiet, option):
    assert one(1, 0.0, quiet, refuse=[option])["result"] == "right"


if __name__ == "__main__":
    how = steps_ahead if "ahead" in sys.argv else right_steps
    wait = next((float(x[6:]) for x in sys.argv if x.startswith("delay=")), 0.0)
    kinds = SLIPS if "slips" in sys.argv else FAULTS
    sys.argv = [x for x in sys.argv if x not in ("ahead", "slips") and not x.startswith("delay=")]
    runs, rate = int(sys.argv[1]) if len(sys.argv) > 1 else 200, float(sys.argv[2]) if len(sys.argv) > 2 else 0.4
    for part, answer in (("foreground", lambda: 7), ("is_own", lambda h: False), ("locked", lambda: False)):
        setattr(agent_module.win32, part, answer)
    count, blame, shown = collections.Counter(), collections.Counter(), 0
    took, turns = [], []
    for seed in range(runs):
        r = one(seed, rate, setattr, kinds, answer_with=how, delay=wait)
        count[r["result"]] += 1
        took.append(r["took"])
        turns.append(r["turns"])
        if r["result"] != "right":
            blame.update(r["made"])
            if shown < 4 or r["result"] in ("hung", "crashed", "false success") and shown < 10:
                shown += 1
                print(f"\n--- seed {seed}: {r['result']} {r['end']} {r['trouble']} {r['made']}\n   " + "\n   ".join(h[:170] for h in r["history"][-14:]))
    print(f"\n{runs} runs with {rate:.0%} mistakes: {dict(count)}")
    print(f"turns {np.median(turns):.0f} (three without mistakes), seconds {np.median(took):.2f}, longest {max(took):.1f}")
    print("mistakes in the runs that didn't finish:", blame.most_common(12))
