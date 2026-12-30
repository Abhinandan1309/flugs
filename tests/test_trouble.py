"""A fault in one of the threads that are always needed: it is written down, and the thread goes on."""
import ctypes
import threading
import time

import pytest

from flugs import takeover, trouble, win32
from flugs.takeover import Takeover


@pytest.fixture
def written(monkeypatch, tmp_path):
    monkeypatch.setattr(trouble, "TROUBLE", tmp_path / "errors.txt")
    monkeypatch.setattr(trouble, "on", True)
    monkeypatch.setattr(trouble, "_noted", {})
    return tmp_path / "errors.txt"


def until(there, seconds=5.0):
    end = time.monotonic() + seconds
    while not there() and time.monotonic() < end:
        time.sleep(0.01)
    return there()


def test_the_mouse_still_stops_it_after_a_fault(monkeypatch, written):
    """Taking the mouse is how they stop it. One bad moment in Windows must not take that away for the rest of the day."""
    spot, asked, taken = [100, 100], [0], threading.Event()
    over = threading.Event()

    def cursor():
        if over.is_set() and threading.current_thread() is not threading.main_thread():
            raise SystemExit
        asked[0] += 1
        if 3 < asked[0] < 9:
            raise OSError("not now")
        return tuple(spot)
    monkeypatch.setattr(win32, "cursor", cursor)
    monkeypatch.setattr(Takeover, "_by_hand", lambda self, x, y: True)
    monkeypatch.setattr(Takeover, "_goes_on", lambda self, x, y: True)
    monkeypatch.setattr(Takeover, "_only_put_back", lambda self, x, y: False)
    watch = Takeover(taken.set, lambda: None, lambda: None)
    threading.Thread(target=watch._poll, daemon=True).start()
    assert until(lambda: asked[0] > 12)
    watch.arm(grace=0)
    spot[:] = [400, 300]
    assert taken.wait(5)
    over.set()
    assert written.read_text("utf-8").count("\nOSError\n") == 1  # five faults at the same place are told once


class Keys:
    """Windows' part in listening to the keyboard: `messages` arrive one after the other."""

    def __init__(self, *messages):
        self.messages, self.hooks, self.gone = list(messages), [], []

    def SetWindowsHookExW(self, *_):
        self.hooks.append(len(self.hooks) + 1)
        return self.hooks[-1]

    def UnhookWindowsHookEx(self, hook):
        self.gone.append(hook)
        return True

    def RegisterHotKey(self, *_): return True

    def SetTimer(self, *_): return 1

    def GetMessageW(self, place, *_):
        if not self.messages:
            return 0
        ctypes.cast(place, ctypes.POINTER(takeover.w.MSG)).contents.message = self.messages.pop(0)
        return 1


def listen(monkeypatch, keys, on_hotkey=lambda: None):
    monkeypatch.setattr(takeover, "u", keys)
    monkeypatch.setattr(Takeover, "_buttons", lambda self: None)
    watch = Takeover(lambda: None, lambda: None, on_hotkey)
    watch._messages()
    return watch


def test_the_keyboard_is_listened_to_afresh(monkeypatch):
    """Windows drops a hook that answered late a few times and tells nobody, and then Esc would do nothing any more."""
    keys = Keys(0x0113, 0x0113)
    watch = listen(monkeypatch, keys)
    assert keys.hooks == [1, 2, 3] and keys.gone == [1, 2]  # never without one, and never two for long
    assert watch.hook_ok


def test_a_hook_that_cannot_be_renewed_is_kept(monkeypatch):
    keys = Keys(0x0113, 0x0113)
    first = keys.SetWindowsHookExW
    keys.SetWindowsHookExW = lambda *a: first() if not keys.hooks else 0
    watch = listen(monkeypatch, keys)
    assert keys.gone == [] and watch.hook_ok


def test_the_shortcut_still_works_after_a_fault(monkeypatch, written):
    pressed = []

    def open_it():
        pressed.append(1)
        if len(pressed) == 1:
            raise RuntimeError(" ".join(("a", "private", "letter")))
    listen(monkeypatch, Keys(0x0312, 0x0312), open_it)
    assert len(pressed) == 2
    said = written.read_text("utf-8")
    assert "\nRuntimeError\n" in said and "a private letter" not in said  # only where it was, never what it was about


def test_tests_write_nothing_down(monkeypatch, tmp_path):
    monkeypatch.setattr(trouble, "TROUBLE", tmp_path / "errors.txt")
    with trouble.kept():
        raise ValueError
    assert not (tmp_path / "errors.txt").exists()
