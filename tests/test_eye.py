"""For demos, screen recorders may see Flugs's windows. The model must still not."""
import ctypes
import time

import mss
import numpy as np
import pytest

from flugs import capture, eye, win32
from flugs.screen import ScreenWatcher

BOX = (30, 260, 230, 360)


@pytest.fixture
def black():
    """A plain window of our own, on top of everything for a moment."""
    win32.enable_dpi_awareness()
    if win32.locked():
        pytest.skip("the PC is locked")
    if not eye.works():
        pytest.skip("this PC can't leave windows out of a picture")
    u = ctypes.WinDLL("user32.dll")
    u.CreateWindowExW.restype = ctypes.c_void_p
    l, t, r, b = BOX
    hwnd = u.CreateWindowExW(0x08000088, "Static", "flugs test", 0x90000004, l, t, r - l, b - t, None, None, None, None)
    u.UpdateWindow(ctypes.c_void_p(hwnd))
    time.sleep(0.15)
    recorder.colour = recorder()[50, 100].astype(int)
    yield hwnd
    u.DestroyWindow(ctypes.c_void_p(hwnd))
    win32.show_to_recorders(False)


def recorder():
    """What an ordinary recorder gets."""
    with mss.MSS() as s:
        return np.asarray(s.grab({"left": BOX[0], "top": BOX[1], "width": 200, "height": 100}))[:, :, :3]


def seen(picture) -> bool:
    return float((np.abs(np.asarray(picture)[5:-5, 5:-5].astype(int) - np.asarray(recorder.colour)) < 4).all(axis=2).mean()) > 0.98


def test_recorders_see_it_and_the_model_does_not(black):
    before = capture.pixels(BOX)
    assert seen(recorder())
    win32.hide_from_capture(black)
    time.sleep(0.1)
    behind = recorder()
    assert seen(before)
    if seen(behind):
        pytest.skip("what is behind it looks the same")
    win32.show_to_recorders(True)
    win32.hide_from_capture(black)
    time.sleep(0.1)
    assert seen(recorder())  # the recorder has it
    mine = capture.pixels(BOX)
    assert not seen(mine) and np.abs(mine.astype(int) - behind.astype(int)).mean() < 6  # ours shows what is behind it


def test_the_watcher_changes_over_while_it_runs(black):
    win32.hide_from_capture(black)
    w = ScreenWatcher(fps=20)
    w.start()
    cut = lambda: np.asarray(w.latest()[0])[BOX[1]:BOX[3], BOX[0]:BOX[2]]  # noqa: E731
    try:
        time.sleep(0.4)
        first = cut()
        if seen(first):
            pytest.skip("what is behind it looks the same")
        win32.show_to_recorders(True)
        time.sleep(0.4)
        win32.hide_from_capture(black)
        time.sleep(0.4)
        count = w.captures
        assert not seen(cut()) and seen(recorder()) and w.error is None
        time.sleep(1)
        assert w.captures - count > 8  # and it isn't slow
        win32.show_to_recorders(False)
        win32.hide_from_capture(black)
        time.sleep(0.4)
        assert not seen(cut()) and not seen(recorder())
    finally:
        w.stop()


def test_windows_opened_later_are_left_out_too(black):
    win32.show_to_recorders(True)
    with eye.Magnifier() as m:
        area = {"left": BOX[0], "top": BOX[1], "width": 200, "height": 100}
        for _ in range(30):
            assert not seen(np.asarray(m.grab(area))[:, :, :3])
        assert black in m._left_out


def test_every_screen_comes_out_whole():
    """A second screen larger than the main one made Windows read beyond its memory."""
    win32.enable_dpi_awareness()
    if win32.locked() or not eye.works():
        pytest.skip("this PC can't leave windows out of a picture")
    main = win32.monitor_of(0).box
    boxes = [m.box for m in win32.monitors()] + [(0, 0, main[2] + 300, main[3] + 200)]  # larger than the main screen on any PC
    with eye.Magnifier() as m, mss.MSS() as plain:
        for left, top, right, bottom in boxes:
            area = {"left": left, "top": top, "width": right - left, "height": bottom - top}
            for _ in range(3):  # something may move between the two pictures
                ours, theirs = np.asarray(m.grab(area))[:, :, :3].astype(int), np.asarray(plain.grab(area))[:, :, :3].astype(int)
                if (alike := float((np.abs(ours - theirs) < 12).mean())) > 0.9:
                    break
            assert ours.shape == theirs.shape and alike > 0.9
