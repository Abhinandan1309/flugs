"""The mouse pointer turns dark while Flugs has the mouse, so one look tells who is moving it.

Windows has a single pointer and draws it above everything, so a second one would always sit underneath it. Changing the
pointer's look for the time being costs nothing while it moves, and it can't trail behind. It is never written to
Windows' settings: Windows loads the person's own pointers again when asked, and does so by itself at every sign-in."""
from __future__ import annotations

import ctypes
import struct
import threading
import winreg
from functools import lru_cache

from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from . import theme

TAKES_THE_PLACE_OF = (32512, 32649, 32513)  # the arrow, the hand over links and the text cursor
SHAPE = ((0, 0), (5.6, 18.4), (9.8, 9.8), (18.4, 5.6))  # on a pointer of the usual size, from its tip

_user = ctypes.WinDLL("user32", use_last_error=True)
_user.CreateIconFromResourceEx.restype = ctypes.c_void_p
_user.CreateIconFromResourceEx.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
_user.SetSystemCursor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_changed = _wanted = False
_turn = threading.Lock()


def size() -> int:
    """As large as the person's own pointer: some have made theirs bigger to see it better."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors") as key:
            chosen = int(winreg.QueryValueEx(key, "CursorBaseSize")[0])
    except (OSError, ValueError, TypeError):
        chosen = 32
    return max(32, min(256, max(chosen, _user.GetSystemMetrics(13))))


def picture(side: int) -> tuple[QImage, int]:
    """The arrow, and how far its tip is from the corner."""
    k, edge = side / 32, 2.5
    image = QImage(side, side, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    points = [QPointF((x + edge) * k, (y + edge) * k) for x, y in SHAPE]
    arrow = QPainterPath(points[0])
    for p in points[1:]:
        arrow.lineTo(p)
    arrow.closeSubpath()
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    round_ = dict(s=Qt.PenStyle.SolidLine, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin)
    p.setPen(QPen(QColor("white"), 4.6 * k, **round_))  # the outline first, and a thinner dark line on it for the round corners
    p.drawPath(arrow)
    p.setPen(QPen(QColor(theme.INK[0]), 1.8 * k, **round_))
    p.setBrush(QColor(theme.INK[0]))
    p.drawPath(arrow)
    p.end()
    return image, round((edge - 1) * k)


@lru_cache(4)
def _data(side: int) -> bytes:
    image, tip = picture(side)
    held = QBuffer()
    held.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(held, "PNG")
    return struct.pack("<HH", tip, tip) + bytes(held.data())


def _handle(side: int) -> int:
    data = _data(side)
    return _user.CreateIconFromResourceEx(data, len(data), 0, 0x00030000, side, side, 0) or 0


def ours() -> bool:
    """Take over the pointer's look. False if Windows won't have it."""
    global _changed
    side, good = size(), True
    for kind in TAKES_THE_PLACE_OF:
        made = _handle(side)  # Windows keeps each one it is given, so it can't be shared
        if not made or not _user.SetSystemCursor(made, kind):
            good = False
            break
        _changed = True
    if not good:
        yours()
    return good


def yours() -> None:
    """Give the person their own pointers back. Also right after a start, in case the last run was cut off halfway."""
    global _changed
    _user.SystemParametersInfoW(0x0057, 0, None, 0)  # loads them from Windows' settings
    _changed = False


def show(on: bool) -> None:
    """Ours or theirs, without holding up the caller: loading the person's pointers takes Windows about 50 ms."""
    global _wanted
    if on == _wanted:
        return
    _wanted = on
    threading.Thread(target=_settle, daemon=True, name="pointer").start()


def _settle() -> None:
    with _turn:
        if _wanted != _changed:
            (ours if _wanted else yours)()
