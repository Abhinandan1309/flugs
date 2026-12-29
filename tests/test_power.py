"""Shutting down, restarting and signing out: only when asked, always with a moment to cancel, never over unsaved work.
conftest replaces the real call, so nothing here can touch this PC."""
import pytest

from flugs import executor as ex
from flugs import fits, forgive, instant, marks, safety, win32
from flugs.executor import ActionFailed, Executor
from flugs.uia import Element


def window(process="notepad.exe", title="Notes", cls=""):
    return win32.Window(**{**{f: 0 for f in win32.Window.__dataclass_fields__}, "hwnd": 7, "title": title, "cls": cls, "process": process})


def element(name, kind="button"):
    values = {f: "" for f in Element.__dataclass_fields__}
    return Element(**{**values, "id": 1, "name": name, "kind": kind, "rect": (0, 0, 80, 30), "password": False, "enabled": True, "focused": True})


@pytest.fixture
def pc(monkeypatch):
    """An executor with the pause, which goes through unless told otherwise."""
    e = Executor.__new__(Executor)
    e.ask_first, e.lasted, e.reviews, e.go = False, "", [], True
    e.vet = None
    e.approve = lambda reason: True

    def review(ask, rect):
        e.reviews.append(ask)
        return e.go
    e.review = review
    monkeypatch.setattr(ex.win32, "list_windows", lambda titled_only=True: e.windows)
    e.windows = []
    return e


@pytest.mark.parametrize("said,what", [("shut down", "shut down"), ("Shutdown", "shut down"), ("turn off", "shut down"), ("reboot", "restart"), ("log off", "sign out"), ("hibernate", "sleep")])
def test_each_gets_the_pause_and_happens_once(pc, stays_on, said, what):
    pc._do_power({"do": "power", "what": said}, None)
    assert stays_on == [what] and [a.kind for a in pc.reviews] == ["power"]


def test_cancelling_leaves_the_pc_on(pc, stays_on):
    pc.go = False
    with pytest.raises(ActionFailed, match="did not allow"):
        pc._do_power({"do": "power", "what": "restart"}, None)
    assert stays_on == []


def test_locking_loses_nothing_so_it_is_immediate(pc, stays_on):
    pc._do_power({"do": "power", "what": "lock"}, None)
    assert stays_on == ["lock"] and not pc.reviews


def test_anything_else_is_refused(pc, stays_on):
    with pytest.raises(ActionFailed):
        pc._do_power({"do": "power", "what": "format"}, None)
    assert stays_on == []


def test_unsaved_work_is_named(pc):
    pc.windows = [window(title="*budget.txt - Notepad"), window("code.exe", "● main.py - app - Visual Studio Code"), window("chrome.exe", "News")]
    pc._do_power({"do": "power", "what": "shut down"}, None)
    assert "not saved in budget.txt - Notepad, main.py" in pc.reviews[0].reason and "News" not in pc.reviews[0].reason


def fit(*said):
    f = fits.Fit.__new__(fits.Fit)
    f.__dict__.update(said=list(said), typed=[], clicked=[], done=[], doubted=set(), settled=False, back=False)
    return f


UNSAVED = "Shut down this PC while changes are not saved in budget.txt"


@pytest.mark.parametrize("said,reason,wrong", [
    ("shut down my laptop", "Shut down this PC", ""),
    ("turn off the computer when you are done", "Shut down this PC", ""),
    ("switch my pc off", "Shut down this PC", ""),
    ("turn it off", "Shut down this PC", ""),
    ("open the report", "Shut down this PC", "didn't ask"),
    ("shut down my laptop", UNSAVED, "aren't saved in budget.txt"),
    ("shut down my laptop anyway", UNSAVED, ""),
    ("shut down without saving", UNSAVED, ""),
])
def test_it_has_to_fit_the_request(said, reason, wrong):
    assert wrong in fit(said).doubt("power", reason, "", []) and bool(wrong) == bool(fit(said).doubt("power", reason, "", []))


def test_a_ban_holds():
    assert fit("install the updates but don't restart").ruled_out("power") and not fit("restart the pc").ruled_out("power")


@pytest.mark.parametrize("name,process,final", [
    ("Shut down", "startmenuexperiencehost.exe", True), ("Restart", "startmenuexperiencehost.exe", True), ("Sign out", "explorer.exe", True),
    ("Update and restart", "startmenuexperiencehost.exe", True), ("Update and shut down", "startmenuexperiencehost.exe", True), ("Restart now", "systemsettings.exe", True),
    ("Shut down anyway", "explorer.exe", True), ("Sign out", "chrome.exe", False), ("Log out", "slack.exe", False), ("Restart tutorial", "code.exe", False),
    ("Shut down policy.pdf", "explorer.exe", False), ("Sleep", "startmenuexperiencehost.exe", False), ("Power", "startmenuexperiencehost.exe", False)])
def test_the_buttons_count_too(name, process, final):
    ask = safety.check_click([element(name)], window(process, "Start"))
    assert (ask is not None and ask.kind == "power") == final


def test_the_dialog_behind_alt_f4_and_the_menu_behind_windows_x():
    box = window("explorer.exe", "Shut Down Windows")
    assert safety.check_key("enter", box, [element("What do you want the computer to do?", "combobox")]).kind == "power"
    assert safety.check_click([element("OK")], box).kind == "power"
    cancel = safety.check_click([element("Cancel")], box)
    assert cancel is None or cancel.kind != "power"
    assert safety.check_key("u", window("explorer.exe", ""), [element("Shut down", "menuitem")]).kind == "power"
    assert safety.check_key("u", window("notepad.exe", ""), [element("Edit", "edit")]) is None


def test_a_typed_command_counts_as_shutting_down_but_not_on_another_machine(pc):
    pc.windows = [window(title="*a.txt - Notepad")]
    pc._ask(safety.Ask("Run “shutdown /s /t 60” in “cmd”", "run"))
    assert pc.reviews[-1].kind == "power" and "not saved" in pc.reviews[-1].reason
    pc._ask(safety.Ask("Run “ssh gpu1 'sudo reboot'” in “cmd”", "run"))
    assert pc.reviews[-1].kind == "run"


@pytest.mark.parametrize("said,what", [("shut down my laptop", "shut down"), ("Restart the PC", "restart"), ("turn off this computer", "shut down"), ("lock my computer", "lock")])
def test_it_needs_no_model(said, what):
    assert instant.read(said, window()) == {"do": "power", "what": what}


@pytest.mark.parametrize("said", ["restart the video", "shut down the server on 79", "lock the first row", "turn off the subtitles", "how do I restart my pc"])
def test_other_things_go_to_the_model(said):
    got = instant.read(said, window())
    assert not isinstance(got, dict) or got["do"] != "power"


def test_a_models_sleep_still_means_waiting():
    assert forgive.action({"action": "sleep", "seconds": 2})["do"] == "wait"


def test_windows_is_asked_without_force():
    import inspect
    source = inspect.getsource(inspect.getmodule(win32.Window).__dict__["every_window"])  # the real power is replaced in tests
    text = open(win32.__file__, encoding="utf-8").read()
    body = text[text.index("def power("):text.index("def every_window")]
    assert '"/f"' not in body and '["/s", "/t", "0"]' in body and source
