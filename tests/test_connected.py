"""Are the parts really connected in the running app? Each has tests of its own, but a feature is also dead when nothing
reaches it, or when what it reports reaches nobody. So here the whole app runs, on a made-up PC (see whole_app.py)."""
import contextlib
import json
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from flugs import kits, mic, telling, voice
from flugs.agent import CONFIRM, PAUSED, REVIEW, WORKING, Agent
from flugs.brain import JSON_ACTIONS, SHORT_ACTIONS, ActionParser
from flugs.config import Settings
from flugs.executor import REQUIRED, Executor, validate
from tests.whole_app import App, Pc, Thing, act, running, words_of

NOTE, SEND, SAVE = ({"do": "click", "id": i} for i in (1, 2, 3))
LOOK, DONE = {"do": "look"}, {"do": "done", "text": "Finished."}


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def library() -> Pc:
    """A chat to write in, and a program that isn't open yet."""
    chat = App(0x7F000001, "Zorblat - Notes", "notes.exe", [Thing("edit", "Text", (100, 100, 600, 300)), Thing("button", "Send", (640, 100, 720, 140)),
                                                            Thing("button", "Save", (640, 160, 720, 200)), Thing("button", "Scroll", (640, 220, 720, 260))])
    chat["Send"].does = lambda: (chat.things.append(Thing("text", f"You: {chat['Text'].value}", (100, 400, 600, 430))), setattr(chat["Text"], "value", ""))
    pc = Pc(chat)
    pc.installed["Ledger"] = App(0x7F000002, "Ledger", "ledger.exe", [Thing("button", "New entry", (50, 50, 150, 90))])
    return pc


# ------------------------------------------------------------ the check that nothing goes wrong unseen

@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_failure_out_of_sight_is_noticed(nothing_goes_wrong_unseen, capsys):
    """Tests the check in conftest.py, which looks after every other test."""
    seen, qt = nothing_goes_wrong_unseen, QApplication.instance() or QApplication([])

    def goes_wrong():
        raise ValueError("on purpose")

    def noticed() -> str:
        text, seen.found[:] = seen.tell(), []
        return text
    thread = threading.Thread(target=goes_wrong, name="helper")
    thread.start(), thread.join()
    assert "helper" in noticed()
    with ThreadPoolExecutor(1) as pool:
        left = pool.submit(goes_wrong)
        left.add_done_callback(lambda task: task.exception())  # looked at, but nobody was told
        fetched = pool.submit(goes_wrong)
        with pytest.raises(ValueError):
            fetched.result()
    assert len(seen.found) == 1 and "nobody asked" in noticed(), "only the one whose result nobody asked for"
    QTimer.singleShot(0, goes_wrong)
    for _ in range(5):
        qt.processEvents()
    assert "Qt callback" in noticed()
    agent = Agent(Settings(), lambda *e: None)
    del agent.index  # as if it had never been connected
    with contextlib.suppress(AttributeError):  # swallowed, as a “try … except” in the app would
        agent.names()
    assert "index" in noticed()


# ------------------------------------------------------------ from the text box to the click and back

@pytest.mark.parametrize("short", [False, True])
def test_a_typed_request_goes_all_the_way_and_the_answer_comes_back(start, short):
    """In both ways of writing actions that the models are taught."""
    first = 'click 1\ntype "two of them"\nclick 3\nlook\n' if short else act(NOTE, {"do": "type", "text": "two of them"}, SAVE, LOOK)
    desk = start(library(), [first, 'done "Finished."\n' if short else act(DONE)], short_actions=short)
    desk.ask("write two of them and save")
    assert desk.pc.did("click", "type") == ["Text", "two of them", "Save"] and desk.told("done") == ["Finished."]
    assert "Finished." in desk.ui.status.text() and ("user", "write two of them and save") in desk.ui.lines
    assert len(desk.told("tapped")) == 2, "the ring where the mouse clicks"
    assert len(desk.server.asked) == 2, "one look at the start and one at the result"


def test_the_last_line_counts_even_without_a_line_break(start):
    """Models often end a reply right after the last word."""
    desk = start(library(), ["click 3", 'done "Saved."'], short_actions=True)
    desk.ask("do save it for me please")
    assert desk.pc.did("click") == ["Save"] and desk.told("done") == ["Saved."]


def test_simple_commands_need_no_model_and_what_they_name_is_found(start):
    desk = start(library())
    for said in ("scroll down", "click save", "press tab", "open ledger"):
        desk.ask(said)
    assert not desk.server.asked and desk.pc.did("scroll", "click", "key", "open") == ["5", "Save", "tab", "Ledger"]


def test_what_happens_on_the_way_is_shown(start):
    desk = start(library(), [act({"do": "plan", "steps": ["Write", "Save"]}, NOTE, {"do": "note", "text": "Halfway", "name": "news"}, {"do": "point", "id": 3}, LOOK),
                            act({"do": "clear", "name": "news"}, {"do": "plan", "done": [1, 2]}, DONE)])
    desk.ask("write it and save")
    assert desk.told("plan")[-1] == (2, 2) and ("note", "Halfway") in desk.ui.lines
    assert not desk.ui.marks.named.get("news") and not desk.agent.shown.get("news")
    assert set(desk.agent.executor.overlays) == {int(desk.ui.winId()), *desk.ui.marks.handles()}, "clicks have to pass through every card that is up"


def test_how_far_it_is_in_a_long_job_stays_in_view(start):
    desk = start(library(), [act({"do": "plan", "steps": ["Write", "Save", "Send"]}, NOTE, {"do": "plan", "done": [1]}, {"do": "wait", "seconds": 3}, LOOK)])
    desk.type("write it, save it and send it")
    desk.until(lambda: "2 of 3" in desk.ui.job.toolTip())


# ------------------------------------------------------------ the cards

def buttons(card) -> dict[str, QPushButton]:
    return {b.text(): b for b in card.findChildren(QPushButton)}


@pytest.mark.parametrize("press, sent", [("Cancel", False), ("Send now", True), (None, True)])
def test_the_card_before_sending_decides(start, press, sent):
    desk = start(library(), [act(NOTE, {"do": "type", "text": "On my way"}, SEND, LOOK)], review_seconds=0.4 if press is None else 30.0)
    desk.type("send On my way")
    desk.until(lambda: desk.agent.state == REVIEW and desk.ui.marks.reviewed)
    assert "Send" not in desk.pc.did("click"), "it was pressed before the pause"
    if press:
        desk.until(lambda: desk.server.looks)  # the second look, while the card is up
        buttons(desk.ui.marks.reviewed)[press].click()
    desk.finish()
    assert desk.pc.did("click").count("Send") == sent and not desk.ui.marks.reviewed
    assert desk.server.looks == 1


def test_a_second_look_that_objects_holds_it_back(start):
    desk = start(library(), [act(NOTE, {"do": "type", "text": "On my way"}, SEND, LOOK)], review_seconds=30.0)
    desk.server.judge = lambda messages: "STOP: it goes to somebody else"
    desk.ask("send On my way")
    assert "Send" not in desk.pc.did("click") and "somebody else" in words_of(desk.server.asked[-1]["messages"])


def test_a_question_is_answered_on_its_card_and_the_same_task_goes_on(start):
    desk = start(library(), [act({"do": "ask", "text": "Which one?", "options": ["Red", "Blue"]}), act(NOTE, {"do": "type", "text": "Blue"}, LOOK), act(DONE)])
    desk.type("write the colour")
    desk.until(lambda: desk.ui.marks.question)
    buttons(desk.ui.marks.question)["Blue"].click()
    desk.finish()
    heard = words_of(desk.server.asked[1]["messages"])
    assert desk.pc.did("type") == ["Blue"] and "write the colour" in heard and "Which one?" in heard and "USER: Blue" in heard

def test_with_allow_once_switched_on_only_a_click_allows_it(start):
    """Anyone in the room can say yes."""
    desk = start(library(), [act(NOTE, {"do": "type", "text": "On my way"}, SEND, LOOK)], ask_first=True)
    desk.type("send On my way")
    desk.until(lambda: desk.agent.state == CONFIRM and desk.ui.ask.isVisible())
    desk.say("yes")
    desk.rest(0.2)
    assert desk.agent.state == CONFIRM and "Send" not in desk.pc.did("click")
    buttons(desk.ui.ask)["Allow once"].click()
    desk.finish()
    assert desk.pc.did("click").count("Send") == 1


@pytest.mark.parametrize("action, log", [
    ({"do": "drag", "id": 1, "to_id": 3}, [("move", "350,200"), ("click", "Text"), ("move", "680,180")]), ({"do": "move", "id": 3}, [("move", "680,180")]),
    ({"do": "click", "id": 3, "button": "right"}, [("move", "680,180"), ("right click", "Save")]), ({"do": "scroll", "amount": -4}, [("move", "500,380"), ("scroll", "-4")]),  # the pointer lay below the window
    ({"do": "place", "where": "left", "window": 1}, [("place", "left")]), ({"do": "close", "window": 1}, [("close", "Zorblat - Notes")])], ids=lambda x: x["do"] if isinstance(x, dict) else "")
def test_the_other_ways_to_touch_the_pc_reach_it(start, action, log):
    desk = start(library(), [act(action, LOOK), act(DONE)], pointer_speed="instant")
    desk.ask("arrange it")
    steps = [x[:2] for x in desk.pc.log]
    if action["do"] == "drag":
        assert steps[:2] == log[:2] and steps[-1] == log[-1], "press, move and let go; how it gets there may change"
    else:
        assert steps == log


# ------------------------------------------------------------ the person comes first

def test_the_mouse_pauses_it_and_escape_twice_stops_it(start):
    desk = start(library(), lambda messages: act({"do": "wait", "seconds": 0.1}, LOOK))
    desk.type("wait until I say stop")
    desk.until(lambda: len(desk.server.asked) > 1 and desk.agent.takeover.active)
    desk.rest(0.45)  # the hand that pressed Enter may come to rest
    desk.pc.person_moves()
    desk.until(lambda: ("state", (PAUSED, None)) in [e[:2] for e in desk.events])
    desk.until(lambda: desk.agent.state == WORKING)  # by itself, once the hand has left the mouse
    desk.agent.takeover._real_key(0x1B), desk.agent.takeover._real_key(0x1B)
    desk.finish()
    assert "Stopped." in desk.told("info")


def test_while_it_is_paused_it_still_listens_and_shows_it(start, monkeypatch):
    """The bar went on saying “Paused” while they spoke, as if nobody was listening."""
    desk = start(library(), lambda messages: act({"do": "wait", "seconds": 0.1}, LOOK))
    desk.type("wait until I say stop")
    desk.until(lambda: len(desk.server.asked) > 1 and desk.agent.takeover.active)
    desk.rest(0.45)
    desk.pc.person_moves()
    desk.until(lambda: desk.agent.state == PAUSED)
    monkeypatch.setattr(desk.agent.takeover, "let_go", lambda: 0.0)  # they hold on to the mouse
    monkeypatch.setattr(type(desk.ui.voice), "on", True)
    desk.ui._on_voice("hearing", "")
    desk.ui._on_voice("words", "go on")
    assert desk.agent.state == PAUSED and desk.ui.status.text() == "go on"
    desk.ui._on_voice("heard", "go on with it please")
    desk.until(lambda: desk.agent.state == WORKING)  # who asks for something has handed it back
    desk.agent.takeover._real_key(0x1B), desk.agent.takeover._real_key(0x1B)
    desk.finish()


# ------------------------------------------------------------ speech

class Hears:
    """The speech model: it hears what the test says next, and keeps the names it was told to expect."""

    def __init__(self) -> None:
        self.next, self.expected = "", []

    def expect(self, names) -> None:
        self.expected = list(names)

    def follow(self, audio, known, live=False):
        return voice.Heard([(w, i * 0.1) for i, w in enumerate(self.next.split())], len(audio) / voice.RATE)


def test_what_is_said_into_the_microphone_reaches_the_pc(start, monkeypatch):
    """With the names from the screen, the open windows, the programs and what it was asked to remember."""
    class Microphone:
        def __init__(self, hear, *_):
            Microphone.hear = staticmethod(hear)

        def __getattr__(self, name):
            return lambda: None

    monkeypatch.setattr(mic, "Microphone", Microphone)
    monkeypatch.setattr(voice, "SpeechDetector", lambda: lambda block: block[0] > 0)
    monkeypatch.setattr("flugs.overheard.Speakers.follows", lambda *a: 0.0)  # a flat tone goes together with anything this PC happens to play
    desk = start(library(), [act({"do": "open", "target": "Ledger"}, {"do": "click", "on": "New entry"}, LOOK), act(DONE)], memory=["my manager is Quillon"])
    monkeypatch.setattr(voice, "model_ready", lambda: True)
    desk.ui.voice._transcriber = model = Hears()
    desk.ui.mic.click()
    desk.until(lambda: desk.ui._hearing == "listening")

    def say(text):
        model.next = text
        for block in [np.full(voice.BLOCK, 0.1, np.float32)] * 8 + [np.zeros(voice.BLOCK, np.float32)] * 24:
            Microphone.hear(block)
    say("Start a new entry in the ledger")
    desk.until(lambda: desk.told("done"))
    desk.finish()
    assert desk.pc.did("open", "click") == ["Ledger", "New entry"] and ("user", "🎙 Start a new entry in the ledger") in desk.ui.lines
    assert {"Flugs", "Zorblat", "Ledger", "Quillon"} <= set(model.expected)
    say("Click save")
    desk.until(lambda: any("Click save" in line for _, line in desk.ui.lines))
    desk.finish()
    desk.ui.stop_btn.click()  # in the moment the work ends it was meant for the work
    assert desk.ui.voice.on
    desk.ui._ended -= 2
    desk.ui.stop_btn.click()
    desk.until(lambda: not desk.ui._hearing)


# ------------------------------------------------------------ every action the models are taught

def taught() -> list[str]:
    lines = [x for text in (JSON_ACTIONS, SHORT_ACTIONS) for x in text.splitlines()]
    out = [m[0] for x in lines if (m := re.match(r'\{"do".*?\}(?=\s{2,}|$)', x))]
    out += [m[0].strip() for x in SHORT_ACTIONS.splitlines() if not x.startswith("{") and (m := re.match(r'(?:click|type|key|scroll|find|open|switch|close|wait|look|watch|done)\b.*?(?=\s{3,}|$)', x)) and len(x) > len(m[0])]
    return list(dict.fromkeys(out))


@pytest.mark.parametrize("line", taught())
def test_everything_the_models_are_taught_is_understood_checked_and_carried_out(line):
    (action,) = [a for p in [ActionParser()] for a in [*p.feed(line.replace("[...]", "[]").replace("[parts]", "[]") + "\n"), *p.finish()]]
    kind = action["do"]
    if not {"on", "for"} & set(action):  # those get the number of what they wait for first
        validate(action)
    by_the_agent = {"look", "watch", "say", "ask", "done", "note", "point", "clear", "style", "draw", "plan", "sort"}
    assert kind in REQUIRED and (kind in by_the_agent or hasattr(Executor, "_do_" + kind))
    if kind not in by_the_agent:
        shown = telling.doing(action, "Save", "", False, "Notes")
        assert shown and "{" not in shown and "_" not in shown, "what the person reads while it happens"


def test_the_rules_name_every_action():
    listed = {json.loads(f'"{m}"') for m in re.findall(r'"do":"(\w+)"', JSON_ACTIONS + kits.GUIDE)}
    # told when they can be used: the first three with the view or the rules, the last with the picture of hints
    assert listed | {"say", "shape", "read", "called"} >= set(REQUIRED), "the model never learns of the others"


def test_nothing_asks_windows_the_way_that_can_crash_python():
    """Python 3.12 could end with an access violation when Windows took over a second to say which version it is. The look for an access key asked that."""
    ask = "import _wmi, sys; _wmi.exec_query = lambda q: sys.exit('asked: ' + q); import flugs.config, platform; platform.win32_ver(); print(platform.uname().system)"
    done = subprocess.run([sys.executable, "-c", ask], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "Windows", done.stderr[-300:]
