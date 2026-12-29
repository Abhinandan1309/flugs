"""Two ways to the same thing have to come out the same: a closed file and the open PowerPoint, typed and spoken, a control's
number, its name and its place, thousandths and pixels, one screen and several, JSON and short actions."""
from types import SimpleNamespace as N

import pytest

from flugs import models
from flugs.agent import Agent
from flugs.brain import read_short
from flugs.config import Settings
from flugs.everyday import spoken
from flugs.voice import Names, Transcriber
from tests.whole_app import App, Pc, Thing, act, running

LOOK = {"do": "look"}


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


# ------------------------------------------------------------ typed and spoken

PLAIN = ["Click send.", "Click save.", "Click the search box.", "Click close.", "Scroll down.", "Press enter.", "Press tab.", "Open settings.", "Switch to the browser.",
         "Close the window.", "Type hello there.", "Turn the volume up.", "Go back.", "Next slide.", "Stop.", "Read me the last email.", "Send it to the team.", "Delete that file.",
         "Copy the first line.", "Paste it here.", "Make the text bigger.", "Undo that.", "Open the calculator.", "Take a screenshot.", "Move this window to the left."]
PROGRAMS = ["Clock", "Click to Do", "Microsoft Edge", "Slack", "Sway", "Snipping Tool", "Skype", "Notepad", "Notepad++", "Paint", "Phone Link", "Tips", "Sticky Notes", "Outlook", "OneDrive",
            "Windows Security", "Steps Recorder", "Copilot", "Clip Studio", "Taipei", "Prezi", "Kopy", "Klick", "Skrol", "Opan", "Pres", "Senda", "Clozed", "Tex", "Nekst"]


@pytest.mark.parametrize("sure", [False, True])
def test_names_never_change_a_plain_command(sure):
    """“Click send” once came out as “Clock send”, because the help with names had only been measured on names."""
    names = Names([*PROGRAMS, *(n for p in PROGRAMS for n in spoken(p))])
    for said in PLAIN:
        words = []
        for i, w in enumerate(said.split()):
            word = type("W", (tuple,), {"sure": sure})((w, i * 0.3))
            words.append(word)
        assert names.mend(words) == said


def test_no_program_with_an_everyday_name_is_leaned_towards(monkeypatch):
    """The other half of the help, while the words are being picked: with Clock installed, “click” has to stay “click”."""
    monkeypatch.setattr("flugs.agent.win32.list_windows", lambda *a, **k: [])  # not what happens to be open on this PC
    agent, ear = Agent(Settings(), lambda *e: None), Transcriber.__new__(Transcriber)
    agent.index._apps = {p: p for p in PROGRAMS}
    ear.expect(agent.names())
    assert not {h.strip() for h in ear.hints} & {"clock", "click", "click to", "click to do", "phone", "phone link", "paint"}
    assert {"edge", "outlook"} <= {h.strip() for h in ear.hints}


def desk_with(start, said_aloud: bool, asks: str, *replies, **settings):
    page = App(0x7F000001, "Orders", "orders.exe", [Thing("edit", "Search", (100, 60, 500, 100)), Thing("button", "Save", (100, 200, 200, 240)), Thing("link", "Help", (300, 200, 400, 230))])
    desk = start(Pc(page), [act(*r) for r in replies], **settings)
    desk.ask(asks, said_aloud)
    done = [x[:2] for x in desk.pc.log if x[0] != "move"], len(desk.server.asked)
    desk.close()
    return done


@pytest.mark.parametrize("words, replies", [
    ("click save", []), ("scroll down", []), ("press enter", []),
    ("look up the 4th order", [[{"do": "click", "id": 1}, {"do": "type", "text": "4"}, {"do": "key", "keys": "enter"}, LOOK], [{"do": "done", "text": "There."}]])])
def test_typed_and_spoken_requests_do_the_same(start, words, replies):
    typed, aloud = desk_with(start, False, words, *replies), desk_with(start, True, words, *replies)
    assert typed == aloud and typed[0]


# ------------------------------------------------------------ number, name and place

SCREENS = {"one": ((0, 0, 1000, 800),), "two": ((0, 0, 1000, 800), (1000, 0, 2280, 1024)), "one to the left and higher": ((0, 0, 1000, 800), (-1920, -300, 0, 780)),
           "a large one": ((0, 0, 3840, 2160),)}


@pytest.mark.parametrize("screens", SCREENS.values(), ids=SCREENS)
@pytest.mark.parametrize("button, held", [("Refresh", False), ("Send", True)])
def test_a_button_is_the_same_by_number_name_and_place(start, screens, button, held):
    """Pressed at the same spot, and held for the pause just the same however the model says which one it means."""
    box = screens[-1]
    left, top, (width, height) = box[0], box[1], (box[2] - box[0], box[3] - box[1])
    rect = (left + 300, top + 400, left + 420, top + 440)
    x, y = left + 360, top + 420
    size = models.picture_size(width, height, 1680)
    ways = {"number": ({"id": 2}, {}), "name": ({"on": button}, {}), "thousandths": ({"x": 360 * 1000 / width, "y": 420 * 1000 / height}, {}),
            "pixels": ({"x": 360 * size[0] / width, "y": 420 * size[1] / height}, {"pixel_points": True})}
    for way, (which, settings) in ways.items():
        program = App(0x7F000001, "Mail", "mail.exe", [Thing("button", "Open", (left + 100, top + 100, left + 200, top + 140))], tuple(box))
        program["Open"].does = lambda: program.things.append(Thing("button", button, rect))
        steps = [{"do": "click", "id": 1}, LOOK, {"do": "click", **which}, LOOK]
        desk = start(Pc(program, screens=screens), [act(steps[0], *steps[2:])] if way == "name" else [act(*steps[:2]), act(*steps[2:])], send_images=True, second_look=False, **settings)
        desk.ask("send the answer, then refresh")
        clicks = [spot for kind, spot, _ in desk.pc.log if kind == "move"]
        assert desk.pc.did("click") == ["Open", button], way
        assert all(abs(a - b) <= 2 for a, b in zip(map(int, clicks[-1].split(",")), (x, y))), way
        assert bool(desk.reviews()) is held, way
        desk.close()


@pytest.mark.parametrize("line, action", [
    ('click 12', {"do": "click", "id": 12}), ('click "Save as"', {"do": "click", "on": "Save as"}), ('type "It\'s \\"fine\\""', {"do": "type", "text": 'It\'s "fine"'}),
    ('key ctrl+s', {"do": "key", "keys": "ctrl+s"}), ('done "All set."', {"do": "done", "text": "All set."}), ('look', {"do": "look"})])
def test_short_actions_mean_the_same_as_json(line, action):
    got = read_short(line)
    assert got and {k: got[k] for k in action} == action and set(got) == set(action)
