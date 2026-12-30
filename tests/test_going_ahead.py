"""Working without Allow once, and windows that run as administrator."""
import ctypes
import subprocess
import sys

import pytest
from test_progress import SAVE, Brain, run  # noqa: F401
from test_window import ui  # noqa: F401

from flugs import __main__ as start
from flugs import apps, forgive, safety, win32
from flugs.agent import AS_ADMIN, Agent
from flugs.brain import system_prompt
from flugs.config import Settings
from flugs.executor import ActionFailed, NeedsAdmin, Observation
from flugs.ui import SettingsDialog

ADMIN = win32.Window(77, "Administrator: Windows PowerShell", "ConsoleWindowClass", 7, "powershell.exe")
SCREEN = Observation(ADMIN, [], [], (0, 0), (1000, 1000))


@pytest.fixture
def ex(monkeypatch):
    monkeypatch.setattr(win32, "foreground", lambda: 77)
    monkeypatch.setattr(win32, "window_at", lambda x, y: 77)
    monkeypatch.setattr(win32, "describe", lambda hwnd: ADMIN)
    monkeypatch.setattr(win32, "is_own", lambda hwnd: False)
    monkeypatch.setattr(win32, "notifications", lambda: [])
    monkeypatch.setattr(win32, "_send", lambda *a: pytest.fail("something was sent to the window"))
    return Agent(Settings(), lambda *a: None).executor


def test_it_goes_ahead_unless_told_to_ask(ex):
    asked = []
    ex.approve = lambda why: asked.append(why) or False
    ex.ask_first = Settings().ask_first
    assert ex._ask(safety.Ask("Send it")) is False and not asked
    ex.ask_first = True
    with pytest.raises(ActionFailed, match="did not allow"):
        ex._ask(safety.Ask("Send it"))
    assert asked == ["Send it"]


def test_passwords_are_refused_either_way():
    from flugs.uia import Element
    field = Element(1, "edit", "Password", (0, 0, 9, 9), password=True)
    with pytest.raises(safety.Refused):
        safety.check_type("x", ADMIN, [field])


def test_the_model_is_told_which_way_it_is():
    for short in (False, True):
        free, asking = (system_prompt(True, short=short, ask_first=a) for a in (False, True))
        assert "nobody is asked first" in free and "The app itself asks" not in free
        assert "The app itself asks" in asking and "nobody is asked first" not in asking
        assert '"admin":true' in free and "{approval}" not in free + asking


def test_the_choice_is_in_settings(ui):  # noqa: F811
    dialog = SettingsDialog(ui.settings)
    assert dialog.before.currentData() == "review" and dialog._read().ask_first is False and dialog._read().review_seconds == 3
    dialog.before.setCurrentIndex(dialog.before.findData("go"))
    assert dialog._read().review_seconds == 0
    dialog.before.setCurrentIndex(dialog.before.findData("ask"))
    assert dialog._read().ask_first is True


@pytest.mark.parametrize("action", [
    {"do": "click", "x": 500, "y": 500}, {"do": "type", "text": "cd C:\\Projects\n"}, {"do": "key", "keys": "enter"},
    {"do": "scroll", "amount": 5}, {"do": "close"}, {"do": "drag", "x": 1, "y": 1, "to_x": 9, "to_y": 9}])
def test_an_administrator_window_is_named_as_the_reason(ex, monkeypatch, action):
    monkeypatch.setattr(win32, "out_of_reach", lambda hwnd: True)
    monkeypatch.setattr(win32, "responds", lambda hwnd: True)
    ex.ask_first = False
    with pytest.raises(NeedsAdmin, match="runs as administrator"):
        ex.run(action, SCREEN)


def test_the_task_stops_with_a_way_out_instead_of_trying_again(run):  # noqa: F811
    brain = Brain([SAVE], [SAVE], [SAVE])
    a, said = run(brain, result=lambda x: NeedsAdmin("“Setup” runs as administrator"))
    questions = [v for k, v in said if k == "question"]
    assert len(questions) == 1 and AS_ADMIN in questions[0]["options"]
    assert sum("runs as administrator" in x for x in a.history if x.startswith("FAILED")) == 1


def test_opening_as_administrator(ex, monkeypatch):
    began = []
    monkeypatch.setattr(ex.index, "find", lambda name: ("Windows PowerShell", "id"))
    monkeypatch.setattr(apps, "launch_admin", lambda app: began.append(app) or True)
    monkeypatch.setattr(apps, "launch_app", lambda app: pytest.fail("opened the ordinary way"))
    monkeypatch.setattr(win32, "is_admin", lambda: False)
    ex.ask_first = False
    with pytest.raises(NeedsAdmin):
        ex.run({"do": "open", "target": "Windows PowerShell", "admin": True}, SCREEN)
    monkeypatch.setattr(win32, "is_admin", lambda: True)
    fronts = iter([1])
    monkeypatch.setattr(win32, "foreground", lambda: next(fronts, 77))
    assert ex.run({"do": "open", "target": "Windows PowerShell", "admin": True}, SCREEN) == "opened Windows PowerShell"
    assert began == ["id"]


def test_the_restart_button_restarts(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(win32, "is_admin", lambda: False)
    ran, closed = [], []
    monkeypatch.setattr(win32, "run_as_admin", lambda *a: ran.append(a) or len(ran) > 1)
    monkeypatch.setattr(ui, "close", lambda: closed.append(1))
    ui._submit(AS_ADMIN)
    assert len(ran) == 1 and not closed and not ui.agent._inbox  # Windows was told No
    ui._submit(AS_ADMIN)
    assert closed and ran[1][0].endswith("pythonw.exe") and "--again" in ran[1][1]
    assert AS_ADMIN in [a.text() for a in ui._menu().actions()]


def test_ordinary_and_system_programs_are_told_apart():
    if win32.is_admin():
        pytest.skip("everything is within reach of an administrator")
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert not win32.runs_as_admin(child.pid)
    finally:
        child.communicate(b"\n", timeout=10)
    listed = subprocess.run(["tasklist", "/fo", "csv", "/nh", "/fi", "IMAGENAME eq winlogon.exe"], capture_output=True, text=True).stdout
    assert win32.runs_as_admin(int(listed.split('","')[1]))


def test_the_program_behind_a_start_menu_entry():
    path = apps.exe_of(r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe")
    assert path and path.lower().endswith(r"system32\windowspowershell\v1.0\powershell.exe")
    assert apps.exe_of("Microsoft.WindowsTerminal_8wekyb3d8bbwe!App") is None and apps.exe_of("Chrome") is None


def test_a_folder_called_flugs_isn_t_taken_for_the_app(monkeypatch):
    k, shown = ctypes.WinDLL("kernel32"), []
    k.CreateMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    held = k.CreateMutexW(None, False, "Flugs.OneCopy")
    u = ctypes.windll.user32
    monkeypatch.setattr(u, "FindWindowW", lambda *a: 5)
    monkeypatch.setattr(u, "FindWindowExW", lambda parent, after, *a: {5: 6}.get(after.value, 0))
    monkeypatch.setattr(u, "ShowWindow", lambda hwnd, how: shown.append(hwnd))
    monkeypatch.setattr(u, "SetForegroundWindow", lambda hwnd: None)
    monkeypatch.setattr(win32, "pid_of", lambda hwnd: hwnd)
    monkeypatch.setattr(win32, "process_name", lambda pid: {5: "explorer.exe", 6: "pythonw.exe"}[pid])
    try:
        assert start.already_running() and shown == [6]
    finally:
        k.CloseHandle(held)


def test_a_restarted_copy_waits_for_the_old_one(monkeypatch):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    monkeypatch.setattr(ctypes.windll.user32, "FindWindowW", lambda *a: 0)
    old = k.CreateMutexW(None, False, "Flugs.OneCopy")
    if ctypes.get_last_error() == 183:
        k.CloseHandle(old)
        pytest.skip("Flugs is open")
    import threading
    assert start.already_running(0.2)
    threading.Timer(0.4, lambda: k.CloseHandle(old)).start()
    assert not start.already_running(5)
    k.CloseHandle(start.main.lock)
