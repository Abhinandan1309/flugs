"""How the screen is looked at.

Normally Flugs's own windows are hidden from every kind of screen capture, so that the model never sees them. That
hides them from the user's screen recorder too. When they should be in a recording, for a demo, they are shown to
everybody, and Flugs looks through Windows' magnifier instead, which can leave out chosen windows.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as w

import mss
import numpy as np
from mss.screenshot import ScreenShot

from . import win32

HOST, CHILD = 0x080800A0, 0x50000000  # never activated, in no taskbar, lets clicks through; and it is never shown at all


class _Header(ctypes.Structure):
    _fields_ = [("width", w.UINT), ("height", w.UINT), ("format", ctypes.c_byte * 16), ("stride", w.UINT),
                ("offset", w.UINT), ("size", ctypes.c_size_t)]


_Got = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, ctypes.c_void_p, _Header, ctypes.c_void_p, _Header, w.RECT, w.RECT, w.HRGN)


class Magnifier:
    """Takes pictures of the screen without our own windows. To be used on the thread that made it."""

    def __init__(self) -> None:
        self._mag, self._user = ctypes.WinDLL("magnification.dll"), ctypes.WinDLL("user32.dll")
        self._user.CreateWindowExW.restype = w.HWND
        self._user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        self._user.DestroyWindow.argtypes = [w.HWND]
        self._user.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
        self._mag.MagSetWindowFilterList.argtypes = [w.HWND, w.DWORD, ctypes.c_int, ctypes.POINTER(w.HWND)]
        self._mag.MagSetImageScalingCallback.argtypes = [w.HWND, _Got]
        self._mag.MagSetWindowSource.argtypes = [w.HWND, w.RECT]
        self._host = self._view = None
        self._left_out: list[int] = []
        self._size, self._data = (0, 0), None
        self._callback = _Got(self._got)
        if not self._mag.MagInitialize():
            raise OSError("Windows' magnifier isn't available")

    def __enter__(self) -> Magnifier:
        return self

    def __exit__(self, *_) -> None:
        if self._host:
            self._user.DestroyWindow(self._host)
        self._mag.MagUninitialize()

    def _got(self, _window, source, header, *_rest) -> bool:
        row = header.width * 4
        if header.stride == row:
            self._data = bytearray(ctypes.string_at(source + header.offset, row * header.height)), header.width, header.height
        else:
            self._data = bytearray(b"".join(ctypes.string_at(source + header.offset + y * header.stride, row) for y in range(header.height))), \
                header.width, header.height
        return True

    def _fit(self, width: int, height: int) -> None:
        if self._size == (width, height):
            return
        if self._host:
            self._user.DestroyWindow(self._host)
        self._host = self._user.CreateWindowExW(HOST, "Static", "Flugs eye", 0x80000000, 0, 0, width, height, None, None, None, None)
        self._view = self._user.CreateWindowExW(0, "Magnifier", "", CHILD, 0, 0, width, height, self._host, None, None, None)
        if not self._view or not self._mag.MagSetImageScalingCallback(self._view, self._callback):
            raise OSError("Windows' magnifier isn't available")
        self._size, self._left_out = (width, height), []

    def grab(self, box: dict) -> ScreenShot:
        """The same as mss, so that either can be used."""
        left, top, width, height = box["left"], box["top"], box["width"], box["height"]
        # Windows reads beyond its own memory when more is asked for than fits on the main screen, so a larger
        # second screen is taken in pieces
        most = [max(64, self._user.GetSystemMetrics(i)) for i in (0, 1)]
        across, down = -(-width // most[0]), -(-height // most[1])
        if across * down == 1:
            return ScreenShot.from_size(self._piece(left, top, width, height), width, height)
        wide, high = -(-width // across), -(-height // down)
        whole = np.empty((height, width, 4), np.uint8)
        for y in range(down):
            for x in range(across):
                a, b = min(x * wide, width - wide), min(y * high, height - high)
                whole[b:b + high, a:a + wide] = np.frombuffer(self._piece(left + a, top + b, wide, high), np.uint8).reshape(high, wide, 4)
        return ScreenShot.from_size(bytearray(whole.tobytes()), width, height)

    def _piece(self, left: int, top: int, width: int, height: int) -> bytearray:
        self._fit(width, height)
        ours = sorted(win32.own_windows() - {self._host})
        if ours != self._left_out:
            if not self._mag.MagSetWindowFilterList(self._view, 0, len(ours), (w.HWND * max(1, len(ours)))(*ours)):
                raise OSError("Windows' magnifier can't leave out Flugs's windows")
            self._left_out = ours
        self._data = None
        message = w.MSG()
        for wait in (0.02, 0.08, 0.2, 0.4, 0):  # a very busy PC sometimes gives none at first
            while self._user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                self._user.DispatchMessageW(ctypes.byref(message))
            if self._mag.MagSetWindowSource(self._view, w.RECT(left, top, left + width, top + height)) and self._data:
                break
            time.sleep(wait)
        if not self._data:
            raise OSError("Windows' magnifier gave no picture")
        data, got_width, got_height = self._data
        if (got_width, got_height) != (width, height):
            raise OSError(f"Windows' magnifier gave {got_width} by {got_height} instead of {width} by {height}")
        return data


def camera():
    """What to take pictures with now."""
    return Magnifier() if win32.on_show() else mss.MSS()


def works() -> bool:
    """Whether this PC can show our windows in recordings without showing them to the model."""
    try:
        with Magnifier() as eye:
            left, top, right, bottom = win32.monitor_of(0).box
            shot = eye.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
            return any(shot.raw[::997])
    except (OSError, AttributeError, ValueError):
        return False
