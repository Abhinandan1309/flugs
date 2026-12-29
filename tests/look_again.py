"""Does looking again after a change help? The whole app on the made-up PC, with and without it.

    python -m tests.look_again DAYS [FIRSTSEED]

The model sees the true screen when it is asked, and plans one to four clicks by picture on it. What it can't know is what
the first of them will bring up. A click that lands on something else counts as wrong.
"""
import pathlib
import itertools
import random
import re
import statistics
import sys
import tempfile
import threading
import time
import zlib

import pytest

from flugs import config, cursor, details, icons, learned, screen, shortcuts, speak, ui, unfinished, win32
from tests.whole_app import App, Pc, Thing, act, running, words_of

WAITS = screen.REACT, screen.QUIET
THINK = 0.6  # seconds for each reply
MODES = {"now": {"look_again": False}, "spot": {"look_again": True}}
WORLDS = ("form", "menu", "banner", "page", "drawing", "dead ends")


def shade(name: str) -> int:
    """How light the made-up PC draws it. A real menu has words and edges, so two of the same plain grey would be unfair."""
    return zlib.crc32(repr((name, "", True, False)).encode()) >> 8 & 255


CHOICES = list(itertools.islice((n for i in itertools.count() if all(abs(shade(n := f"choice {i}") - s) > 25 for s in (200, *(shade(f"t{k}") for k in range(14))))), 4))


class World:
    """One window whose things have no names that Windows knows. `todo` is what still has to be clicked, in order."""

    def __init__(self, kind: str, seed: int) -> None:
        r = self.r = random.Random(f"{kind} {seed}")
        self.kind, self.wrong, self.done, self.route, self.tried = kind, [], False, "", []
        self.app = App(11, "Plan", "plan.exe")
        spots = [(x, y) for y in range(120, 700, 90) for x in range(40, 900, 120)]
        r.shuffle(spots)
        self.spots = spots
        self.things = [self._thing(f"t{i}", spots[i]) for i in range(14)]
        self.app.things = list(self.things)
        self.todo = [t for t in r.sample(self.things, r.randint(4, 7))]
        self.menu, self.steps = [], 0
        self.odd = r.randint(1, len(self.todo) - 1)  # the click that brings something up
        self.late = r.choice([0, 0.03, 0.12, 0.35])  # the last one comes later than anyone waits
        self.pc = Pc(self.app)
        self.pc.things_at = self.on_top  # what is drawn last is on top, and gets the click
        if kind == "dead ends":  # buttons that Windows knows, which do nothing
            for i, t in enumerate(self.things):
                t.kind, t.name = "button", f"Seat {i}"

    def on_top(self, x: int, y: int) -> list:
        app = self.pc.under(x, y)
        return [t for t in reversed(app.things) if t.rect[0] <= x < t.rect[2] and t.rect[1] <= y < t.rect[3]] if app else []

    def _thing(self, name, at, size=(80, 50)):
        t = Thing("image", name, (at[0], at[1], at[0] + size[0], at[1] + size[1]))
        t.does = lambda: self.hit(t)
        return t

    def hit(self, t) -> None:
        if self.kind == "dead ends":
            self.steps += 1
            self.tried.append(t.name)
            if t.name == "other way":
                self.done = True
            return
        want = self.menu[0] if self.menu else self.todo[0] if self.todo else None
        if t is not want:
            self.wrong.append(t.name)
            return
        if self.menu:
            self.app.things = [x for x in self.app.things if x not in self.menu]
            self.menu = []
            return
        self.todo.pop(0)
        self.steps += 1
        t.value = "on"  # it looks chosen now
        if self.steps == self.odd and self.todo:
            threading.Timer(self.late, self.change).start() if self.late else self.change()
        self.done = not self.todo

    def change(self) -> None:
        with self.pc.guard:
            if self.kind == "menu":
                nxt = self.todo[0].rect
                left, top = max(0, nxt[0] - 60), min(580, max(0, nxt[1] - 30))
                self.menu = [self._thing(name, (left, top + 40 * i), (200, 40)) for i, name in enumerate(CHOICES)]
                self.r.shuffle(self.menu)  # the first one is the right one, wherever it is in the list
                self.app.things = [*self.app.things, *self.menu]
            elif self.kind == "banner":
                for t in self.things:
                    l, a, r, b = t.rect
                    t.rect = l, a + 60, r, b + 60
                self.app.things = [*self.app.things, Thing("image", "banner", (0, 0, 1000, 60))]
            elif self.kind == "page":
                places = [t.rect for t in self.things]
                self.r.shuffle(places)
                for t, p in zip(self.things, places):
                    t.rect = p

    def plan(self, messages) -> str:
        time.sleep(THINK)
        with self.pc.guard:
            if self.done:
                return act({"do": "done", "text": "It is done."})
            size = 1000, 800
            at = lambda t: {"do": "click", "x": round((t.rect[0] + t.rect[2]) * 500 / size[0]), "y": round((t.rect[1] + t.rect[3]) * 500 / size[1])}
            if self.kind == "dead ends":
                said = words_of(messages)
                if re.search(r"^STUCK: ", said, re.M) or len(self.tried) >= 12:
                    if not any(t.name == "other way" for t in self.app.things):
                        self.app.things.append(self._thing("other way", (880, 60)))
                    return act(at(self.app.things[-1]), {"do": "look"})
                return act({"do": "click", "id": int(re.findall(rf"^(\d+) button 'Seat {len(self.tried)}'", said, re.M)[-1])}, {"do": "look"})
            if self.menu:
                return act(at(self.menu[0]), {"do": "look"})
            return act(*[at(t) for t in self.todo[:self.r.randint(1, 4)]], {"do": "look"})


class Drawing(World):
    """Shapes over each other: every step changes what is under the next, and that is meant."""

    def __init__(self, kind, seed):
        super().__init__(kind, seed)
        self.app.things = [Thing("image", "paper", (0, 0, 1000, 760))]
        self.paint, self.left = [], self.r.randint(5, 9)
        paper = self.app.things[0]
        paper.does = lambda: None
        self.planned = [(200 + 20 * i, 250 + 15 * i) for i in range(self.left)]
        whole = self.pc.click

        def click(name, up=False, at=None):
            if at:
                self.pc.at = at
            if up and getattr(self, "down", None) and self.pc.at != self.down:
                l, a = self.down
                self.app.things.append(Thing("image", f"shape {len(self.paint)}", (l, a, self.pc.at[0], self.pc.at[1])))
                self.paint.append((l, a))
                self.done = len(self.paint) >= self.left
            self.down = None if up else self.pc.at
            whole(name, up, at)
        self.pc.click = click

    def plan(self, messages) -> str:
        time.sleep(THINK)
        n = len(self.paint)
        if self.done:
            return act({"do": "done", "text": "It is drawn."})
        return act(*[{"do": "drag", "x": x, "y": y, "to_x": x + 420, "to_y": y + 380} for x, y in self.planned[n:n + 3]], {"do": "look"})


def alone(patch, folder: pathlib.Path) -> None:
    """As in conftest.py: nothing real is touched, and no round knows of another."""
    for module in (learned, icons, unfinished):
        patch.setattr(module, "FILE", folder / f"{module.__name__}.json")
    for module, name, value in ((speak.Talker, "say", lambda self, text, voice="": None), (cursor, "show", lambda on: None), (win32, "power", lambda how: None),
                                (config, "get_key", lambda url="": ""), (ui, "get_key", lambda url="": ""), (ui, "set_key", lambda value, url="": None),
                                (ui, "RESUME", folder / "resume.json")):
        patch.setattr(module, name, value)
    patch.setattr(shortcuts.set_up, "__defaults__", (folder / "Programs",))
    patch.setattr(shortcuts.starts_with_windows, "__defaults__", (folder / "Programs",))


def one(kind: str, seed: int, mode: str) -> dict:
    world, folder = (Drawing if kind == "drawing" else World)(kind, seed), pathlib.Path(tempfile.mkdtemp())
    with pytest.MonkeyPatch.context() as patch, running(patch, folder) as start:
        alone(patch, folder)
        desk = start(world.pc, world.plan, send_images=True, check_work=False, **MODES[mode])
        patch.setattr(screen, "REACT", WAITS[0])  # the waits of the real app, not the short ones of the other tests
        patch.setattr(screen, "QUIET", WAITS[1])
        begun = time.monotonic()
        try:
            desk.type("Set the plan up as we said")
            desk.finish(40)
            hung = False
        except AssertionError:
            hung = True
        took = time.monotonic() - begun
        return {"kind": kind, "seed": seed, "mode": mode, "finished": world.done and not hung, "wrong": len(world.wrong), "clean": world.done and not hung and not world.wrong,
                "seconds": took, "late": world.late, "replies": len(desk.server.asked), "stopped": desk.agent.looked_again, "tried": len(world.tried), "history": desk.agent.history[-14:], "log": "\n".join(details.lines(desk.agent))}


if __name__ == "__main__":
    runs, first = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 0
    one("form", 0, "now")  # the first start takes longer
    rows = []
    for seed in range(first, first + runs):
        for kind in WORLDS:
            for mode in random.Random(f"{seed}{kind}").sample(list(MODES), len(MODES)):  # in any order, so that none is always first
                rows.append(one(kind, seed, mode))
                if "-v" in sys.argv:
                    r = rows[-1]
                    print({k: v for k, v in r.items() if k not in ("history", "log")}, flush=True)
                    if not r["finished"]:
                        print("    " + "\n    ".join(h[:200] for h in r["history"]))
    print(f"{'':10} {'':5} {'finished':>9} {'no wrong click':>15} {'wrong clicks':>13} {'median s':>9} {'replies':>8} {'dropped':>8}")
    for kind in (*WORLDS, "all"):
        for mode in MODES:
            some = [r for r in rows if r["mode"] == mode and kind in (r["kind"], "all")]
            print(f"{kind:10} {mode:5} {sum(r['finished'] for r in some):4} of {len(some):<3} {sum(r['clean'] for r in some):6} of {len(some):<4} {sum(r['wrong'] for r in some):13} "
                  f"{statistics.median(r['seconds'] for r in some):9.1f} {statistics.mean(r['replies'] for r in some):8.1f} {sum(r['stopped'] for r in some):8}")
