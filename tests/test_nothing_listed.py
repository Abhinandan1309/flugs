"""What used to work only for the names and cases that had come up works for others too."""
import pytest

from flugs import apps, kits, safety
from flugs.agent import Agent
from flugs.config import Settings
from flugs.uia import Element
from flugs.win32 import Window


@pytest.fixture(scope="module")
def index():
    x = apps.AppIndex()
    x._ready.set()  # as on a PC whose Start menu shows none of them
    return x


@pytest.mark.parametrize("name, file", [("character map", "charmap"), ("registry editor", "regedit"), ("resource monitor", "resmon"), ("control panel", "control"),
                                        ("remote desktop", "mstsc"), ("Task Manager", "taskmgr"), ("charmap", "charmap"), ("mstsc.exe", "mstsc")])
def test_windows_own_tools_are_found_by_what_they_call_themselves(index, name, file):
    assert index.find(name)[1].lower().endswith(f"{file}.exe")


@pytest.mark.parametrize("name", ["help", "sort", "find", "budget", "calendar", "where", "more"])
def test_an_ordinary_word_never_starts_a_command_at_once(index, name):
    assert index.sure(name) is None


def button(name="Connect"):
    return [Element(1, "button", name, (0, 0, 80, 20))]


@pytest.mark.parametrize("process, title", [("mstsc.exe", "Remote Desktop Connection"), ("vncviewer.exe", "RealVNC Viewer"), ("AnyDesk.exe", "AnyDesk"), ("putty.exe", "PuTTY Configuration")])
def test_connecting_to_another_computer_pauses_in_every_such_program(process, title):
    win = Window(1, title, "x", 1, process)
    assert safety.check_click(button(), win).kind == "connect"


def test_other_connect_buttons_do_not(monkeypatch):
    assert safety.check_click(button(), Window(1, "Bluetooth devices", "x", 1, "SystemSettings.exe")) is None


@pytest.mark.parametrize("process, title", [("krita.exe", "Krita"), ("gimp-2.10.exe", "GIMP"), ("mspaint.exe", "Untitled - Paint")])
def test_drawing_rules_come_with_every_paint_program(process, title):
    assert "drawing" in kits.wanted("make it nicer", Window(0, title, "x", 1, process))


@pytest.mark.parametrize("said", ["the blue one", "my brother's place, 14 Lake Road", "book the later one and tell Ravi about it", "open the second file and read it to me"])
def test_an_answer_taken_for_something_else_can_be_put_right(said):
    a = Agent(Settings(), lambda *_: None)
    a._inbox = ["order a taxi to the airport"]
    a._take_messages()
    a._note("YOU (ask): Which pickup address should I give?")
    a._asked = a._answering = a._builds = True
    a._inbox = [said]
    a._take_messages()
    if len(a.plan.requests) != 1 or "taxi" not in a.plan.requests.items[0][0]:
        assert '"as":"part"' in " ".join(a.history[-2:])
        a._sort("part", None)
    (only, done), = a.plan.requests.items
    assert only == f"order a taxi to the airport … {said}" and not done and "taxi" in a._request
