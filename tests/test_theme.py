"""The look: light and dark, still when Windows wants no animations, and notes that can be read on what is behind them."""
import time

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel

from flugs import theme
from flugs.agent import CONFIRM, IDLE, WORKING
from flugs.ui import SettingsDialog
from tests.test_window import ui  # noqa: F401


def contrast(a: str, b: str) -> float:
    def light(c):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in QColor(c).getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    x, y = sorted((light(a), light(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


@pytest.mark.parametrize("t", [theme.LIGHT, theme.DARK], ids=["light", "dark"])
def test_everything_can_be_read(t):
    for ink in ("text", "text2", "text3", "wait", "error", "accent"):
        assert contrast(t[ink], t["surface"]) >= 4.5, ink
    assert contrast(t["on"], t["accent"]) >= 4.5 and contrast(t["text"], t["hover"]) >= 7 and contrast(t["text2"], t["field"]) >= 4.5
    for back, text in (theme.INK, theme.PAPER):
        soft, softer, warn = theme.shades(back, text)
        assert contrast(text, softer) >= 7 and contrast(warn, back) >= 4.5
    for sheet in (theme.DIALOG, theme.BAR, theme.MENU):
        assert "%" not in theme.fill(sheet, t)


@pytest.mark.parametrize("bright, back", [(0.9, theme.INK[0]), (0.1, theme.PAPER[0]), (None, theme.INK[0])])
def test_a_note_stands_out_from_what_is_behind_it(ui, bright, back):  # noqa: F811
    ui.marks.behind, ui.marks.dark = lambda place: bright, False
    ui.marks.note("Total: 42", rect=(300, 300, 380, 330), shape="circle")
    assert back in ui.marks.notes[0][0].styleSheet()
    assert ui.marks.canvas.tone(ui.marks.canvas.shapes[0]) == theme.DRAW[bright == 0.1]
    ui.marks.colours = ("#ffee00", "#000000")  # what was asked for always wins
    ui.marks.note("Yellow", rect=(300, 300, 380, 330))
    assert "#ffee00" in ui.marks.notes[-1][0].styleSheet()


def test_how_bright_it_is_there(ui, monkeypatch):  # noqa: F811
    import numpy as np
    from flugs import eye, win32
    picture = np.zeros((400, 600, 4), np.uint8)
    picture[:, 300:] = 255
    shot = lambda p: type("Shot", (), {"raw": bytearray(p.tobytes()), "size": (p.shape[1], p.shape[0])})()  # noqa: E731
    watcher, taken = ui.agent.watcher, []

    class Camera:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def grab(self, box):
            taken.append(box)
            return shot(np.full((box["height"], box["width"], 4), 255, np.uint8))

    monkeypatch.setattr(eye, "camera", Camera)
    monkeypatch.setattr(win32, "monitors", lambda: [win32.Monitor((0, 0, 1000, 800), (0, 0, 1000, 760), True)])
    watcher._shot = shot(picture), (0, 0, 600, 400)
    assert watcher.light((20, 40, 200, 100)) == 0 and watcher.light((360, 40, 560, 100)) == 1 and not taken
    assert watcher.light((700, 500, 1200, 600)) == 1 and taken[-1] == {"left": 700, "top": 500, "width": 300, "height": 100}  # not in the picture
    watcher._shot = None  # between two tasks nothing is watched, and a guess put white notes on white pages
    assert watcher.light((20, 40, 200, 100)) == 1 and len(taken) == 2
    assert watcher.light((5000, 5000, 5100, 5100)) is None
    monkeypatch.setattr(Camera, "grab", lambda *a: 1 / 0)
    assert watcher.light((20, 40, 200, 100)) is None


def test_the_box_makes_room_once_the_work_has_begun(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(ui), "isActiveWindow", lambda self: False)
    monkeypatch.setattr("flugs.ui.QCursor", type("C", (), {"pos": staticmethod(lambda: ui.geometry().bottomRight() * 3)}))
    ui._open_box(True)
    ui._make_small()
    assert not ui.box.isHidden()  # nothing is going on
    ui.agent.state = WORKING
    ui.input.setText("and then")
    ui._make_small()
    assert not ui.box.isHidden() and ui.settle.isActive()  # they are writing
    ui.input.clear()
    ui._make_small()
    assert ui.box.isHidden() and not ui.orb.isHidden() and not ui.pill.isHidden()
    ui.agent.state = IDLE


def test_the_ball_says_how_it_stands(ui):  # noqa: F811
    ui._open_box(False)
    for state, mood in ((WORKING, "working"), (CONFIRM, "confirm"), (IDLE, "idle")):
        ui.agent.state = state
        ui._show_state(state)
        assert ui.orb.mood == mood
    ui._on_event("done", "Saved")
    assert ui.orb.mood == "done"
    ui._on_event("error", "The file is open in Excel.")
    assert ui.orb.mood == "error" and not ui.message.isHidden() and ui.message.text() == "The file is open in Excel."
    ui._put_message_away()
    assert ui.orb.mood != "error"
    ui._hearing = "hearing"
    ui._show_pill()
    assert ui.orb.mood == "hearing"


def test_no_clock_runs_while_nothing_changes(ui, monkeypatch):  # noqa: F811
    from PySide6.QtTest import QTest
    for on in (True, False):
        monkeypatch.setattr(theme, "moves", lambda on=on: on)
        ui.orb.set_mood("working", False)
        ui.orb.set_mood("idle", False)
        ui.status.set_busy(False)
        ui.status.setText("Ready" if on else "Done")
        end = time.monotonic() + 3
        while (ui.orb.timer.isActive() or ui.status.timer.isActive()) and time.monotonic() < end:
            QTest.qWait(20)
        assert not ui.orb.timer.isActive() and not ui.status.timer.isActive()


@pytest.mark.parametrize("online", [False, True])
def test_the_first_start(ui, monkeypatch, online):  # noqa: F811
    from flugs import ui as module
    monkeypatch.setattr(module.connect, "ONLINE", online)
    monkeypatch.setattr(module.shortcuts, "set_up", lambda *a: None)
    monkeypatch.setattr(module.Settings, "save", lambda self: None)
    ui.settings.server_url = ""
    dialog = SettingsDialog(ui.settings, shortcut="Ctrl+Alt+Space")
    if online:  # a service comes first there, and their own server is the last choice
        assert not dialog.form.isRowVisible(dialog.url)
        dialog.source.setCurrentIndex(dialog.source.count() - 1)
    assert dialog.save.text() == "Connect" and dialog.form.isRowVisible(dialog.url)
    dialog.url.setText("10.0.0.5:8000")
    dialog._show_result("http://10.0.0.5:8000/v1\nkimi", ["kimi"], "ok")
    assert dialog.pages.currentWidget() is dialog.last and dialog.save.text() == "Try it" and ui.settings.model == "kimi"
    dialog.save.click()
    assert dialog.result.isHidden() and dialog.result.text() == ""


def test_the_pointer_is_flugss_only_while_it_has_the_mouse(ui, pointer):  # noqa: F811
    ui.agent.state = WORKING
    ui._show_state(WORKING)
    assert True not in pointer  # it may only be looking or explaining
    ui.agent.executor.moving()
    assert pointer[-1] is True
    for state in (CONFIRM, IDLE):
        ui.agent.executor.moving()
        ui.agent.state = state
        ui._show_state(state)
        assert pointer[-1] is False


@pytest.mark.parametrize("side", [32, 48, 96, 256])
def test_the_arrow_can_be_seen_on_anything(side):
    from flugs import cursor
    image, tip = cursor.picture(side)
    at = lambda x, y: image.pixelColor(round(x * side / 32), round(y * side / 32))  # noqa: E731
    assert at(8, 8).name() == theme.INK[0] and at(8, 8).alpha() == 255  # dark inside
    around = [image.pixelColor(x, y) for x in range(side) for y in range(side)]
    assert any(c.alpha() == 255 and c.lightness() > 240 for c in around)  # and a white outline
    assert image.pixelColor(side - 1, side - 1).alpha() == 0
    assert image.pixelColor(tip, tip).alpha() > 0 and tip <= side / 12  # the spot it clicks is its tip


def test_the_persons_pointer_always_comes_back(monkeypatch):
    import importlib

    from flugs import cursor
    real = importlib.reload(cursor)
    log = []
    monkeypatch.setattr(real, "_handle", lambda side: 1)
    monkeypatch.setattr(real, "_user", type("U", (), {
        "GetSystemMetrics": staticmethod(lambda i: 32), "SetSystemCursor": staticmethod(lambda h, kind: log.append(kind) or kind != 32513),
        "SystemParametersInfoW": staticmethod(lambda *a: log.append("theirs"))}))
    assert not real.ours() and log[-1] == "theirs"  # Windows refused one of them: no mixture is left behind
    monkeypatch.setattr(real._user, "SetSystemCursor", staticmethod(lambda h, kind: log.append(kind) or True))
    for on in (True, True, False, True, False):
        real.show(on)
    end = time.monotonic() + 3
    while (real._changed or real._turn.locked()) and time.monotonic() < end:
        time.sleep(0.01)
    assert not real._changed and log[-1] == "theirs"


def test_the_job_is_named_once_and_old_counts_are_gone(ui, monkeypatch):  # noqa: F811
    ui._submit("write a shopping list")
    ui.agent.state = WORKING
    ui._on_event("requests", (0, 2))
    ui._news = ""
    ui._show_pill()
    shown = f"{ui.job.toolTip()} | {ui.job.text()} | {ui.status.toolTip()}"
    assert ui.status.toolTip() == "0 of 2 done" and ui.job.text() and not ui.status.text(), shown
    ui._on_event("requests", (2, 2))
    ui.agent.state = IDLE
    ui._submit("open my report")
    ui.agent.state = WORKING
    ui._show_pill()
    assert "2 of 2" not in ui.status.toolTip()


def test_ready_is_not_said_next_to_a_problem(ui):  # noqa: F811
    ui._close_box() if hasattr(ui, "_close_box") else ui.box.hide()
    ui._tell("Can't reach the model server.")
    assert ui.pill.isHidden() and not ui.message.isHidden()
    ui._put_message_away()
    assert not ui.pill.isHidden() or not ui.box.isHidden()


def test_the_countdown_stays_beside_its_button(ui):  # noqa: F811
    ui.marks.work = lambda: (0, 0, 1200, 700)  # the window with the button fills most of the screen
    ui.marks.review(kind="send", reason="Click “Send”", rect=(400, 300, 480, 330), seconds=3)
    card = ui.marks.reviewed
    at = card.pos()
    for _ in range(3):
        ui.marks.make_way()  # runs all the time; it moved the card to a corner, which looked like a second one
    assert ui.marks.reviewed is card and card.pos() == at


def test_the_card_shows_a_long_command_to_its_end(ui):  # noqa: F811
    path = "C:\\" + "\\".join(["quarterly_results"] * 16) + "\\last.txt"  # nowhere to break a line
    ui.marks.review(kind="run", reason=f"Run “del {path}” in “PowerShell”", rect=(400, 300, 480, 330), seconds=3)
    card = ui.marks.reviewed
    words = next(w for w in card.findChildren(QLabel) if "last" in w.text())
    assert words.text().replace("\u200b", "") == f"“del {path}” in “PowerShell”"
    assert words.minimumSizeHint().width() <= 380 and words.heightForWidth(words.width()) <= words.height()


def test_a_message_makes_room_for_itself(ui):  # noqa: F811
    ui.settings.server_url = ""
    dialog = SettingsDialog(ui.settings, shortcut="Ctrl+Alt+Space")
    dialog.show()
    was = dialog.key.height()
    dialog._tell("That is a web page, such as a chat site, not the model server itself. Ask your server admin for the API address.")
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert dialog.key.height() >= was and dialog.key.geometry().bottom() <= dialog.key.parentWidget().height()
    assert dialog.result.height() >= dialog.result.heightForWidth(dialog.result.width())
    dialog.close()


def test_a_sound_of_thinking_is_no_request(ui, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(ui, "_submit", lambda text, spoken=False: asked.append(text))
    ui.settings.server_url = "http://10.0.0.5:8000/v1"
    for text in ("Um,", "Uh.", "Please.", "Um, uh...", "Put Excel on screen too.", "Um, open Paint"):
        ui._heard(text)
    assert asked == ["Put Excel on screen two.", "Um, open Paint"]


def test_a_message_goes_once_its_page_has_gone(ui, monkeypatch):  # noqa: F811
    from flugs import marks as m
    title = ["Chat with Leah"]
    monkeypatch.setattr(m, "page_name", lambda hwnd: title[0])
    monkeypatch.setattr(ui.agent, "_last_window", 77, raising=False)
    monkeypatch.setattr(m.win32.user32, "IsWindow", lambda h: True, raising=False)
    ui._on_event("info", "I'm not sure this was sent: “See you at ten”. Please have a look there.")
    ui._keep_tidy()
    assert not ui.message.isHidden()
    title[0] = "Inbox"
    ui._keep_tidy()
    assert not ui.message.isHidden()  # the page changed at once, so nobody can have read it yet
    ui._shown_at -= 30
    ui._keep_tidy()
    assert ui.message.isHidden()
