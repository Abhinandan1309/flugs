"""What each step did is told to the model, nothing goes on for ever, nothing is sent or paid twice, and places in the
picture are put right for the screen in use. The replies are of the kinds that a real model gave."""
import base64
import io
import json
import random
import re
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from flugs import aim, models, outcome, win32
from flugs.agent import REPEATS, Agent, _short
from flugs.brain import ActionParser
from flugs.config import Settings
from flugs.uia import Element
from tests.whole_app import App, Pc, Thing, act, running, words_of


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def read(text):
    parser = ActionParser(early=True)
    return [a for a in parser.feed(text) if not a.get("more")], parser


# ------------------------------------------------------------ replies that mix the two forms

@pytest.mark.parametrize("line, meant", [
    ('drag {"x":476,"y":470,"to_x":712,"to_y":625}', {"do": "drag", "x": 476, "y": 470, "to_x": 712, "to_y": 625}),
    ('drag {"points":[[420,600],[420,400],[650,400]]}', {"do": "drag", "points": [[420, 600], [420, 400], [650, 400]]}),
    ("click id='6'", {"do": "click", "id": 6}), ("type text='hello there'", {"do": "type", "text": "hello there"}),
    ('done "for":2,"text":"Put the order number in."', {"do": "done", "for": 2, "text": "Put the order number in."}),
    ("OK click id='6'", {"do": "click", "id": 6})])
def test_the_word_of_one_form_with_the_values_of_the_other(line, meant):
    got, parser = read(line + "\n")
    assert got == [meant] and not parser.broken


@pytest.mark.parametrize("line", ["read the page: it says nothing", "open question = none", "Click the button to go on", "done: the file is saved"])
def test_sentences_are_not_taken_for_steps(line):
    assert not [a for a in read(line + "\n")[0] if a["do"] in ("read", "open", "click")]


def test_steps_after_a_mixed_one_are_not_swallowed():
    got, parser = read('done "for":1,"text":"The first is sent."\nclick 12\nclick "Save"\ntype "Note: hello\nworld"\nkey enter\n')
    assert [a["do"] for a in got] == ["done", "click", "click", "type", "key"] and got[3]["text"] == "Note: hello\nworld" and not parser.broken


# ------------------------------------------------------------ what a step changed

def view(*things, title="Shop", hwnd=1, grey=None):
    elements = [Element(i, k, n, (0, 0, 9, 9), value=v) for i, (k, n, v) in enumerate(things, 1)]
    return SimpleNamespace(window=win32.Window(hwnd, title, "Plain", hwnd, "shop.exe"), elements=elements, grey=grey)


def test_the_change_is_told_in_a_line():
    grey = np.zeros((384, 683), np.uint8)
    before = view(("button", "Pay", ""), ("edit", "Name", ""), grey=grey)
    assert outcome.changes(before, view(("button", "Pay", ""), ("edit", "Name", ""), grey=grey.copy())) == outcome.NOTHING
    told = outcome.changes(before, view(("text", "Thank you", ""), ("edit", "Name", "Asha"), grey=grey, title="Paid"))
    assert "called “Paid”" in told and "new: “Thank you”" in told and "gone: “Pay”" in told and "different now: “Name” holds “Asha”" in told
    assert "“Mail” is in front now" in outcome.changes(before, view(title="Mail", hwnd=2, grey=grey))
    drawn = grey.copy()
    drawn[96:115, 341:410] = 200
    line = outcome.changes(before, view(("button", "Pay", ""), ("edit", "Name", ""), grey=drawn))
    x, y = map(int, re.search(r"around (\d+),(\d+)", line).groups())
    assert abs(x - 550) < 15 and abs(y - 275) < 15


def shop(answers: bool, does=None):
    app = App(1, "Shop", "shop.exe", [Thing("button", "Pay now", (400, 300, 600, 360)), Thing("button", "Next", (100, 300, 200, 360))])

    def pressed():
        does and does()
        if answers:
            app.things.append(Thing("text", "Thank you, it is paid", (400, 100, 700, 140)))
    app["Pay now"].does = app["Next"].does = pressed
    return app


def number(messages, name):
    return int(re.findall(rf"^(\d+) \w+ '{name}'", words_of(messages), re.M)[-1])


@pytest.mark.parametrize("answers", [True, False])
def test_the_model_hears_what_came_of_its_step(start, answers):
    heard = []

    def model(messages):
        heard.append(words_of(messages))
        return act({"do": "click", "id": number(messages, "Next")}, {"do": "look"}) if len(heard) == 1 else act({"do": "done", "text": "Done."})

    desk = start(Pc(shop(answers)), model)
    desk.type("press next in the shop")
    desk.finish()
    after = [x for x in desk.agent.history if x.startswith("AFTER THAT")]
    assert len(after) == 1 and ("Thank you" in after[0]) == answers and (outcome.NOTHING in after[0]) != answers
    assert after[0] in heard[1]


def test_nameless_icons_and_the_change_do_not_get_in_each_others_way(start):
    """Both kept their notes under one name for an hour, and every screen with such an icon would have failed."""
    app = App(1, "Tool", "tool.exe", [Thing("button", "", (40 * i, 60, 40 * i + 30, 90)) for i in range(1, 6)] + [Thing("button", "Next", (100, 300, 200, 360))])
    turns = []

    def model(messages):
        turns.append(1)
        return act({"do": "click", "id": number(messages, "Next")}, {"do": "look"}) if len(turns) < 3 else act({"do": "done", "text": "Done."})

    desk = start(Pc(app), model)
    desk.type("press next twice")
    desk.finish()
    assert desk.pc.did("click") == ["Next", "Next"] and not desk.told("error") and not any("Something went wrong" in x for x in desk.agent.history)


# ------------------------------------------------------------ nothing goes on for ever

def test_looking_for_ever_ends_with_an_honest_word(start, monkeypatch):
    turns = []

    def model(messages):
        turns.append(words_of(messages))
        return act({"do": "click", "id": number(messages, "Next")}, {"do": "look"}) if len(turns) == 1 else act({"do": "look"})

    desk = start(Pc(shop(False)), model)
    desk.type("press next in the shop")
    desk.finish(60)
    assert len(turns) <= 60 and "you looked again, and nothing changes" in turns[-1]
    assert "Please check" in str(desk.told("done")[-1]) and desk.pc.did("click") == ["Next"]


def test_one_line_written_hundreds_of_times(start):
    turns = []

    def model(messages):
        turns.append(1)
        n = number(messages, "Next")
        return act(*[{"do": "click", "id": n}] * 300) if len(turns) == 1 else act({"do": "done", "text": "Done."})

    desk = start(Pc(shop(False)), model)
    desk.type("press next until it is right")
    desk.finish()
    assert len(desk.pc.did("click")) <= REPEATS and any("same step" in x for x in desk.agent.history)


def test_a_page_that_does_not_answer_is_paid_once(start):
    turns = []

    def model(messages):
        turns.append(1)
        return act({"do": "click", "id": number(messages, "Pay now")}, {"do": "look"}) if len(turns) < 5 else act({"do": "done", "text": "Paid once; the page doesn't confirm it."})

    desk = start(Pc(shop(False)), model)
    desk.type("pay now in the shop")
    desk.finish(40)
    assert desk.pc.did("click") == ["Pay now"], desk.agent.history
    assert any("already paid" in x for x in desk.agent.history)


# ------------------------------------------------------------ aim

def pretend(across, down, wild=0.0):
    """A model that finds the button, and gives its place in its own way."""
    dice = random.Random(3)

    def click_at(url, sent):
        image = np.asarray(Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).convert("RGB")).astype(int)
        assert image.shape[1::-1] == tuple(sent)
        ys, xs = np.nonzero((image[..., 0] > 170) & (image[..., 1] < 90))
        if dice.random() < wild:
            return dice.random() * 1000, dice.random() * 1000
        return across(xs.mean() * 1000 / sent[0], sent) + dice.gauss(0, 3), down(ys.mean() * 1000 / sent[1], sent) + dice.gauss(0, 3)
    return click_at


SMALL, LARGE = (1366, 768), (1920, 1080)


@pytest.mark.parametrize("size", [SMALL, LARGE, (1080, 1920), (2560, 1440), (1280, 1024)])
@pytest.mark.parametrize("across, down", [(lambda v, s: v, lambda v, s: v), (lambda v, s: v * 4 / 3, lambda v, s: v - 12), (lambda v, s: v * s[0] / 1000, lambda v, s: v * s[1] / 1000)])
def test_a_place_ends_up_where_it_is(size, across, down):
    found = json.loads(json.dumps(aim.measure(pretend(across, down), size)))
    assert aim.usable(found)
    for x, y in ((120, 200), (500, 500), (870, 910)):
        said = {"do": "drag", "x": across(x, found["sent"]), "y": down(y, found["sent"]), "points": [[across(x, found["sent"]), down(y, found["sent"])]]}
        got = aim.right(said, found)
        assert abs(got["x"] - x) < 9 and abs(got["y"] - y) < 9 and abs(got["points"][0][0] - x) < 9
        assert max(abs(a - b) for a, b in zip(aim.as_seen(got["x"], got["y"], found), (said["x"], said["y"]))) < 0.1


def test_a_small_screen_that_is_misread_is_sent_larger():
    """Once a picture 1344 wide was read a third too wide, and one 1680 wide was read well."""
    found = aim.measure(pretend(lambda v, s: v * 4 / 3 if s[0] < 1500 else v, lambda v, s: v), SMALL)
    assert found["sent"][0] == 1680 and abs(found["x"][0] - 1) < 0.02


def test_a_few_wild_misses_change_nothing_and_blind_guesses_are_not_used():
    same = lambda v, s: v  # noqa: E731
    found = aim.measure(pretend(same, same, wild=0.2), LARGE)
    assert aim.usable(found) and abs(found["x"][0] - 1) < 0.03
    assert not aim.usable(aim.measure(pretend(same, same, wild=1.0), LARGE)) and aim.measure(lambda *_: None, LARGE) is None
    assert not aim.usable({"x": [1, 0]}) and not aim.usable(None) and not aim.usable({"x": "a", "y": [1, 0], "sent": [1, 1], "off": 1})


def test_a_line_that_fits_by_chance_is_not_used():
    """The first nine answers lie on a line, as when a server has a bad moment. The places that weren't used for it don't."""
    turn = []

    def click_at(url, sent):
        turn.append(1)
        bad = (len(turn) - 1) % 14 < len(aim.SPOTS)
        return pretend(lambda v, s: v * 1.2 + 40 if bad else v, lambda v, s: v)(url, sent)
    found = aim.measure(click_at, LARGE)
    assert aim.usable(found) and not aim.turns(found) and found["off"] < 9 < found["proof"][1]


def test_good_aim_is_left_exactly_as_it_is():
    found = aim.measure(pretend(lambda v, s: v + 4, lambda v, s: v - 3), LARGE)
    assert not aim.turns(found) and aim.right({"do": "click", "x": 333, "y": 444}, found) == {"do": "click", "x": 333, "y": 444} and "aims well" in aim.told(found)


def test_no_measurement_is_kept_for_good():
    good = aim.measure(pretend(lambda v, s: v * 4 / 3, lambda v, s: v), LARGE)
    now = good["on"]
    assert not aim.due(good, now + 86400) and aim.due(good, now + 8 * 86400)
    old = {k: v for k, v in good.items() if k not in ("proof", "on")}  # as an earlier version saved it
    assert aim.due(old) and not aim.usable(old) and aim.due(None)
    uneven = {**aim.without(good), "tries": 1}
    assert not aim.due(uneven, now + 60) and aim.due(uneven, now + 7200) and not aim.due({**uneven, "tries": 3}, now + 7200)


def test_a_correction_that_makes_real_clicks_miss_is_dropped(monkeypatch):
    from flugs.executor import Observation
    monkeypatch.setattr(Settings, "save", lambda self, path=None: None)
    wrong = {"sent": [1344, 756], "x": [1.0, 60.0], "y": [1.0, 0.0], "off": 2.0, "proof": [60.0, 2.0], "on": 9e9, "tries": 1}
    window = win32.Window(1, "Tool", "Plain", 1, "tool.exe")
    buttons = [Element(i, "button", f"Tool {i}", (100 * i, 50, 100 * i + 40, 90)) for i in range(1, 7)]
    obs = Observation(window, [window], buttons, (0, 0), (1000, 1000), image="data:,")
    agent = Agent(Settings(aims={"1000x1000": wrong}), lambda *_: None)
    copied = [agent._placed({"do": "click", "x": 100 * i + 20 - 60, "y": 70}, obs)["x"] for i in range(1, 7)]  # the numbers of the list
    assert copied == [100 * i + 20 for i in range(1, 7)] and agent.settings.aims
    went = [agent._placed({"do": "click", "x": 100 * i + 14, "y": 66}, obs)["x"] for i in range(1, 6)]  # by the picture
    assert went == [174, 274, 374, 414, 514] and not agent.settings.aims  # after a few it is dropped, and measured again
    agent.settings.aims = {"1000x1000": wrong}
    for i in range(1, 6):
        agent._placed({"do": "click", "x": 100 * i + 14, "y": 66}, obs)
    kept = agent.settings.aims["1000x1000"]
    assert not aim.turns(kept) and aim.usable({**kept, "off": 9}) and not aim.due(kept)  # wrong twice: done without


def test_a_correction_that_helps_stays(monkeypatch):
    from flugs.executor import Observation
    good = {"sent": [1344, 756], "x": [0.75, 0.0], "y": [1.0, 0.0], "off": 2.0, "proof": [90.0, 2.0], "on": 9e9, "tries": 1}
    window = win32.Window(1, "Tool", "Plain", 1, "tool.exe")
    buttons = [Element(i, "button", f"Tool {i}", (60 * i, 50, 60 * i + 40, 90)) for i in range(1, 12)]
    obs = Observation(window, [window], buttons, (0, 0), (1000, 1000), image="data:,")
    agent = Agent(Settings(aims={"1000x1000": good}), lambda *_: None)
    for _ in range(4):
        for i in range(1, 12):
            assert 60 * i <= agent._placed({"do": "click", "x": (60 * i + 14) / 0.75, "y": 66}, obs)["x"] < 60 * i + 40
    assert agent.settings.aims == {"1000x1000": good}


def test_the_app_puts_places_right_and_shows_them_the_way_the_model_sees_them(monkeypatch):
    found = {"sent": [1344, 756], "x": [0.75, 0.0], "y": [1.0, 0.0], "off": 2.0, "proof": [110.0, 2.0], "on": 0}
    agent = Agent(Settings(aims={"1366x768": found}), lambda *_: None)
    window = win32.Window(1, "Tool", "Plain", 1, "tool.exe")
    monkeypatch.setattr(win32, "monitor_of", lambda hwnd: win32.Monitor((0, 0, 1366, 768), (0, 0, 1366, 768), True))
    from flugs.executor import Observation
    obs = Observation(window, [window], [Element(1, "button", "Save", (673, 374, 693, 394))], (0, 0), SMALL, image="data:,")
    action = agent._placed({"do": "drag", "x": 467, "y": 507, "to_x": 704, "to_y": 654}, obs)
    assert (action["x"], action["y"], action["to_x"]) == (350.25, 507, 528) and "x=467" in _short(action) and "to_x=704" in _short(action)
    assert agent._sent_size(SMALL) == (1344, 756) and agent._sent_size(LARGE) == models.picture_size(*LARGE, 1680)
    listed = re.search(r"1 button 'Save' @(\d+),(\d+)", words_of(agent.messages(obs)))
    assert abs(int(listed[1]) - 667) <= 1 and abs(int(listed[2]) - 500) <= 1  # the middle of the screen, as this model says it
    plain = {"do": "click", "id": 1}
    assert agent._placed(plain, obs) == plain


def test_the_app_measures_each_screen_once(monkeypatch, tmp_path):
    from flugs import agent as module, check
    agent = Agent(Settings(server_url="http://127.0.0.1:9/v1", model="m"), lambda *_: None)
    agent.auto_aim, asked, saved = True, [], []
    screens = [SMALL]
    monkeypatch.setattr(win32, "locked", lambda: False)
    monkeypatch.setattr(win32, "monitors", lambda: [win32.Monitor((0, 0, *s), (0, 0, *s), True) for s in screens])
    monkeypatch.setattr(Settings, "save", lambda self, path=None: saved.append(dict(self.aims)))
    monkeypatch.setattr(module, "get_key", lambda url="": "")
    monkeypatch.setattr(check, "question", lambda s, screen, image=None, task="": image)

    def ask(brain, url):
        asked.append(1)
        size = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).size
        x, y = pretend(lambda v, s: v * 4 / 3, lambda v, s: v)(url, size)
        return {"did": {"do": "click", "x": x, "y": y}}
    monkeypatch.setattr(check, "ask", ask)
    agent._measure_aim()
    assert not asked  # the first tuning does it
    agent.settings.note_server(tuned=True)
    agent._measure_aim()
    first = len(asked)
    agent._measure_aim()
    assert first and len(asked) == first and set(agent.settings.aims) == {"1366x768"} and len(saved) == 1
    screens.append(LARGE)
    agent._inbox, told = ["open my mail"], []
    agent.emit = lambda kind, value=None: told.append((kind, value))
    agent._measure_aim()
    assert [k for k, _ in told] == ["info"] and "only once" in told[0][1]  # someone who is waiting hears why
    assert len(asked) > first and set(agent.settings.aims) == {"1366x768", "1920x1080"}
    assert agent.settings.profile()["aims"] == agent.settings.aims  # it goes with the server and the model


def test_the_old_correction_for_every_screen_is_dropped(tmp_path):
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"server_url": "http://10.0.0.1/v1", "model": "m", "made_for": 2, "click_shift": [0.0, 15.0], "pointer_speed": "fast", "servers": [
        {"server_url": "http://10.0.0.1/v1", "model": "m", "click_shift": [0.0, 15.0]}]}), "utf-8")
    s = Settings.load(file)
    assert s.click_shift == [0.0, 0.0] == s.servers[0]["click_shift"] and s.aims == {} and s.pointer_speed == "fast"


# ------------------------------------------------------------ a question that nobody answered

@pytest.mark.parametrize("then, resumes", [("open the shop and press next for me please", False), ("the one from March", True)])
def test_a_job_whose_question_was_ignored_does_not_come_back(start, then, resumes):
    seen = []

    def model(messages):
        seen.append(words_of(messages))
        if len(seen) == 1:
            return act({"do": "ask", "text": "Which receipt do you mean?"})
        return act({"do": "click", "id": number(messages, "Next")}, {"do": "look"}) if len(seen) == 2 else act({"do": "done", "text": "Done."})

    desk = start(Pc(shop(True)), model)
    desk.type("find receipt 90 in the archive")
    desk.finish()
    desk.type(then)
    desk.finish()
    assert ("is set aside" in seen[1]) != resumes and not any("Go on with request" in x for x in desk.agent.history)
    assert len(desk.agent.plan.requests) == 1 and bool(desk.agent._left.requests.items) != resumes


# ------------------------------------------------------------ hints, and the tools that Windows brings along

def test_a_hint_that_is_only_the_title_of_the_window_is_read_from_the_picture(monkeypatch):
    """Once every icon of a tool was called “Picture marker” that way."""
    from PIL import ImageDraw

    from flugs.executor import Executor
    from flugs.takeover import Takeover
    rest = Image.new("RGB", (800, 600), "white")
    shown = rest.copy()
    ImageDraw.Draw(shown).rectangle((60, 100, 200, 126), fill="black")
    over = []
    inspector = SimpleNamespace(hints=lambda x, y: {"Picture marker"} if over else set(), words_at=lambda box: "Picture marker")
    ex = Executor(inspector, Takeover(*[lambda *_: None] * 3), None, lambda ask: True, lambda: None)
    ex.picture = lambda: (shown if over else rest, (0, 0))
    monkeypatch.setattr(ex, "_travel", lambda x, y: over.append(1))
    monkeypatch.setattr(win32, "foreground", lambda: 1)
    monkeypatch.setattr(win32, "describe", lambda hwnd: win32.Window(1, "Picture marker", "Plain", 1, "tool.exe"))
    words, cut = ex._hint(Element(1, "button", "", (10, 100, 40, 130)), 1.5)
    assert words == "" and cut is not None and cut.width > 100


@pytest.mark.parametrize("name", ["mstsc", "MSTSC", "calc"])
def test_windows_own_tools_open_by_their_short_names(name):
    from flugs.apps import AppIndex
    index = AppIndex()
    index._apps = {}
    index._ready.set()
    assert index.find(name) and index.find(name)[1].lower().endswith(".exe") and index.find("no such tool") is None


def test_the_same_message_for_someone_else_still_goes(start):
    """Only a page that did not react is pressed no second time. Another chat is another matter."""
    app = App(1, "Chats", "chat.exe", [Thing("button", "Send", (400, 600, 500, 640)), Thing("button", "Omar", (20, 200, 200, 240)), Thing("text", "Chat with Leah", (400, 20, 700, 50))])
    app["Send"].does = lambda: app.things.append(Thing("text", f"Sent {len(app.things)}", (400, 100, 700, 140)))
    app["Omar"].does = lambda: app.things.append(Thing("text", "Chat with Omar", (400, 60, 700, 90)))
    turns = []

    def model(messages):
        turns.append(1)
        n = lambda name: number(messages, name)  # noqa: E731
        return [act({"do": "click", "id": n("Send")}, {"do": "look"}), act({"do": "click", "id": n("Omar")}, {"do": "look"}), act({"do": "click", "id": n("Send")}, {"do": "look"}),
                act({"do": "click", "id": n("Send")}, {"do": "look"}), act({"do": "done", "text": "Sent."})][min(len(turns) - 1, 4)]

    desk = start(Pc(app), model)
    desk.type("send good morning to Leah and to Omar")
    desk.finish(40)
    assert desk.pc.did("click").count("Send") >= 2, desk.agent.history


def test_a_drawing_without_a_line_is_not_believed(start):
    """It chose the line tool and a colour, saved, and said that the line was there."""
    app = App(1, "house.png - Paint", "mspaint.exe", [Thing("button", n, (100 * i, 40, 100 * i + 80, 70)) for i, n in enumerate(("Line", "Black", "Save"), 1)])
    asked = []

    def model(messages):
        asked.append(words_of(messages))
        if len(asked) == 1:
            return act(*({"do": "click", "id": number(messages, n)} for n in ("Line", "Black", "Save")), {"do": "look"})
        return act({"do": "done", "text": "The line is there."})

    desk = start(Pc(app), model)
    desk.type("add a line under the house and save it")
    desk.finish()
    assert "nothing was drawn" in asked[2] and len(asked) == 3
