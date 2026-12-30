"""What it should be able to do, one test for each ability."""
import re

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication

from flugs import capture, instant, win32
from flugs.brain import system_prompt
from flugs.config import Settings
from flugs.executor import ActionFailed, Executor, Observation, validate
from flugs.marks import Marks, is_emoji, leader
from flugs.ui import FROM_NOW_ON, MOVE_SELF, Overlay, title
from flugs.uia import Element, choose
from flugs.voice import BLOCK, RATE, ClapDetector
from tests.clock import own_clock

WEB = win32.Window(7, "A page - Edge", "x", 1, "msedge.exe")
NOTES = win32.Window(7, "a.txt - Notepad", "x", 1, "notepad.exe")
SHELL = win32.Window(7, "Windows PowerShell", "ConsoleWindowClass", 1, "powershell.exe")


@pytest.mark.parametrize("said, action", [
    ("Go to top.", {"do": "scroll", "to": 0}),
    ("go to the bottom of the page", {"do": "scroll", "to": 100}),
    ("scroll 50%", {"do": "scroll", "to": 50}),
    ("scroll to 25 percent", {"do": "scroll", "to": 25}),
    ("scroll half way down", {"do": "scroll", "to": 50}),
    ("keep scrolling", {"do": "scroll", "amount": 1, "keep": True}),
    ("scroll up slowly", {"do": "scroll", "amount": -1, "keep": True}),
    ("up", {"do": "scroll", "amount": -3}),
    ("Up. Up. Up. Up.", {"do": "scroll", "amount": -12}),
    ("put this in the top right corner", {"do": "place", "where": "top-right"}),
    ("move it to the bottom left", {"do": "place", "where": "bottom-left"}),
    ("make this full screen", {"do": "place", "where": "maximize"}),
    ("make this right half", {"do": "place", "where": "right"}),
    ("take a screenshot", {"do": "capture"}),
    ("take a screenshot of this window", {"do": "capture", "of": "window"}),
])
def test_said_in_the_videos_and_done_at_once(said, action):
    assert instant.read(said, WEB) == action


@pytest.mark.parametrize("said", [
    "take a screenshot of the chart", "take a screenshot and email it to Leah", "scroll to the end of the second table",
    "keep scrolling until you see the total", "top", "bottom", "end", "go to the top story", "stop scrolling",
    "make this chart full width and blue"])
def test_anything_more_goes_to_the_model(said):
    assert instant.read(said, WEB) is None


def test_the_ends_of_a_document_are_left_to_the_model_outside_browsers():
    assert instant.read("go to the top", NOTES) is None


def executor(**more):
    ex = Executor(None, None, None, None, None)
    ex.check = lambda: None
    return ex


OBS = Observation(WEB, [], [Element(1, "image", "Chart", (100, 100, 300, 220))], (0, 0), (1000, 800))


@pytest.fixture
def saves(monkeypatch):
    got = []
    monkeypatch.setattr(capture, "picture", lambda box, name="": got.append(("picture", box, name)) or "x.png")
    monkeypatch.setattr(capture, "recording", lambda box, seconds, check, name="": got.append(("recording", box, seconds)) or "x.gif")
    monkeypatch.setattr(win32, "window_rect", lambda h: (-8, -8, 1008, 700))
    monkeypatch.setattr(win32, "list_windows", lambda titled_only=True: [])
    monkeypatch.setattr(win32, "notifications", lambda: [])
    return got


def test_capturing_a_control_an_area_a_window_and_everything(saves):
    ex = executor()
    assert "ctrl+v" in ex._do_capture({"id": 1, "name": "chart"}, OBS)
    ex._do_capture({"area": [500, 500, 100, 250]}, OBS)
    ex._do_capture({"of": "window"}, OBS)
    ex._do_capture({}, OBS)
    ex._do_capture({"id": 1, "seconds": 3}, OBS)
    assert saves == [("picture", (100, 100, 300, 220), "chart"), ("picture", (100, 200, 500, 400), ""),
                     ("picture", (0, 0, 1000, 700), ""), ("picture", (0, 0, 1000, 800), ""), ("recording", (100, 100, 300, 220), 3.0)]
    for bad in ({"area": [1, 2, 3]}, {"area": [10, 10, 11, 11]}, {"id": 9}):
        with pytest.raises(ActionFailed):
            ex._do_capture(bad, OBS)


def test_a_picture_of_a_window_shows_nothing_else(saves, monkeypatch):
    ex, lies = executor(), win32.Window(5, "Pay slip - Viewer", "x", 77, "viewer.exe")
    monkeypatch.setattr(win32, "frame", lambda h: (0, 0, 1000, 693) if h == WEB.hwnd else (600, 400, 900, 600))
    monkeypatch.setattr(win32, "notifications", lambda: [])
    monkeypatch.setattr(win32, "list_windows", lambda titled_only=True: [lies, WEB])
    monkeypatch.setattr(win32, "window_at", lambda x, y: WEB.hwnd)  # only a see-through layer
    ex._do_capture({"of": "window"}, OBS)
    assert saves == [("picture", (0, 0, 1000, 693), "")]  # without the strip beside it
    monkeypatch.setattr(win32, "window_at", lambda x, y: 5)
    with pytest.raises(ActionFailed, match="Pay slip"):
        ex._do_capture({"of": "window"}, OBS)
    monkeypatch.setattr(win32, "list_windows", lambda titled_only=True: [WEB, lies])  # behind it
    ex._do_capture({"of": "window"}, OBS)
    aside = []
    monkeypatch.setattr(win32, "notifications", lambda: [8])
    monkeypatch.setattr(win32, "window_rect", lambda h: (700, 500, 1000, 640))
    ex._make_way = lambda spots, obs, drawn=False: aside.append((spots, drawn))
    ex._do_capture({"of": "window"}, OBS)
    assert aside == [([(850, 570)], True)] and len(saves) == 3


def test_charts_are_listed_and_icons_are_not():
    found = [Element(0, "image", "Sales chart", (0, 0, 400, 200)), Element(0, "image", "Logo", (0, 0, 24, 24)),
             Element(0, "image", "", (0, 0, 500, 500)), Element(0, "button", "Save", (0, 300, 60, 330))]
    assert [(e.id, e.name) for e in choose(found, (0, 0, 1000, 800), False)] == [(1, "Save"), (2, "Sales chart")]


def test_captures_never_replace_a_file(tmp_path):
    first = capture.new_file("Sales: Q3/Q4", "png", tmp_path)
    first.write_text("x")
    second = capture.new_file("Sales: Q3/Q4", "png", tmp_path)
    assert first.name == "Sales Q3 Q4.png" and second.name == "Sales Q3 Q4 (2).png"
    assert capture.new_file("..\\..\\evil", "png", tmp_path).parent == tmp_path


def test_a_recording_moves_and_can_be_stopped(tmp_path, monkeypatch):
    shades = iter(range(0, 250, 25))
    monkeypatch.setattr(capture, "_grab", lambda screen, box: Image.new("RGB", (1200, 600), (next(shades), 0, 0)))
    monkeypatch.setattr(win32, "to_clipboard", lambda path, image=None: True)
    path = capture.recording((0, 0, 1200, 600), 0.6, lambda: None, "clip", tmp_path)
    with Image.open(path) as film:
        assert film.n_frames >= 4 and film.width == 960

    def stop():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        capture.recording((0, 0, 100, 100), 5, stop, "clip2", tmp_path)
    assert not (tmp_path / "clip2.gif").exists()


def test_scrolling_needs_somewhere_to_go():
    validate({"do": "scroll", "to": 50})
    validate({"do": "scroll", "amount": 5})
    with pytest.raises(ActionFailed):
        validate({"do": "scroll"})


# ---------------------------------------------------------------- on the screen

@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_a_short_note_is_a_label_joined_to_its_control(app):
    m = Marks(lambda t: None)
    m.note("4. Type (T): click and type", (100, 100, 140, 130))
    card, line = m.notes[0]
    assert card.look == "label" and line in m.canvas.shapes and line[-1] == "thin"
    card.x.click()
    assert not m.notes and not m.canvas.shapes


def test_an_answer_stays_a_card(app):
    m = Marks(lambda t: None)
    m.note("Leah suggests a five-day hike along the coast in June, and asks which weekend would suit you.", (100, 100, 140, 130))
    m.note("Total: 42")
    assert [c.look for c, _ in m.notes] == ["", ""] and not m.canvas
    m.clear()


def test_big_words_take_turns_in_the_middle(app):
    m = Marks(lambda t: None)
    m.note("READY!", size="huge")
    m.note("✋", size="huge")
    assert len(m.notes) == 1 and m.notes[0][0].look == "plain"
    m.note("Tie!", (100, 100, 140, 130), size="large")
    assert len(m.notes) == 2 and m.notes[1][0].look == "big"
    m.clear()


def test_plain_words_sit_right_on_the_spot(app):
    m = Marks(lambda t: None)
    m.note("Day 1", (400, 300, 444, 344), plain=True)
    card = m.notes[0][0]
    middle = card.geometry().center()
    assert card.look == "plain" and abs(middle.x() - 422) <= 6 and abs(middle.y() - 322) <= 6
    m.clear()


def test_emoji_are_told_from_words():
    assert is_emoji("✋") and is_emoji("🎉 🎉") and not is_emoji("Go!") and not is_emoji("")


def test_the_line_goes_edge_to_edge():
    assert leader(QRect(200, 100, 80, 20), QRect(100, 100, 40, 20)) == [(200, 109), (139, 109)]


def test_the_indicator_names_the_task(app):
    assert title("Can you create a Word document with the summary of this page?") == "Create a Word document"
    assert title("please open Calculator.") == "Open Calculator"
    assert len(title("x" * 90)) <= 34


@pytest.fixture
def ui(app, monkeypatch):
    monkeypatch.setattr(Settings, "save", lambda self: None)
    window = Overlay(Settings(server_url="http://127.0.0.1:9/v1", model="m"))
    monkeypatch.setattr(window.agent, "submit", lambda text: None)
    yield window
    window.close()


def test_from_now_on_lasts_until_told_otherwise(ui):
    ui._submit("From now on, every time I say cheers, hit send")
    ui._submit("open my email")
    assert ui.agent.rules == ["From now on, every time I say cheers, hit send"]
    assert "cheers" in ui.agent._system()
    ui._submit("Forget that rule")
    assert not ui.agent.rules and "cheers" not in ui.agent._system()
    assert not FROM_NOW_ON.search("send it whenever you are ready")


def test_a_silent_server_is_reported(ui, monkeypatch):
    from flugs import ui as module
    own_clock(monkeypatch, module, monotonic=lambda: 100.0)
    for since, shown in ((0.0, False), (99.0, False), (95.0, True)):
        ui.agent.waiting = since
        ui._watch_connection()
        assert not ui.lag.isHidden() is shown
    assert ui.lag.text() == "Waiting for the model"
    ui.agent.thinking = True  # no fault of the connection
    ui._watch_connection()
    assert ui.lag.text() == "Thinking"


def test_the_model_is_told_about_all_of_it():
    for short in (False, True):
        text = system_prompt(True, short=short)
        for word in ('"do":"capture"', "top-left", '"to":50', '"keep":true', '"size":"large"', '"plain":true', "prove that a person"):
            assert word in text, word


# ---------------------------------------------------------------- seen in the creators' videos

def test_a_named_note_is_moved_and_updated_in_place(app):
    m = Marks(lambda t: None)
    m.note("Ryan 0", (200, 200, 244, 244), plain=True, name="ryan")
    m.note("Luke 0", (600, 200, 644, 244), plain=True, name="luke")
    was = m.notes[1][0].pos()
    m.note("Luke 1", plain=True, name="luke")  # new words, same place
    assert len(m.notes) == 2 and m.named["luke"][0].pos() == was
    m.note("Luke 1", (900, 500, 944, 544), plain=True, name="luke")
    assert len(m.notes) == 2 and m.named["luke"][0].pos() != was
    m.remove("ryan")
    assert [c for c, _ in m.notes] == [m.named["luke"][0]]
    m.notes[0][0].x.click()  # the person closes it themselves
    assert not m.named
    m.note("Luke 2", name="luke")
    assert len(m.notes) == 1
    m.clear()
    assert not m.named


def test_a_drawing_can_be_filled_replaced_and_removed(app):
    m = Marks(lambda t: None)
    sun = [(100, 100), (200, 100), (150, 200)]
    m.draw(sun, True, "#000000", "#ffd60a", "sun")
    m.draw(sun, True, "#000000", "#e5484d", "sun")
    assert len(m.canvas.shapes) == 1 and m.canvas.shapes[0][-1] == "#e5484d"
    picture = m.canvas.grab().toImage()
    k = picture.devicePixelRatio()
    x, y = 150 / QGuiApplication.primaryScreen().devicePixelRatio(), 130 / QGuiApplication.primaryScreen().devicePixelRatio()
    assert picture.pixelColor(round((x - m.canvas.x()) * k), round((y - m.canvas.y()) * k)).name() == "#e5484d"
    m.remove("sun")
    assert not m.canvas.shapes


def test_a_moving_arrow_settles(app, monkeypatch):
    from flugs import marks
    m = Marks(lambda t: None)
    m.note("Here", (100, 100, 140, 130), shape="arrow", moving=True)
    assert m.canvas._moving.isActive()
    m.canvas.grab()
    own_clock(monkeypatch, marks, monotonic=lambda: 1e12)
    m.canvas._move()
    assert not m.canvas._moving.isActive()
    m.clear()


def test_the_model_is_reminded_what_it_has_put_up(ui):
    a = ui.agent
    a._keep_track("note", {"name": "score", "text": "Ryan 0"})
    a._keep_track("draw", {"name": "sun"})
    a._keep_track("note", {"name": "score", "text": "Ryan 1"})
    a._keep_track("note", {"text": "no name"})
    said = str(a.messages(OBS, 0)[-1]["content"])
    assert "score ('Ryan 1')" in said and "sun ('a drawing')" in said and "no name" not in said
    a._keep_track("clear", {"name": "sun"})
    assert list(a.shown) == ["score"]
    a._keep_track("clear", {})
    assert not a.shown and "You have on the screen" not in str(a.messages(OBS, 0)[-1]["content"])


def sound(kind, seconds=1.2):
    rng, t = np.random.default_rng(3), np.arange(int(seconds * RATE)) / RATE
    out = rng.normal(0, 0.003, len(t))
    late = np.clip(t - 0.5, 0, None)
    on = t >= 0.5
    if kind == "clap":
        out += on * rng.normal(0, 0.35, len(t)) * np.exp(-late / 0.012)
    elif kind == "knock":
        out += on * 0.8 * np.sin(2 * np.pi * 120 * t) * np.exp(-late / 0.03)
    elif kind == "key":
        out += on * rng.normal(0, 0.04, len(t)) * np.exp(-late / 0.008)
    elif kind == "hiss":
        out += on * rng.normal(0, 0.3, len(t))
    elif kind == "talk":
        out += on * 0.4 * np.sign(np.sin(2 * np.pi * 140 * t)) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    return np.clip(out, -1, 1).astype(np.float32)


@pytest.mark.parametrize("kind, claps", [("clap", 1), ("knock", 0), ("key", 0), ("hiss", 0), ("talk", 0), ("quiet", 0)])
def test_only_a_clap_is_a_clap(kind, claps):
    d, audio = ClapDetector(), sound(kind)
    assert sum(d.feed(audio[i:i + BLOCK]) for i in range(0, len(audio) - BLOCK, BLOCK)) == claps


def test_claps_count_only_under_a_rule_about_them(ui, monkeypatch):
    sent = []
    monkeypatch.setattr(ui.agent, "submit", sent.append)
    ui._on_voice("clap", "")
    ui._submit("Post the next one whenever I clap")
    ui._on_voice("clap", "")
    assert ui.voice.claps and sent == ["Post the next one whenever I clap", "(The user clapped.)"]
    ui._submit("forget that rule")
    ui._on_voice("clap", "")
    assert len(sent) == 2 and not ui.voice.claps


def test_it_moves_out_of_the_way_when_asked(ui):
    ui._submit("Move yourself to the top right corner")
    assert ui._side == "right"
    ui._submit("put Flugs in the middle")
    assert ui._side == "centre" and MOVE_SELF.fullmatch("move the window to the left") is None
