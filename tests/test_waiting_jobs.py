"""Several jobs, one after the other or at once: the newest counts, older ones wait for “continue”, and none is ever lost.
The model is made up, and so is the PC."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from flugs import agent as module
from flugs import unfinished
from flugs.agent import Agent, Guess
from flugs.brain import Brain, BrainError
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.uia import Element
from flugs.win32 import Window

HOUSE, SEATS, REPORT = "draw a house with mountains in paint", "book two tickets for the late show", "email Asha the monthly report"
LOOK, CLICK = {"do": "look"}, {"do": "click", "id": 1}


class Model:
    def __init__(self, plays):
        self.plays, self.asked, self.thought = plays, [], []

    def stream(self, messages, careful=False):
        self.asked.append(messages)
        self.thought.append(careful)
        yield "\n".join(json.dumps(x) for x in self.plays(len(self.asked)))


class Bench:
    def __init__(self, monkeypatch, tmp_path):
        monkeypatch.setattr(unfinished, "FILE", tmp_path / "unfinished.json")
        for name, value in {"foreground": 7, "is_own": False, "locked": False, "activate": None, "stay_awake": None}.items():
            monkeypatch.setattr(module.win32, name, lambda *a, v=value: v)
        self.told = []
        self.a = a = Agent(Settings(review_seconds=0, send_images=False), lambda kind, value=None: self.told.append((kind, value)))
        a.watcher.first_look, a.watcher.settled, a.watcher.version = lambda *_: None, lambda since: True, 3
        self.looks, self.still = 0, False
        a._observe = lambda since=0.0, **_: self.screen()
        a.executor.run = lambda action, obs: "ok"

    def screen(self):
        self.looks += not self.still
        return Observation(Window(7, "Notes", "x", 1, "notes.exe"), [], [Element(1, "button", "Save", (0, 20, 50, 35)), Element(2, "text", f"look {self.looks}", (0, 50, 50, 65))],
                           (0, 0), (100, 100), version=3)

    def says(self, text):
        """Well after the words before."""
        self.a._last_words = -1e9
        self.a._inbox.append(text)

    def job(self, text, plays):
        self.says(text)
        model, self.a._stop = Model(plays), False
        try:
            self.a._task(model)
        finally:
            self.a._at_it = self.a._stop = False
        return model

    def stopped(self, text):
        def plays(n):
            self.a._stop = n > 1
            return [CLICK if n == 1 else LOOK]
        return self.job(text, plays)

    @property
    def now(self):
        asked = self.a.plan.requests
        return [asked.items[n - 1][0] for n in asked.now()]


@pytest.fixture
def bench(monkeypatch, tmp_path):
    return Bench(monkeypatch, tmp_path)


def test_continue_means_the_newest_one_that_did_not_come_to_its_end(bench):
    bench.job(HOUSE, lambda n: [{"do": "plan", "steps": ["walls", "roof", "hills"]}, CLICK] if n == 1 else [{"do": "ask", "text": "?"}])
    bench.a._asked = False
    bench.stopped(SEATS)
    bench.job("continue", lambda n: [{"do": "ask", "text": "Which seats?"}])
    assert bench.now == [SEATS]


@pytest.mark.parametrize("ended", [True, False])
def test_continue_does_not_bring_back_what_was_finished(bench, ended):
    """The window of an older job comes into view again, and “continue” alone doesn't say that this job was done."""
    fine = lambda n: [CLICK] if n == 1 else [{"do": "done", "text": "That is done."}]  # noqa: E731
    bench.job(HOUSE, fine)
    (bench.job if ended else lambda text, _: bench.stopped(text))(SEATS, fine)
    asked = bench.job("continue", lambda n: [{"do": "ask", "text": "With what?"}]).asked[0]
    said = "Nothing is waiting" in str(asked)
    assert said == ended
    assert bench.now == ([] if ended else [SEATS])


def test_two_that_wait_are_both_brought_back_the_newest_first(bench):
    def plays(n):
        if n in (1, 3):
            bench.says(SEATS if n == 1 else REPORT)
            return [LOOK]
        return [{"do": "sort", "as": "instead"}, CLICK] if n < 5 else [{"do": "done", "text": "Sent."}]
    bench.job(HOUSE, plays)
    bench.job("continue", lambda n: [CLICK] if n == 1 else [{"do": "done", "text": "Booked."}])
    assert ("done", "Booked.") in bench.told and any(HOUSE in str(v) and "still waiting" in str(v) for k, v in bench.told[-3:])
    bench.job("continue", lambda n: [CLICK] if n == 1 else [{"do": "ask", "text": "What colour?"}])
    assert bench.now == [HOUSE]


def test_a_question_about_the_newer_one_does_not_start_the_older_one(bench):
    def plays(n):
        if n == 1:
            bench.says(SEATS)
            return [LOOK]
        return [{"do": "ask", "text": "Which seats do you want for the late show?"}]
    bench.job(HOUSE, plays)
    assert bench.a._asked and not any("stays on the screen" in x for x in bench.a.history)
    bench.job("the two in the middle", lambda n: [CLICK] if n == 1 else [{"do": "done", "for": 2, "text": "Booked."}])
    assert ("done", "Booked.") in bench.told and any(HOUSE in str(v) and "continue" in str(v) for k, v in bench.told if k == "info")


def test_one_more_thing_after_the_newer_one_leaves_the_oldest_alone(bench):
    def plays(n):
        if n < 3:
            bench.says(SEATS if n == 1 else "and after that also " + REPORT)
            return [LOOK]
        return [[{"do": "sort", "as": "new"}, {"do": "done", "for": 2, "text": "Booked."}], [{"do": "done", "for": 3, "text": "Sent."}]][n - 3]
    model = bench.job(HOUSE, plays)
    assert len(model.asked) == 4 and any("Go on with request 3" in x for x in bench.a.history) and not any("Go on with request 1" in x for x in bench.a.history)


def test_done_said_twice_without_a_number_leaves_the_older_one_open(bench):
    def plays(n):
        if n == 1:
            bench.says(SEATS)
            return [LOOK]
        return [CLICK] if n == 2 else [{"do": "done", "text": "Booked."}]
    bench.job(HOUSE, plays)
    assert bench.a._left.requests.open() == [1] and bench.a._well and bench.now == [SEATS]


def test_what_was_put_aside_still_waits_after_a_restart(bench):
    def plays(n):
        if n == 1:
            bench.says(SEATS)
            return [LOOK]
        bench.a._stop = n > 2
        return [CLICK]
    bench.job(HOUSE, plays)
    again = Agent(Settings(), lambda *_: None)
    again.bring_back()
    assert [again.plan.requests.items[n - 1][0] for n in again.plan.requests.now()] == [SEATS] and len(again.plan.requests.open()) == 2


def test_words_while_the_pc_is_locked_wait_quietly(bench, monkeypatch):
    until = [0.0]
    monkeypatch.setattr(module.win32, "locked", lambda: time.monotonic() < until[0])

    def plays(n):
        if n == 2:
            until[0] = time.monotonic() + 0.6
            bench.says("click yes on that")
            return [LOOK]
        return [CLICK] if n == 1 else [{"do": "done", "for": "all", "text": "ok"}]
    bench.job(HOUSE, plays)
    assert sum("locked" in str(v) for _, v in bench.told) == 1 and any(x.startswith("OK click") for x in bench.a.history)


@pytest.mark.parametrize("way", ["part", "instead"])
def test_words_that_come_as_the_history_is_cut_keep_the_request(bench, way):
    bench.a.history = [f"OK earlier {i}" for i in range(100)]

    def plays(n):
        if n == 1:
            bench.a.history += [f"OK click {i}" for i in range(module.HISTORY_LIMIT - len(bench.a.history) - 1)]
            bench.says("with a red roof please and birds")
            return [LOOK]
        if n == 2:
            return [{"do": "sort", "as": way}, CLICK]
        if n == 3:
            assert bench.a._job < len(bench.a.history)
            bench.a.history += [f"OK click x{i}" for i in range(module.HISTORY_LIMIT)]
            return [CLICK]
        bench.a._stop = True
        return [LOOK]
    model = bench.job(HOUSE, plays)
    assert HOUSE in str(model.asked[-1]) and "with a red roof" in str(model.asked[-1])


def test_giving_up_on_one_request_says_nothing_about_the_next(bench):
    bench.still, bench.a.watcher.last_change, bench.a.watcher.wait = True, 0, lambda s=0: time.sleep(s)
    bench.a._idle, bench.a._idle_since, bench.a._idle_on, bench.a._idle_told = 24, -1e9, bench.screen(), 2
    model = bench.job("try again and press Save", lambda n: [LOOK] if n == 1 else [CLICK, LOOK] if n == 2 else [{"do": "done", "text": "Saved."}])
    assert len(model.asked) == 3 and ("done", "Saved.") in bench.told


def test_a_quick_command_that_fails_is_checked_against_its_own_words(bench, monkeypatch):
    bench.job("write to Ravi that I am late but don't send it", lambda n: [{"do": "done", "text": "It is written."}])

    def fails(action, obs):
        raise ActionFailed("something else covers it")
    bench.a.executor.run = fails
    monkeypatch.setattr(module.win32, "monitor_of", lambda hwnd: SimpleNamespace(box=(0, 0, 100, 100)))
    monkeypatch.setattr(module.win32, "monitors", lambda: []), monkeypatch.setattr(module.win32, "describe", lambda hwnd: bench.screen().window)
    monkeypatch.setattr(bench.a, "_moves", lambda *_: None)
    bench.a.inspector.elements = lambda *_, **__: bench.screen().elements
    bench.a._inbox = ["click Save"]
    assert not bench.a._instant() and bench.a._inbox == ["click Save"] and not any("USER: click Save" in x for x in bench.a.history)
    bench.a._task(Model(lambda n: [{"do": "ask", "text": "?"}]))
    assert bench.a._request == "click Save" and any(x.startswith("FAILED click") for x in bench.a.history)


def test_a_short_answer_to_a_long_request_needs_no_thought(bench):
    model = bench.job("book two tickets for the film tomorrow evening after 5", lambda n: [{"do": "ask", "text": "Which month?"}])
    assert model.thought == [True] and bench.job("June", lambda n: [{"do": "ask", "text": "Sure?"}]).thought == [False]


def test_places_and_instructions_of_the_last_job_do_not_spoil_what_is_read_ahead(bench):
    """What the server reads before they have finished speaking has to be the beginning of what it is asked then."""
    a = bench.a
    a.history = ["USER: make some slides on rivers", "OK click id=4 x=20 y=30: clicked"]
    a._kits = {"slides"}
    a._forget_places()
    screen = bench.screen()
    before = a.messages(screen, ahead=True)
    model = bench.job("open the calendar", lambda n: [{"do": "done", "text": "ok"}])
    assert model.asked[0][:2] == before[:2] and "For slides" not in before[0]["content"]


class Server(BaseHTTPRequestHandler):
    how, posts, ended = "thinks", 0, []

    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        Server.posts += 1
        self.send_response(200), self.send_header("content-type", "text/event-stream"), self.send_header("connection", "close"), self.end_headers()

        def put(what):
            self.wfile.write(f"data: {json.dumps(what)}\n\n".encode()), self.wfile.flush()
        begun = time.monotonic()
        try:
            if Server.how == "breaks" and Server.posts == 1:
                put({"error": {"message": "engine restarted", "code": 500}})
            elif Server.how == "breaks":
                put({"choices": [{"delta": {"content": "fine"}}]})
            while Server.how == "thinks" and time.monotonic() - begun < 4:
                put({"choices": [{"delta": {"reasoning_content": "hm "}}]}), time.sleep(0.05)
        except OSError:
            pass
        Server.ended.append(time.monotonic() - begun)


@pytest.fixture
def brain():
    Server.posts, Server.ended = 0, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Brain(Settings(server_url=f"http://127.0.0.1:{server.server_port}/v1", model="m"))
    server.shutdown()


@pytest.mark.parametrize("early", [True, False])
def test_a_reply_that_nobody_wants_any_more_stops_thinking_too(brain, early):
    Server.how, messages = "thinks", [{"role": "system", "content": "s"}]
    begun = time.monotonic()
    if early:
        guess = Guess(brain, "x", None, messages, careful=True)
        time.sleep(0.3)
        guess.close()
    else:
        with pytest.raises(module.Stale):
            list(Agent(Settings(), lambda *_: None)._tokens(brain.stream(messages, careful=True), lambda: time.monotonic() - begun > 0.3))
    while not Server.ended and time.monotonic() - begun < 6:
        time.sleep(0.05)
    assert Server.ended[0] < 2.5


def test_an_engine_that_starts_again_is_asked_again(brain):
    Server.how = "breaks"
    assert "".join(brain.stream([{"role": "system", "content": "s"}])) == "fine" and Server.posts == 2


def test_a_server_that_is_not_found_at_once_is_tried_again(brain, monkeypatch):
    monkeypatch.setattr("flugs.brain.PAUSES", (0, 0, 0))
    tries = []

    def once(body):
        tries.append(1)
        raise httpx.ConnectTimeout("no answer")
        yield
    monkeypatch.setattr(brain, "_once", once)
    with pytest.raises(BrainError):
        list(brain.stream([{"role": "system", "content": "s"}]))
    assert len(tries) == 4
