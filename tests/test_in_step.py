"""What a step did can show late, in stages, or somewhere else, and a control can move while the model thinks. What is done and
what the model is told must still fit together. The made-up screen here answers as slowly as real programs do."""
import re
import threading
import time

import pytest

from flugs import outcome
from flugs import screen as screen_module
from flugs.executor import ActionFailed
from tests.whole_app import App, Pc, Thing, act, running, words_of

ROOM = "Room 12"


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        def go(*args, **settings):
            desk = begin(*args, **settings)
            monkeypatch.setattr(screen_module, "REACT", 0.2)  # as on a real PC
            monkeypatch.setattr(screen_module, "QUIET", 0.12)
            return desk
        yield go


def number(messages, name):
    return int(re.findall(rf"^(\d+) \w+ '{name}'", words_of(messages), re.M)[-1])


def later(pc, *steps):
    """(seconds, what happens then), counted from now."""
    for seconds, happens in steps:
        def go(happens=happens):
            with pc.guard:
                happens()
        threading.Timer(seconds, go).start()


def booking(pc, *steps):
    """A page whose button sets off `steps`, each a delay and a function that gets the page."""
    app = App(1, "Booking", "app.exe", [Thing("edit", "City", (100, 200, 400, 230))])
    app.things.insert(0, Thing("button", "Find rooms", (100, 100, 260, 140), does=lambda: later(pc, *((s, lambda f=f: f(app)) for s, f in steps))))
    pc.windows = [app]
    return app


def room(app):
    app.things.append(Thing("button", ROOM, (500, 300, 800, 400)))


def says(*replies, think=0.7, press="Find rooms"):
    """Presses the button first, along with whatever is in the first reply, and then gives the other replies one by one."""
    asked = []

    def model(messages):
        asked.append(words_of(messages))
        time.sleep(think)
        if len(asked) == 1 or not re.search(r"^(OK|FAILED) ", asked[-1], re.M):
            return act({"do": "click", "id": number(messages, press)}, *replies[0])
        shown = sum(1 for a in asked if re.search(r"^(OK|FAILED) ", a, re.M))
        return act(*replies[shown]) if shown < len(replies) else act({"do": "done", "text": "ok"})
    model.asked = asked
    return model


def after(text):
    return [line for line in (text if isinstance(text, list) else text.splitlines()) if line.startswith("AFTER THAT")]


LOOK, WAIT, WATCH = {"do": "look"}, {"do": "wait", "seconds": 1}, {"do": "watch", "seconds": 8}


@pytest.mark.parametrize("then", [LOOK, WAIT, WATCH], ids=lambda a: a["do"])
def test_a_late_answer_corrects_what_was_said_before(start, then):
    pc = Pc()
    booking(pc, (1.6, room))
    model = says([], *[[then]] * (1 if then is WATCH else 4))
    desk = start(pc, model)
    desk.ask("find rooms")
    assert "nothing on the screen has changed" in after(model.asked[1])[0]  # so it was at first
    (line,) = after(desk.agent.history)
    assert ROOM in line and "nothing" not in line


def test_nothing_yet_says_how_long_it_has_been(start):
    pc = Pc()
    booking(pc)
    model = says([], [WAIT], [WAIT])
    start(pc, model).ask("find rooms")
    times = [float(re.search(r"([\d.]+) s", after(a)[0])[1]) for a in model.asked if after(a)]
    assert times[0] < 1 and times[-1] > 2


def test_stages_end_with_what_is_there_now(start):
    pc = Pc()
    booking(pc, (0.2, lambda app: app.things.append(Thing("button", "Loading", (500, 100, 700, 200)))), (1.2, lambda app: app.things.pop()), (2.4, room))
    model = says([], [LOOK], [LOOK], [WAIT], [LOOK])
    desk = start(pc, model)
    desk.ask("find rooms")
    assert any("Loading" in after(a)[0] for a in model.asked if after(a))
    (line,) = after(desk.agent.history)
    assert ROOM in line


def test_what_came_and_went_again_is_not_nothing():
    class View:  # as much of a view as is needed
        def __init__(self, *names):
            self.elements = [Thing("button", n, (0, 0, 9, 9)).element(False) for n in names]
            self.window, self.grey = App(1, "Booking", "app.exe"), None
            self.window.cls = "Plain"
    import numpy as np
    empty, busy = View("Find rooms"), View("Find rooms", "Loading")
    empty.grey = busy.grey = np.zeros((100, 100), np.uint8)
    answer = outcome.Answer(empty, 0.0)
    assert "Loading" in answer.look(busy, 0.3)
    line = answer.look(empty, 1.2)
    assert "Loading" in line and "as it was" in line


def test_a_step_that_failed_and_then_worked_after_all(start):
    pc = Pc()
    app = booking(pc)
    model = says([], [LOOK], [LOOK])
    desk = start(pc, model)

    def click(a, obs):
        later(pc, (0.9, lambda: room(app)))
        raise ActionFailed("the line didn't show up")
    desk.agent.executor._do_click = click
    desk.ask("draw a line")
    assert not after(model.asked[1])  # nothing to add to the failure yet
    (line,) = after(desk.agent.history)
    assert ROOM in line


@pytest.mark.parametrize("images", [False, True])
def test_a_video_is_not_the_answer_to_a_click(start, images):
    pc, over = Pc(), threading.Event()
    app = booking(pc)
    video = Thing("other", "video", (500, 300, 900, 700))
    app.things.append(video)

    def play():
        while not over.wait(0.03):
            with pc.guard:
                video.value += "."
    threading.Thread(target=play, daemon=True).start()
    try:
        model = says([], [LOOK], [LOOK])
        desk = start(pc, model, send_images=images)
        desk.rest(1)
        desk.ask("find rooms")
    finally:
        over.set()
    (line,) = after(desk.agent.history)
    assert "nothing on the screen has changed" in line


@pytest.mark.parametrize("kind", ["button", "link", "listitem", "treeitem", "tabitem", "checkbox", "radio", "cell"])
def test_a_control_that_has_moved_is_followed(start, kind):
    pc = Pc()
    anna = Thing(kind, "Anna", (100, 200, 400, 230))

    def another_comes_in():
        anna.rect = (100, 230, 400, 260)
        app.things.append(Thing(kind, "Carl", (100, 200, 400, 230)))
    app = App(1, "People", "app.exe", [anna, Thing("button", "Refresh", (500, 100, 700, 140), does=another_comes_in)])
    pc.windows = [app]

    def model(messages):
        if "OK click" in words_of(messages):
            return act({"do": "done", "text": "ok"})
        return act({"do": "click", "id": number(messages, "Refresh")}, {"do": "click", "id": number(messages, "Anna")})
    start(pc, model).ask("refresh, then open Anna")
    assert pc.did("click") == (["Refresh"] if kind in ("button", "link") else ["Refresh", "Anna"])  # a “Delete” elsewhere may be for something else


@pytest.mark.parametrize("kind", ["button", "listitem"])
@pytest.mark.parametrize("times", [1, 9])
def test_a_control_that_moves_under_the_pointer(start, kind, times):
    """The pointer takes a moment to get there."""
    pc = Pc()
    anna, carl = Thing(kind, "Anna", (100, 200, 400, 230)), Thing(kind, "Carl", (100, 700, 400, 730))
    pc.windows = [App(1, "People", "app.exe", [anna, carl])]

    def model(messages):
        if re.search(r"^(OK|FAILED) click", words_of(messages), re.M):
            return act({"do": "done", "text": "ok"})
        return act({"do": "click", "id": number(messages, "Anna")})
    desk = start(pc, model)
    travel, trips = desk.agent.executor._travel, []

    def slowly(x, y):
        travel(x, y)
        trips.append(1)
        if len(trips) <= times:
            with pc.guard:
                carl.rect, anna.rect = anna.rect, tuple(v + 40 * (i % 2) for i, v in enumerate(anna.rect))
    desk.agent.executor._travel = slowly
    desk.ask("open Anna")
    assert "Carl" not in pc.did("click")
    if times == 1 and kind == "listitem":
        assert pc.did("click") == ["Anna"]
    else:
        assert not pc.did("click") and any(line.startswith("FAILED") for line in desk.agent.history)


@pytest.mark.parametrize("how", [{"do": "wait", "for": ROOM}, {"do": "click", "on": ROOM}], ids=lambda a: a["do"])
def test_waiting_for_a_slow_answer(start, how):
    pc = Pc()
    booking(pc, (2.0, room))
    desk = start(pc, says([how]))
    desk.ask("find rooms")
    assert not [line for line in desk.agent.history if line.startswith("FAILED")]
    assert how["do"] == "wait" or pc.did("click") == ["Find rooms", ROOM]


def test_a_wrong_guess_still_ends_quickly_once_something_else_has_come(start):
    pc = Pc()
    booking(pc, (0.1, lambda app: app.things.append(Thing("button", "No rooms left", (500, 300, 800, 400)))))
    desk = start(pc, says([{"do": "click", "on": ROOM}]))
    desk.ask("find rooms")
    assert any("did not appear" in line for line in desk.agent.history)


def test_it_is_not_told_to_stop_looking_too_early(start):
    pc = Pc()
    booking(pc, (2.6, room))
    model = says([], [LOOK], [LOOK], [LOOK], [LOOK])
    start(pc, model).ask("find rooms")
    assert not any("nothing changes any more" in a for a in model.asked)


def test_a_view_is_not_taken_in_the_middle_of_a_late_change():
    watcher = screen_module.ScreenWatcher()
    since = time.monotonic() - 2  # the step was two seconds ago, and the page is being built only now
    watcher.began = watcher.last_change = time.monotonic()
    begun = time.monotonic()

    def captures():
        while time.monotonic() < begun + 0.5:
            watcher.began = time.monotonic()
            time.sleep(0.01)
    threading.Thread(target=captures, daemon=True).start()
    watcher.first_look(since, 0.1)
    assert 0.09 <= time.monotonic() - begun < 0.3


def test_a_message_that_leaves_its_box_after_a_second(start):
    """Told “NOT SENT” too early, the model would press Send as well, and send it twice."""
    pc = Pc()
    box = Thing("edit", "Message", (100, 700, 700, 740))
    pc.windows = [App(1, "Chat | Leah | Microsoft Teams", "ms-teams.exe", [box, Thing("button", "Send", (720, 700, 800, 740))])]
    pc.focus, press = box, pc.press

    def slowly(combo):
        press(combo)
        if combo == "enter":
            later(pc, (1.2, lambda: setattr(box, "value", "")))
    pc.press = slowly

    def model(messages):
        if "OK key" in words_of(messages):
            return act({"do": "done", "text": "Sent."})
        return act({"do": "type", "id": number(messages, "Message"), "text": "Good morning"}, {"do": "key", "keys": "enter"})
    desk = start(pc, model)
    desk.ask("write good morning to Leah and send it")
    assert "enter" in pc.did("key") and not [line for line in desk.agent.history if line.startswith("NOT SENT")]
    assert any("has left its box" in line for line in desk.agent.history)


def test_a_quick_pointer_does_not_rush_what_is_there_to_be_watched():
    """Without its pace a slide would be there all at once, and a page would be gone through before it has loaded."""
    from flugs.executor import Executor
    x = Executor.__new__(Executor)
    for glide, shown in ((0.0, 0.15), (0.4, 0.4)):
        x.glide = glide
        assert x.watched == shown


def letter(pc, delay):
    """A letter with the cursor in it, and a button that brings up a window of its own a moment later."""
    page, box = Thing("document", "Page", (0, 200, 900, 700), "text"), App(2, "Save As", "app.exe", [Thing("edit", "File name", (300, 300, 600, 330))], rect=(250, 250, 700, 500))

    def comes():
        pc.windows.insert(0, box)
        pc.focus = box.things[0]
    pc.windows = [App(1, "Letter", "app.exe", [Thing("button", "Find rooms", (100, 100, 200, 140), does=lambda: later(pc, (delay, comes))), page])]
    pc.focus = page


@pytest.mark.parametrize("delay, keys", [(0.03, "enter"), (0.09, "enter"), (0.15, "enter"), (0.09, "down")])
def test_a_key_waits_for_the_window_that_the_click_before_it_opens(start, delay, keys):
    pc = Pc()
    letter(pc, delay)
    desk = start(pc, says([{"do": "key", "keys": keys}]), pointer_speed="fast")
    desk.ask("put the letter into the folder for Asha")
    assert keys not in pc.did("key") and any("the front window changed" in x for x in desk.agent.history)


def test_only_the_first_key_after_a_click_waits_when_cursor_keys_follow_each_other(start):
    pc = Pc()
    booking(pc)
    desk = start(pc, says([{"do": "key", "keys": k} for k in ("down", "down", "tab")]), pointer_speed="fast")
    waits = []
    desk.agent._let_it_come = waits.append
    desk.ask("go to the third room")
    assert pc.did("key") == ["down", "down", "tab"] and len(waits) == 1


@pytest.mark.parametrize("pointer, moved", [((1500, 300), True), ((500, 300), False)])
def test_the_wheel_turns_the_window_in_front_wherever_the_pointer_was_left(start, pointer, moved):
    pc = Pc(screens=((0, 0, 1000, 800), (1000, 0, 2000, 800)))
    booking(pc)
    pc.windows.append(App(5, "Mail", "mail.exe", rect=(1000, 0, 2000, 760)))
    asked = []

    def model(messages):
        asked.append(1)
        pc.at = pointer if len(asked) == 1 else pc.at
        return act({"do": "scroll", "amount": 4}, LOOK) if len(asked) == 1 else act({"do": "done", "text": "ok"})
    desk = start(pc, model)
    desk.ask("show me the rooms further down")
    assert pc.did("scroll") == ["4"] and bool(pc.did("move")) == moved and pc.under(*pc.at).title == "Booking"
