"""A quiet Windows notification, for when the person is not looking at Flugs."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w

from . import win32

AWAY = 45.0  # seconds without touching the PC, in a task at least as long, before “done” is worth a notification
UNANSWERED = 15.0  # seconds a question may wait before it is


class _Icon(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT), ("uCallbackMessage", w.UINT), ("hIcon", w.HICON),
                ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT),
                ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]


def worth_it(kind: str, took: float, untouched: float, hidden: bool) -> bool:
    """Would the person otherwise miss it? Someone who is watching the screen has already seen it there."""
    if hidden:  # put away, so there is nothing to see
        return True
    return took >= AWAY and untouched >= AWAY if kind == "done" else untouched >= UNANSWERED


def _tray_window() -> int:
    """The window behind our icon next to the clock."""
    find = win32.user32.FindWindowExW
    find.argtypes, find.restype = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR], w.HWND
    hwnd = None
    while hwnd := find(None, hwnd, None, "QTrayIconMessageWindow"):
        if win32.is_own(hwnd):
            return hwnd
    return 0


def show(tray, title: str, text: str) -> bool:
    """Without a sound, and not at all while Windows is set to do not disturb. Clicking it brings Flugs up."""
    if not tray:
        return False
    if win32.locked():
        text = "Unlock the PC to see it."  # the lock screen can be read by anyone
    if hwnd := _tray_window():
        icon = _Icon(cbSize=ctypes.sizeof(_Icon), hWnd=hwnd, uID=0, uFlags=0x10, szInfo=text[:250], szInfoTitle=title[:60],
                     dwInfoFlags=0x10 | 0x80)  # no sound, respect quiet time
        tell = ctypes.windll.shell32.Shell_NotifyIconW
        tell.argtypes, tell.restype = [w.DWORD, ctypes.POINTER(_Icon)], w.BOOL
        if tell(1, ctypes.byref(icon)):
            return True
    tray.showMessage(title, text, tray.icon(), 8000)
    return True
