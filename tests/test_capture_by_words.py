"""A table or picture on a page is captured by the words it belongs to, whole, however long the page is."""
import numpy as np
import pytest
from PIL import Image

from flugs import capture, uia, win32
from flugs import executor as module
from flugs.executor import ActionFailed, Executor, Observation
from flugs.uia import Part, belongs
from flugs.win32 import Window

WEB = Window(7, "Pumps - Edge", "Chrome_WidgetWin_1", 1, "msedge.exe")
OBS = Observation(WEB, [], [], (0, 0), (1000, 800))
at = lambda top, high, left=30, right=700: (left, top, right, top + high)  # noqa: E731

LOGO, HEADING = Part("picture", "A logo", at(300, 90, 30, 330)), Part("text", "6 Results", at(1000, 40), 2)
ONE, ONE_SAYS = Part("table", "", at(1080, 120)), Part("text", "Table 1: Flow of two pumps", at(1204, 24))
FIGURE = Part("figure", "", at(1700, 300))
HEAD, HEAD_SAYS = Part("picture", "", at(1700, 240)), Part("text", "Figure 1: Head of the pumps", at(1950, 24))
TWO_SAYS, TWO = Part("text", "Table 2: Flow of all pumps", at(2400, 24)), Part("table", "", at(2424, 1800))
PAGE = [Part("text", "Pump study", at(70, 40), 1), Part("text", "6 Results", at(120, 20)), Part("text", "Table 2: Flow of all pumps", at(145, 20)),
        Part("text", "As Table 1 shows, Figure 1 is right", at(200, 60)), LOGO, HEADING, Part("text", "These are the measurements.", at(1045, 24)),
        ONE, Part("text", "Pump A", at(1100, 20)), ONE_SAYS, FIGURE, HEAD, HEAD_SAYS, TWO_SAYS, TWO, Part("text", "Pump 41", at(3000, 20))]


@pytest.mark.parametrize("words, what", [("Table 1", ONE), ("6\nResults", ONE), ("Flow of two pumps", ONE), ("table 1 – flow of two pumps", ONE), ("Figure 1", HEAD), ("Head of the pumps", HEAD),
                                         ("Table 2: Flow of all pumps", TWO), ("Pump 41", TWO), ("A logo", LOGO), ("Results", ONE), ("Flow of the two pumps", ONE)])
def test_words_lead_to_their_table_or_picture(words, what):
    assert belongs(PAGE, words)[0] is what


@pytest.mark.parametrize("words", ["Costs", "", "–"])
def test_other_words_lead_to_nothing(words):
    assert belongs(PAGE, words) is None


def test_a_caption_in_pieces():
    pieces = [Part("text", t, at(1204, 24, 30 + 60 * i, 85 + 60 * i)) for i, t in enumerate(("Table 1: Flow of", "two", "pumps"))]
    assert belongs([HEADING, ONE, *pieces], "Table 1: Flow of two pumps")[0] is ONE


def test_a_picture_nobody_described_is_its_figure_without_the_caption():
    found, _ = belongs([ONE, FIGURE, HEAD_SAYS, TWO], "Figure 1")
    assert found.rect == (30, 1700, 700, 1950) and found.kind == "figure"
    page = Image.new("RGB", (300, 200), "white")
    page.paste("navy", (20, 10, 120, 90))
    assert capture.trimmed(page).size == (100, 80) and capture.trimmed(Image.new("RGB", (9, 9))).size == (9, 9)


def test_nothing_far_away_or_of_another_kind_is_taken_instead():
    lone, end = Part("text", "Figure 4: Losses", at(1230, 24)), Part("text", "7 Costs", at(1300, 40), 2)
    assert belongs([ONE, lone, TWO], "Figure 4") is None and belongs([ONE, Part("text", "Losses", at(1900, 24))], "Losses") is None
    assert belongs([end, Part("text", "8 Rest", at(1500, 40), 2), TWO], "Costs") is None
    assert uia.named([HEADING, ONE, LOGO, FIGURE]) == ["table after “6 Results”", "A logo"]


HIGH, BAR = 1800, (255, 0, 255)


@pytest.fixture
def x(monkeypatch, tmp_path):
    """A page with one table of 1800 rows of pixels, each with a shade of its own, and a bar that stays at the top of the window."""
    monkeypatch.setattr(capture, "FOLDER", tmp_path)
    monkeypatch.setattr(win32, "to_clipboard", lambda *a: True)
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    x = Executor(None, None, None, None, lambda: None)
    x.check, x._front = lambda: None, lambda obs: WEB
    state = {"top": 500, "high": HIGH, "until": 1e9, "page": 5000}

    class Inspector:
        def figure(self, hwnd, words):
            return ("table", words) if "flow" in words else ["Costs", "Rain"]

        def figure_at(self, hwnd, row=None):
            middle = state["high"] / 2 if row is None else row
            state["top"] = round(max(400 - middle, state["until"] * -1))
            return (30, state["top"], 230, state["top"] + state["high"]), (0, 100, 1000, 700)

    def look(box):
        rows = np.arange(box[1], box[3]) - state["top"]
        im = np.stack([rows // 256, rows % 256, np.zeros_like(rows)], 1).astype(np.uint8)[:, None].repeat(box[2] - box[0], 1)
        im[np.arange(box[1], box[3]) < 150] = BAR
        return Image.fromarray(im)
    monkeypatch.setattr(capture, "look", look)
    x.inspector, x.state = Inspector(), state
    return x


def rows(path):
    a = np.asarray(Image.open(path).convert("RGB")).astype(int)[:, 5]
    return (a[:, 0] * 256 + a[:, 1]).tolist()


def test_one_taller_than_the_window_is_put_together(x, tmp_path):
    said = x._do_capture({"of": "the flow table", "name": "Flow"}, OBS)
    assert rows(tmp_path / "Flow.png") == list(range(HIGH)) and "200 by 1800" in said and "several looks" in said


def test_one_that_fits_is_taken_at_once(x, tmp_path):
    x.state["high"] = 300
    assert "several" not in x._do_capture({"of": "flow", "name": "Flow"}, OBS) and rows(tmp_path / "Flow.png") == list(range(300))


def test_what_could_not_be_reached_is_said(x, tmp_path):
    x.state["until"] = 500
    said = x._do_capture({"of": "flow", "name": "Flow"}, OBS)
    assert "Only 67% of it" in said and rows(tmp_path / "Flow.png") == list(range(1200))


def test_words_that_lead_nowhere_get_the_names_there_are(x):
    x.inspector.figure = lambda hwnd, words: ["Costs", "Rain"]
    x._front = lambda obs: Window(7, "Notes", "X", 1, "x.exe")
    with pytest.raises(ActionFailed, match="Costs; Rain"):
        x._do_capture({"of": "flow"}, OBS)


def test_several_can_follow_each_other_in_one_reply_and_nothing_else_uses_old_places():
    from flugs import ahead, telling
    of = lambda words: {"do": "capture", "of": words}  # noqa: E731
    assert ahead.makes(of("Table 2")) and ahead.by_words(of("Table 2")) and not ahead.by_words(of("window")) and not ahead.by_words({"do": "capture"}) and not ahead.by_words({**of("x"), "id": 4})
    assert telling.doing(of("Table 2")) == "Taking a picture of “Table 2”" and telling.doing({"do": "capture"}) == "Taking a screenshot"


def test_the_model_is_told_about_all_of_it():
    from flugs.brain import system_prompt
    for short in (True, False):
        rules = system_prompt(True, short=short)
        assert '"of":"Table 2"' in rules and "or a file or folder" in rules
    assert module.MOST_LOOKS > 10 and uia.PICTURE == (100, 60)
