"""A PC without a microphone or speakers, as many desktops are until earphones are plugged in."""
import sys

import comtypes
import pytest

from flugs import __main__ as start
from flugs import overheard, trouble
from flugs.config import Settings
from flugs.ui import SettingsDialog
from tests.test_window import ui  # noqa: F401


class Nothing:
    def GetDefaultAudioEndpoint(self, *_):  # noqa: N802
        raise comtypes.COMError(-2147023728, "Element not found.", (None, None, None, 0, None))


@pytest.fixture
def silent(monkeypatch):
    monkeypatch.setattr(overheard, "_devices", lambda: Nothing())


@pytest.mark.parametrize("server", ["", "http://10.0.0.5:8000/v1"])
def test_settings_open_without_a_microphone(ui, silent, server):  # noqa: F811
    dialog = SettingsDialog(Settings(server_url=server))
    assert dialog.heard_by.text() == "None found"


def test_there_is_simply_no_name(silent):
    assert overheard.microphone_name() == ""


def test_a_fault_leaves_a_trace_without_what_was_typed(tmp_path, monkeypatch):
    monkeypatch.setattr(trouble, "TROUBLE", tmp_path / "errors.txt")
    monkeypatch.setattr(trouble, "on", True)
    monkeypatch.setattr(trouble, "_noted", {})
    try:
        raise ValueError(" ".join(("my", "secret", "words")))
    except ValueError:
        start.note(*sys.exc_info())
    said = (tmp_path / "errors.txt").read_text("utf-8")
    assert "ValueError" in said and "test_no_microphone" in said and "my secret words" not in said


def test_nothing_moves_when_the_mouse_comes_near(ui):  # noqa: F811
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication
    ui._open_box(True)
    QApplication.processEvents()
    before, seen = ui.more.geometry(), [w for w in ui.box.findChildren(type(ui.more)) if w.isVisible()]
    QApplication.sendEvent(ui, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
    QApplication.processEvents()
    assert ui.more.geometry() == before and [w for w in ui.box.findChildren(type(ui.more)) if w.isVisible()] == seen
    QApplication.sendEvent(ui, QEvent(QEvent.Type.Leave))
    assert "Hide" in [a.text() for a in ui._menu().actions()]
