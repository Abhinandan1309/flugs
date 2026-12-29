"""Awkward situations on a real Windows PC."""
import json
import subprocess
import sys
import time

import pytest

from flugs import config, win32
from flugs import executor as executor_module
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.win32 import Monitor, Window
from tests.clock import own_clock

SLOW = "import tkinter as tk,time\nr=tk.Tk(); r.title('Flugs frozen test'); r.geometry('200x80+0+0')\nr.after(300,lambda:time.sleep(30)); r.mainloop()"


@pytest.fixture
def frozen_window():
    app = subprocess.Popen([sys.executable, "-c", SLOW])
    try:
        end = time.monotonic() + 15
        while time.monotonic() < end:
            found = [x for x in win32.list_windows() if x.title == "Flugs frozen test"]
            if found and not win32.responds(found[0].hwnd):
                break
            time.sleep(0.1)
        yield found[0]
    finally:
        app.kill()


def test_a_frozen_program_does_not_hold_anything_up(frozen_window):
    a = Agent(Settings(send_images=False), lambda *x: None)
    a._last_window = frozen_window.hwnd
    a._watched = lambda: frozen_window.hwnd
    a.watcher.start()
    try:
        a.watcher.latest()
        begun = time.monotonic()
        obs = a._observe()
        assert obs.frozen and obs.elements == [] and time.monotonic() - begun < 1.5
        assert "isn't answering" in str(a.messages(obs)[-1]["content"])
        begun = time.monotonic()
        with pytest.raises(ActionFailed, match="not responding"):
            a.executor._do_place({"where": "left"}, obs)
        assert time.monotonic() - begun < 1
    finally:
        a.watcher.stop()


def test_a_window_that_is_gone_is_not_called_frozen():
    assert win32.responds(0x7FFFFFF0)


@pytest.mark.parametrize("swapped, sent", [(0, (0x0002, 0x0004)), (1, (0x0008, 0x0010))])
def test_left_click_stays_the_main_button_for_left_handed_people(monkeypatch, swapped, sent):
    flags, real = [], win32.user32

    class User32:
        def __getattr__(self, name):
            return getattr(real, name)

        def GetSystemMetrics(self, n):
            return swapped if n == 23 else real.GetSystemMetrics(n)
    monkeypatch.setattr(win32, "user32", User32())
    monkeypatch.setattr(win32, "_mouse", lambda f, *a, **k: flags.append(f))
    monkeypatch.setattr(win32, "_send", lambda items: None)
    win32.button("left"), win32.button("left", up=True)
    assert tuple(flags) == sent


def test_waits_until_a_held_key_is_let_go(monkeypatch):
    ex, until = Agent(Settings(), lambda *a: None).executor, time.monotonic() + 0.2
    monkeypatch.setattr(ex, "check", lambda: None)
    monkeypatch.setattr(executor_module.win32, "held_keys", lambda: ["ctrl"] if time.monotonic() < until else [])
    ex._keys_free()
    assert time.monotonic() >= until
    monkeypatch.setattr(executor_module.win32, "held_keys", lambda: ["alt"])
    clock = iter(range(0, 100, 3))
    own_clock(monkeypatch, executor_module, monotonic=lambda: next(clock))
    with pytest.raises(ActionFailed, match="alt key"):
        ex._keys_free()


@pytest.mark.parametrize("text", ["", "[1, 2]", "null", "{broken", '"x"'])
def test_a_damaged_settings_file_gives_the_usual_settings(tmp_path, text):
    path = tmp_path / "settings.json"
    path.write_text(text, "utf-8")
    assert Settings.load(path) == Settings()


def test_only_the_wrong_values_are_dropped(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"server_url": "http://10.0.0.5/v1", "max_steps": "many", "memory": None, "temperature": 0,
                                "from_a_newer_version": 1}), "utf-8")
    s = Settings.load(path)
    assert s.server_url == "http://10.0.0.5/v1" and s.max_steps == 400 and s.memory == [] and s.temperature == 0
    s.save(path)
    assert Settings.load(path) == s and [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_a_failed_save_leaves_the_old_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    Settings(model="old").save(path)
    monkeypatch.setattr(config.json, "dumps", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        Settings(model="new").save(path)
    monkeypatch.undo()
    assert Settings.load(path).model == "old"


def test_a_second_start_steps_aside():
    code = "from flugs import __main__ as m; print(m.already_running())"
    first = subprocess.Popen([sys.executable, "-c", code + "; input()"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert first.stdout.readline().strip() == "False"
        assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30).stdout.strip() == "True"
    finally:
        first.communicate("\n", timeout=10)


@pytest.mark.parametrize("scale, spot, seen", [(1.0, (400, 300), (400, 300)), (1.5, (1500, 900), (1000, 600)), (2.0, (3000, 1000), (1500, 500))])
def test_drawings_land_right_on_scaled_screens(scale, spot, seen):
    from flugs import marks

    class Screen:
        def geometry(self):
            from PySide6.QtCore import QRect
            return QRect(0, 0, round(3840 / scale), round(2160 / scale))

        def devicePixelRatio(self):
            return scale
    assert marks.logical(*spot, Screen()) == pytest.approx(seen)


def test_no_window_at_all_is_still_a_view():
    a = Agent(Settings(), lambda *x: None)
    screen = Monitor((0, 0, 1000, 1000), (0, 0, 1000, 960), True)
    text = str(a.messages(Observation(Window(0, "", "Progman", 0, "explorer.exe"), [], [], (0, 0), (1000, 1000), monitors=(screen,)))[-1])
    assert "Front window: Progman" in text and "none reported" in text


@pytest.mark.parametrize("needs, tried", [(1, ["plain"]), (2, ["plain", "input"]), (3, ["plain", "input", "joined"]), (9, ["plain", "input", "joined"])])
def test_bringing_a_window_forward_tries_harder_each_time(monkeypatch, needs, tried):
    from flugs import win32
    asked = []
    for name, how in (("_ask_plainly", "plain"), ("_ask_after_input", "input"), ("_ask_joined", "joined")):
        monkeypatch.setattr(win32, name, lambda h, how=how: asked.append(how))
    monkeypatch.setattr(win32, "foreground", lambda: 7 if len(asked) >= needs else 5)
    monkeypatch.setattr(win32, "user32", type("U", (), {"IsWindow": staticmethod(lambda h: True), "IsIconic": staticmethod(lambda h: False)}))
    assert win32.activate(7, 0.3) is (needs <= 3) and asked == tried


def test_the_app_list_survives_a_refused_start(monkeypatch):
    import subprocess
    from flugs import apps
    calls = []

    def run(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        return type("R", (), {"stdout": b'[{"Name":"Calculator","AppID":"calc"}]'})
    monkeypatch.setattr(subprocess, "run", run)
    own_clock(monkeypatch, apps, sleep=lambda s: None)
    index = apps.AppIndex()
    index._load()
    assert index.find("calculator") == ("Calculator", "calc") and len(calls) == 3
