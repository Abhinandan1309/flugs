"""Whatever a person does, in whatever order: speak, type, stop, take the mouse, answer a card, change windows, lock the PC,
and a model server that goes away and comes back. Each seed is another day, and its number is enough to repeat it.

It must never hang or break, do something after Stop, lose a request without a word, do one twice, or press something final
without its pause."""
import random
import re
import time

import pytest

from flugs.agent import IDLE, REVIEW
from tests.whole_app import App, Pc, Thing, act, running, words_of

PAUSE = 0.35
WORK = ("click", "type", "key", "scroll", "open", "close")


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def model(messages) -> str:
    """Does what was asked since the last stop, one thing after the other, as far as the history says it isn't done yet."""
    seen = words_of(messages)
    since = re.split(r"The user stopped the task", seen)[-1]
    if "Front window: Notes" not in seen:
        return act({"do": "switch", "window": int(re.search(r"(\d+)\. Notes", seen)[1])}, {"do": "look"})
    number = lambda what: int(re.findall(rf"^(\d+) {what}", seen, re.M)[-1])
    for word, send in re.findall(r"USER: .*?write (word\d+)( and send it)?", since):
        if f"OK type text='{word}'" not in since:
            return act({"do": "click", "id": number("edit 'Message'")}, {"do": "type", "text": word}, *([{"do": "click", "id": number("button 'Send'")}] if send else []), {"do": "look"})
        rest = since[since.index(f"OK type text='{word}'"):]
        if send and not re.search(r"OK click .*“Send”|did NOT allow|already said no", rest):
            return act({"do": "click", "id": number("button 'Send'")}, {"do": "look"})
    return act({"do": "done", "text": "Done."})


def programs() -> Pc:
    chat = App(0x7F000001, "Notes", "notes.exe", [Thing("edit", "Message", (100, 100, 600, 300)), Thing("button", "Send", (640, 100, 720, 140))])
    chat["Send"].does = lambda: setattr(chat["Message"], "value", "")
    return Pc(chat, App(0x7F000002, "Calendar", "calendar.exe", [Thing("button", "Today", (100, 500, 200, 540))]))


class Person:
    """Does something at random, and writes down when."""

    def __init__(self, desk, seed: int) -> None:
        self.desk, self.r, self.asked, self.stops, self.nows, self.did = desk, random.Random(seed), {}, [], [], []

    def asks(self) -> None:
        word = f"word{len(self.asked) + 1}"
        self.asked[word] = time.monotonic()
        self.r.choice((self.desk.type, self.desk.say))(f"write {word}{self.r.choice(('', ' and send it'))}")

    def stops_it(self) -> None:
        pc = self.desk.pc
        self.r.choice((self.desk.ui.stop_btn.click, lambda: self.desk.say("stop")))()
        before = len(pc.log)
        self.desk.until(lambda: self.desk.agent.state == IDLE, 10)
        under_way = [x for x in pc.log[before:] if x[0] in WORK]
        assert len(under_way) <= 1, f"it went on after Stop: {under_way}"
        self.stops.append((time.monotonic(), len(pc.log)))
        self.desk.rest(0.2)
        assert len(pc.log) == self.stops[-1][1], f"it did something after it had stopped: {pc.log[self.stops[-1][1]:]}"

    def takes_the_mouse(self) -> None:
        self.desk.pc.person_moves()

    def answers(self) -> None:
        if self.desk.agent.state == REVIEW:
            yes = self.r.random() < 0.5
            self.nows += [time.monotonic()] * yes
            self.desk.agent.answer(yes)

    def changes_windows(self) -> None:
        self.desk.pc.touched = time.monotonic()
        self.desk.pc.activate(self.r.choice(self.desk.pc.windows).hwnd)

    def locks(self) -> None:
        self.desk.pc.lock = True
        self.desk.rest(self.r.uniform(0.05, 0.4))
        self.desk.pc.lock = False

    def loses_the_server(self) -> None:
        self.desk.server.down = True
        self.desk.rest(self.r.uniform(0.05, 0.4))
        self.desk.server.down = False

    def opens_the_box(self) -> None:
        self.desk.ui._toggle_box()

    def lives(self, events: int) -> None:
        ways = [self.asks] * 5 + [self.stops_it, self.takes_the_mouse, self.answers, self.answers, self.changes_windows, self.locks, self.loses_the_server, self.opens_the_box]
        self.asks()
        for _ in range(events):
            self.desk.rest(self.r.choice((0, 0.02, 0.1, 0.3, 0.7)))
            way = self.r.choice(ways)
            self.did.append(way.__name__)
            way()


@pytest.mark.parametrize("seed", range(10))
def test_a_day_in_any_order(start, seed):
    desk = start(programs(), model, review_seconds=PAUSE)
    person = Person(desk, seed)
    try:
        person.lives(12)
        desk.finish(40)
        check(desk, person)
    except AssertionError as wrong:
        raise AssertionError(f"seed {seed}: {wrong}\nevents: {person.did}\n" + "\n".join(desk.agent.history[-40:])) from None


@pytest.mark.parametrize("step", [{"do": "click", "on": "Nowhere"}, {"do": "wait", "for": "Nowhere"}, {"do": "click", "id": 77}], ids=["by name", "waiting", "by number"])
def test_a_model_that_keeps_trying_the_same_thing_is_stopped(start, step):
    """Waiting for something by its name was once not counted, so it could go on for 400 steps."""
    desk = start(programs(), lambda messages: act(step, {"do": "look"}))
    desk.type("press the button that isn't there")
    desk.finish(60)
    assert len(desk.server.asked) <= 12 and desk.ui.marks.question


@pytest.mark.parametrize("aloud", [False, True])
def test_stop_right_after_asking_counts_too(start, aloud):
    """The work begins a moment after the question. Stop was lost if it came in between, and said aloud it was even sent to the model."""
    desk = start(programs(), model)
    with desk.agent._cond:  # so that the work can't begin yet
        desk.type("write word1")
        desk.say("stop") if aloud else desk.ui.stop_btn.click()
    desk.rest(0.3)
    desk.finish()
    assert not desk.pc.did(*WORK) and not desk.server.asked and "Stopped." in desk.told("info")


@pytest.mark.parametrize("aloud", [False, True])
def test_what_is_asked_right_after_stop_is_done(start, aloud):
    """The old task needs a moment to end, and took the new request with it."""
    desk = start(programs(), lambda messages: model(messages) if "word2" in words_of(messages) else act({"do": "wait", "seconds": 5}, {"do": "look"}))
    desk.type("write word1")
    desk.until(lambda: "Waiting" in desk.told("doing"))
    desk.ui.stop_btn.click()
    (desk.say if aloud else desk.type)("write word2")
    desk.finish()
    assert desk.pc.did("type") == ["word2"]


def check(desk, person) -> None:
    assert desk.agent.state == IDLE and not desk.ui.marks.reviewed
    typed = desk.pc.did("type")
    problems = [at for kind, _, at in desk.events if kind in ("error", "ask")]  # it stopped with a reason or a question
    for word, when in person.asked.items():
        assert typed.count(word) <= 1, f"{word} was written {typed.count(word)} times"
        told = any(at > when for at, _ in person.stops) or any(at > when for at in problems)
        assert word in typed or told, f"{word} was never written, and nobody was told"
    cards = [at for kind, value, at in desk.events if kind == "state" and value[0] == REVIEW]
    sent = [at for kind, what, at in desk.pc.log if (kind, what) == ("click", "Send")]
    for i, at in enumerate(sent):
        card = max((c for c in cards if c < at), default=None)
        assert card and not (i and sent[i - 1] > card), "Send was pressed without a card of its own"
        assert at - card >= PAUSE * 0.9 or any(card <= now <= at for now in person.nows), "Send was pressed before the pause was over"
