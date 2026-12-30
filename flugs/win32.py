"""Thin ctypes layer over the Windows calls the agent needs."""
from __future__ import annotations

import ctypes
import functools
import os
import re
import threading
import time
from collections import deque
from ctypes import wintypes as w
from dataclasses import dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _U)]


user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = w.UINT
user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.GetForegroundWindow.restype = w.HWND
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.OpenInputDesktop.restype = w.HANDLE
user32.FindWindowExW.argtypes, user32.FindWindowExW.restype = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR], w.HWND
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.IsIconic.argtypes = [w.HWND]
user32.IsWindow.argtypes = [w.HWND]
user32.IsWindowVisible.argtypes = [w.HWND]
user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
user32.VkKeyScanW.argtypes = [w.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]
dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]

OWN_PID = os.getpid()


def enable_dpi_awareness() -> None:
    """Real pixels everywhere, so clicks land where the screenshot says."""
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


# ---------------------------------------------------------------- windows

@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    cls: str
    pid: int
    process: str


HALF = re.compile("[\ud800-\udfff]")


def whole(text: str | None) -> str:
    """A program may cut a title in the middle of an emoji. The half that is left can't be sent or saved."""
    return HALF.sub("\ufffd", text) if text else ""


def _text(fn, hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    fn(hwnd, buf, 512)
    return whole(buf.value)


def pid_of(hwnd) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _path_of(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


@functools.lru_cache(256)
def _description(path: str) -> str:
    """What a program calls itself, such as “Microsoft Excel” for excel.exe."""
    api = ctypes.WinDLL("version")
    api.GetFileVersionInfoSizeW.argtypes = [w.LPCWSTR, ctypes.c_void_p]
    api.GetFileVersionInfoW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p]
    api.VerQueryValueW.argtypes = [ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.UINT)]
    if not (size := api.GetFileVersionInfoSizeW(path, None)):
        return ""
    data, at, length = ctypes.create_string_buffer(size), ctypes.c_void_p(), w.UINT()
    if not api.GetFileVersionInfoW(path, 0, size, data) or not api.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(at), ctypes.byref(length)) or length.value < 4:
        return ""
    language, page = ctypes.cast(at, ctypes.POINTER(w.WORD * 2)).contents
    if not api.VerQueryValueW(data, f"\\StringFileInfo\\{language:04x}{page:04x}\\FileDescription", ctypes.byref(at), ctypes.byref(length)) or not length.value:
        return ""
    return ctypes.wstring_at(at).strip()


def described(pid: int) -> str:
    path = _path_of(pid)
    return _description(path) if path else ""


class _Placement(ctypes.Structure):
    _fields_ = [("length", w.UINT), ("flags", w.UINT), ("show", w.UINT), ("small", w.POINT), ("big", w.POINT), ("normal", w.RECT)]


def frame(hwnd: int) -> tuple[int, int, int, int]:
    """The part of a window that can be seen, without the invisible border Windows puts around it."""
    seen = w.RECT()
    return window_rect(hwnd) if dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 9, ctypes.byref(seen), ctypes.sizeof(seen)) else (seen.left, seen.top, seen.right, seen.bottom)


def spot_of(hwnd: int) -> tuple:
    """Where a window is and how it is shown, for `put_back`."""
    p = _Placement(ctypes.sizeof(_Placement))
    user32.GetWindowPlacement(w.HWND(hwnd), ctypes.byref(p))
    return window_rect(hwnd), p.show, p


def was_small(spot: tuple) -> bool:
    return spot[1] == 2


def put_back(hwnd: int, spot: tuple) -> bool:
    (l, t, r, b), show, placement = spot
    if not user32.IsWindow(w.HWND(hwnd)):
        return False
    if was_small(spot):  # minimised, its corner is far outside every screen. Only Windows' own note of it knows where it opens again
        placement.flags |= 4  # not waiting for a program that hangs
        return bool(user32.SetWindowPlacement(w.HWND(hwnd), ctypes.byref(placement)))
    if user32.IsZoomed(w.HWND(hwnd)) or user32.IsIconic(w.HWND(hwnd)):
        user32.ShowWindowAsync(w.HWND(hwnd), 9)
        _until(lambda: not user32.IsZoomed(w.HWND(hwnd)) and not user32.IsIconic(w.HWND(hwnd)), 1.0)
    for _ in range(2):
        user32.SetWindowPos(w.HWND(hwnd), None, l, t, r - l, b - t, 0x14)
        time.sleep(0.03)
    if show in (2, 3):
        user32.ShowWindowAsync(w.HWND(hwnd), {2: 6, 3: 3}[show])
        _until(lambda: bool(user32.IsZoomed(w.HWND(hwnd)) or user32.IsIconic(w.HWND(hwnd))), 1.0)
    return True


advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
advapi32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.ShellExecuteW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_int]
shell32.ShellExecuteW.restype = ctypes.c_void_p


def is_admin() -> bool:
    return bool(shell32.IsUserAnAdmin())


def runs_as_admin(pid: int) -> bool:
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    token = w.HANDLE()
    try:
        if not advapi32.OpenProcessToken(handle, 8, ctypes.byref(token)):
            # Refused, as for any administrator program. A few ordinary ones guard this too, but still let their memory be read
            other = kernel32.OpenProcess(0x10, False, pid)
            if other:
                kernel32.CloseHandle(other)
            return not other
        up, size = w.DWORD(), w.DWORD()
        return bool(advapi32.GetTokenInformation(token, 20, ctypes.byref(up), 4, ctypes.byref(size)) and up.value)
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.CloseHandle(handle)


def out_of_reach(hwnd) -> bool:
    """Windows ignores clicks and keys from an ordinary program in the window of an administrator one."""
    return bool(hwnd) and not is_admin() and runs_as_admin(pid_of(hwnd))


def run_as_admin(file: str, arguments: str = "", folder: str | None = None) -> bool:
    """Windows shows its own permission prompt first, unless we are administrator already. False if that was refused."""
    return (shell32.ShellExecuteW(None, "runas", file, arguments or None, folder, 1) or 0) > 32


def describe(hwnd) -> Window:
    pid = pid_of(hwnd)
    return Window(hwnd or 0, _text(user32.GetWindowTextW, hwnd),
                  _text(user32.GetClassNameW, hwnd), pid, process_name(pid))


def foreground() -> int:
    """The window that gets the keyboard. A nameless pop-up, such as a browser's Find box, counts as its app's window."""
    hwnd = user32.GetForegroundWindow() or 0
    if not hwnd or _text(user32.GetWindowTextW, hwnd):
        return hwnd
    return main_window(hwnd)


def main_window(hwnd: int) -> int:
    pid = pid_of(hwnd)
    if pid == OWN_PID:
        return hwnd
    owner = user32.GetAncestor(hwnd, 3) or 0  # GA_ROOTOWNER
    if owner != hwnd and owner and pid_of(owner) == pid and _text(user32.GetWindowTextW, owner):
        return owner
    if is_browser(hwnd):  # not every one of these says whose it is
        return next((x.hwnd for x in list_windows() if x.pid == pid), hwnd)
    return hwnd


def is_own(hwnd) -> bool:
    return bool(hwnd) and pid_of(hwnd) == OWN_PID


def covers(hwnd: int, x: int, y: int) -> bool:
    """Is the point inside the window's rectangle, see-through parts included?"""
    r = w.RECT()
    return bool(user32.IsWindowVisible(hwnd) and user32.GetWindowRect(hwnd, ctypes.byref(r))
                and r.left <= x < r.right and r.top <= y < r.bottom)


user32.GetWindow.argtypes = [w.HWND, w.UINT]
user32.GetWindow.restype = w.HWND


def repaint(hwnd: int) -> None:
    """A browser that opened behind another window can stay blank when it comes forward. A size change of one pixel wakes it."""
    r = w.RECT()
    if not user32.GetWindowRect(w.HWND(hwnd), ctypes.byref(r)):
        return
    for shorter in (1, 0):
        user32.SetWindowPos(w.HWND(hwnd), None, r.left, r.top, r.right - r.left, r.bottom - r.top - shorter, 0x4014)  # not waiting, not moving it forward
        time.sleep(0.05)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = w.RECT()
    user32.GetWindowRect(w.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


PLACES = {"left", "right", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "maximize", "minimize", "restore"}


def _until(done, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


def place(hwnd: int, where: str, screen: Monitor | None = None) -> bool:
    """Put a window on one half of a screen (its own if not given), or minimise, maximise or restore it.
    `where` can be "" to move it to another screen and keep its size. True if it worked."""
    if screen and where in ("", "maximize", "restore") and screen != monitor_of(hwnd):
        zoomed = bool(user32.IsZoomed(w.HWND(hwnd)))
        if zoomed or user32.IsIconic(w.HWND(hwnd)):
            user32.ShowWindowAsync(w.HWND(hwnd), 9)
            _until(lambda: not user32.IsZoomed(w.HWND(hwnd)) and not user32.IsIconic(w.HWND(hwnd)), 1.0)
        (l, t, r, b), (al, at, ar, ab) = window_rect(hwnd), screen.work
        for _ in range(2):  # it can change size by itself when the screens are scaled differently
            wide, high = min(r - l, ar - al), min(b - t, ab - at)
            if not user32.SetWindowPos(w.HWND(hwnd), None, al + (ar - al - wide) // 2, at + (ab - at - high) // 2, wide, high, 0x14):
                return False
            time.sleep(0.03)
        if zoomed and not where:
            where = "maximize"
    if not where:
        return screen is None or monitor_of(hwnd) == screen
    if where in ("maximize", "minimize", "restore"):
        user32.ShowWindowAsync(w.HWND(hwnd), {"maximize": 3, "minimize": 6, "restore": 9}[where])
        _until(lambda: bool(user32.IsZoomed(w.HWND(hwnd)) if where == "maximize" else user32.IsIconic(w.HWND(hwnd)) if where == "minimize"
                            else not user32.IsIconic(w.HWND(hwnd))), 1.0)
        time.sleep(0.05)
        zoomed, iconic = bool(user32.IsZoomed(w.HWND(hwnd))), bool(user32.IsIconic(w.HWND(hwnd)))
        return {"maximize": zoomed, "minimize": iconic, "restore": not iconic}[where]
    if user32.IsZoomed(w.HWND(hwnd)) or user32.IsIconic(w.HWND(hwnd)):
        user32.ShowWindowAsync(w.HWND(hwnd), 9)
        _until(lambda: not user32.IsZoomed(w.HWND(hwnd)) and not user32.IsIconic(w.HWND(hwnd)), 1.0)
    area = w.RECT(*(screen or monitor_of(hwnd)).work)
    l, t, r, b = area.left, area.top, area.right, area.bottom
    if "left" in where:
        r = (area.left + area.right) // 2
    if "right" in where:
        l = (area.left + area.right) // 2
    if "top" in where:
        b = (area.top + area.bottom) // 2
    if "bottom" in where:
        t = (area.top + area.bottom) // 2
    for _ in range(2):  # Windows adds an invisible border, which can change once the window has moved
        outer, seen = window_rect(hwnd), w.RECT()
        if dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 9, ctypes.byref(seen), ctypes.sizeof(seen)):
            seen = w.RECT(*outer)
        x, y = l - (seen.left - outer[0]), t - (seen.top - outer[1])
        right, bottom = r + (outer[2] - seen.right), b + (outer[3] - seen.bottom)
        if not user32.SetWindowPos(w.HWND(hwnd), None, x, y, right - x, bottom - y, 0x14):  # keep its order, don't activate
            return False
        time.sleep(0.03)
    return True


def clipboard_text() -> str | None:
    """The text that pasting would put in, "" if there is none, or None if it can't be read now."""
    k, u = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
    k.GlobalLock.argtypes, k.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
    k.GlobalUnlock.argtypes, k.GlobalSize.argtypes, k.GlobalSize.restype = [ctypes.c_void_p], [ctypes.c_void_p], ctypes.c_size_t
    u.OpenClipboard.argtypes, u.GetClipboardData.argtypes, u.GetClipboardData.restype = [w.HWND], [w.UINT], ctypes.c_void_p
    for _ in range(20):  # another program may have it open for a moment
        if u.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return None
    try:
        if not u.IsClipboardFormatAvailable(13):
            return ""
        memory = u.GetClipboardData(13)
        at = k.GlobalLock(memory) if memory else None
        if not at:
            return None
        try:
            return ctypes.string_at(at, k.GlobalSize(memory)).decode("utf-16-le", "replace").partition("\0")[0]
        finally:
            k.GlobalUnlock(memory)
    finally:
        u.CloseClipboard()


def to_clipboard(path, image=None) -> bool:
    """Put a file on the clipboard, and its picture for programs that take pictures but no files."""
    import io
    import struct
    names = (str(path) + "\0\0").encode("utf-16-le")
    things = {15: struct.pack("<IiiII", 20, 0, 0, 0, 1) + names}
    if image is not None:
        out = io.BytesIO()
        image.convert("RGB").save(out, "BMP")
        things[8] = out.getvalue()[14:]
    k, u = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
    k.GlobalAlloc.argtypes, k.GlobalAlloc.restype = [w.UINT, ctypes.c_size_t], ctypes.c_void_p
    k.GlobalLock.argtypes, k.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
    k.GlobalUnlock.argtypes = k.GlobalFree.argtypes = [ctypes.c_void_p]
    u.OpenClipboard.argtypes = [w.HWND]
    u.SetClipboardData.argtypes, u.SetClipboardData.restype = [w.UINT, ctypes.c_void_p], ctypes.c_void_p
    for _ in range(20):  # another program may have it open for a moment
        if u.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        u.EmptyClipboard()
        good = True
        for kind, data in things.items():
            memory = k.GlobalAlloc(2, len(data))
            if not memory:
                good = False
                continue
            ctypes.memmove(k.GlobalLock(memory), data, len(data))
            k.GlobalUnlock(memory)
            if not u.SetClipboardData(kind, memory):
                k.GlobalFree(memory)
                good = False
        return good
    finally:
        u.CloseClipboard()


def parts(hwnd: int) -> list[int]:
    """The visible pieces a window is made of, and any dialogs that belong to it. Just the window if there are none."""
    pieces, child = [], user32.GetWindow(hwnd, 5)
    while child and len(pieces) < 60:
        if user32.IsWindowVisible(child):
            pieces.append(child)
        child = user32.GetWindow(child, 2)
    dialogs = [x.hwnd for x in list_windows(titled_only=False) if user32.GetWindow(x.hwnd, 4) == hwnd]
    return dialogs + pieces if pieces else [hwnd]


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


_patient = ctypes.WinDLL("user32")
_patient.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.c_void_p]
_patient.SendMessageTimeoutW.restype = ctypes.c_ssize_t


def responds(hwnd: int, within: float = 0.4) -> bool:
    """Does the program that owns this window answer Windows at all? A frozen one would hold up anything asked of it."""
    result = ctypes.c_size_t()
    if _patient.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, round(within * 1000), ctypes.byref(result)):
        return True
    return not user32.IsWindow(hwnd)  # one that is gone isn't frozen


def held_keys() -> list[str]:
    """Ctrl, Alt or the Windows key, if held down right now. They would turn typing into shortcuts."""
    return [name for name, code in (("ctrl", 0x11), ("alt", 0x12), ("win", 0x5B), ("win", 0x5C))
            if user32.GetAsyncKeyState(code) & 0x8000]


def let_go() -> None:
    """Release what an action cut off halfway may still be holding down, so the PC isn't left with a stuck key."""
    for code in (0x10, 0x11, 0x12):
        if user32.GetAsyncKeyState(code) & 0x8000:
            _send([_key(code, up=True)])
    for name, code in (("left", 1), ("right", 2)):
        if user32.GetAsyncKeyState(code) & 0x8000:
            _send([_mouse(BUTTONS[name][1])])


def close(hwnd: int, seconds: float = 3.0, check=lambda: None) -> str:
    """Ask a window to close, as its ✕ does. The program may ask about unsaved work first; it is never forced.
    Returns "closed", "asking" when it has put up a question, or "open"."""
    if not user32.PostMessageW(hwnd, 0x10, 0, 0):
        return "closed" if not user32.IsWindow(hwnd) else "open"  # Windows refuses for programs run as administrator
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.03)
        if not user32.IsWindow(hwnd) or not any(x.hwnd == hwnd for x in list_windows(titled_only=False)):
            return "closed"  # some only hide, and stay in the corner of the taskbar
        if not user32.IsWindowEnabled(hwnd):
            return "asking"  # a question of its own keeps the window behind it from being used
        check()
    return "open"


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("all", w.RECT), ("work", w.RECT), ("flags", w.DWORD), ("device", w.WCHAR * 32)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, w.LPARAM)
_monitors = ctypes.WinDLL("user32")  # its own copy, so these signatures can't clash with another library's
_monitors.EnumDisplayMonitors.argtypes = [ctypes.c_void_p, ctypes.c_void_p, MONITORENUMPROC, w.LPARAM]
_monitors.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_monitors.MonitorFromWindow.argtypes, _monitors.MonitorFromWindow.restype = [w.HWND, w.DWORD], ctypes.c_void_p


@dataclass(frozen=True)
class Monitor:
    box: tuple[int, int, int, int]  # left, top, right, bottom in real pixels. Can be negative
    work: tuple[int, int, int, int]  # without the taskbar
    main: bool

    @property
    def size(self) -> tuple[int, int]:
        return self.box[2] - self.box[0], self.box[3] - self.box[1]


def _monitor(handle: int | None) -> Monitor | None:
    info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
    if not handle or not _monitors.GetMonitorInfoW(handle, ctypes.byref(info)):
        return None
    a, b = info.all, info.work
    return Monitor((a.left, a.top, a.right, a.bottom), (b.left, b.top, b.right, b.bottom), bool(info.flags & 1))


def mouse_pressed() -> bool:
    """Whether the left button is down, or went down since this was last asked."""
    return bool(user32.GetAsyncKeyState(2 if user32.GetSystemMetrics(23) else 1) & 0x8001)


def monitors() -> list[Monitor]:
    """Every connected screen, numbered as in Windows' own display settings, so that “screen 2” means the same there and here."""
    found: list[tuple] = []

    def visit(handle, *_):
        if m := _monitor(handle):
            info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
            _monitors.GetMonitorInfoW(handle, ctypes.byref(info))
            number = info.device.rpartition("DISPLAY")[2]
            found.append((int(number) if number.isdigit() else 99, not m.main, m.box[0], m.box[1], m))
        return True

    _monitors.EnumDisplayMonitors(None, None, MONITORENUMPROC(visit), 0)
    return [x[-1] for x in sorted(found, key=lambda x: x[:-1])]


def monitor_of(hwnd: int) -> Monitor:
    """The screen that most of a window is on, or the nearest one."""
    return _monitor(_monitors.MonitorFromWindow(hwnd, 2)) or \
        next(iter(monitors()), Monitor((0, 0, *screen_size()), (0, 0, *screen_size()), True))


def side(a: Monitor, b: Monitor) -> str:
    """Where screen `a` is, seen from `b`."""
    dx, dy = ((a.box[i] + a.box[i + 2] - b.box[i] - b.box[i + 2]) / 2 for i in (0, 1))
    return ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("below" if dy > 0 else "above")


WEB = ("Chrome_", "MozillaWindow")


def class_name(hwnd: int) -> str:
    return _text(user32.GetClassNameW, hwnd)


def is_browser_at(x: int, y: int) -> bool:
    """Is this spot drawn by Chromium or Firefox? That covers Chrome, Edge and apps built on them, such as Teams."""
    return _text(user32.GetClassNameW, user32.WindowFromPoint(w.POINT(x, y))).startswith(WEB)


def is_terminal(cls: str) -> bool:
    """The console and Windows Terminal, whatever runs in them."""
    return cls in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow")


def is_browser(hwnd: int) -> bool:
    return _text(user32.GetClassNameW, hwnd).startswith(WEB)


def window_at(x: int, y: int) -> int:
    return user32.GetAncestor(user32.WindowFromPoint(w.POINT(x, y)), 2) or 0


def list_windows(titled_only: bool = True) -> list[Window]:
    """Visible top-level windows, front to back, without our own."""
    found: list[int] = []

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            cloaked = w.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            if not cloaked.value:
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    out = [describe(h) for h in found if not is_own(h)]
    if titled_only:
        out = [x for x in out if x.title and x.cls not in ("Progman", "Shell_TrayWnd")]
    return out


def power(what: str) -> None:
    """End the session the way the Start menu does. Nothing is forced: a program with unsaved work can hold it up, and
    Windows then shows which one it is."""
    import subprocess
    if what == "lock":
        user32.LockWorkStation()
    elif what == "sleep":
        ctypes.WinDLL("powrprof").SetSuspendState(0, 0, 0)
    else:
        # /t 0 matters: with any other delay, Windows closes programs by force
        args = {"shut down": ["/s", "/t", "0"], "restart": ["/r", "/t", "0"], "sign out": ["/l"]}[what]
        done = subprocess.run(["shutdown", *args], capture_output=True, text=True, timeout=20, creationflags=0x08000000)
        if done.returncode:
            raise OSError((done.stderr or done.stdout).strip()[:200] or "Windows refused")


def every_window() -> set[int]:
    """All top-level windows, those out of sight included."""
    found: set[int] = set()
    user32.EnumWindows(WNDENUMPROC(lambda hwnd, _: found.add(hwnd) or True), 0)
    return found


def notifications() -> list[int]:
    """Notifications that have popped up. Windows keeps these out of its ordinary list of windows."""
    found, hwnd = [], None
    while hwnd := user32.FindWindowExW(None, hwnd, "Windows.UI.Core.CoreWindow", None):
        cloaked = w.DWORD()
        dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        if user32.IsWindowVisible(w.HWND(hwnd)) and not cloaked.value:
            left, top, right, bottom = window_rect(hwnd)
            wide, high = screen_size()
            small = 0 < right - left < wide * 0.6 and 0 < bottom - top < high * 0.9  # the Start menu and search are bigger
            if small and process_name(pid_of(hwnd)).lower() == "shellexperiencehost.exe":
                found.append(hwnd)
    return found


def activate(hwnd: int, timeout: float = 0.6) -> bool:
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    # Windows lets a program bring a window forward only if it was used last, and a spoken request uses no window.
    # An input event that does nothing, or joining the front window's input, counts as well
    end = time.monotonic() + timeout
    for ask, wait in ((_ask_plainly, 0.06), (_ask_after_input, 0.12), (_ask_joined, timeout)):
        if foreground() == hwnd:
            return True
        ask(hwnd)
        until = min(end, time.monotonic() + wait)
        while time.monotonic() < until:
            if foreground() == hwnd:
                return True
            time.sleep(0.005)
    return foreground() == hwnd


def _ask_plainly(hwnd: int) -> None:
    user32.SetForegroundWindow(hwnd)


def _ask_after_input(hwnd: int) -> None:
    try:
        _send([_mouse(0x0001)])  # a move by nothing
    except InputBlocked:
        pass
    user32.SetForegroundWindow(hwnd)


def _ask_joined(hwnd: int) -> None:
    theirs, ours = user32.GetWindowThreadProcessId(foreground() or hwnd, None), kernel32.GetCurrentThreadId()
    if not responds(foreground() or hwnd):
        return  # joined to a program that hangs, we would hang too
    joined = theirs != ours and user32.AttachThreadInput(ours, theirs, True)
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if joined:
            user32.AttachThreadInput(ours, theirs, False)


_on_show = False


def on_show() -> bool:
    """Are our own windows visible to screen recorders?"""
    return _on_show


def show_to_recorders(on: bool) -> None:
    """Whoever takes pictures for the model has to look past our windows from now on, before anybody can see them."""
    global _on_show
    _on_show = on


def hide_from_capture(hwnd: int) -> bool:
    return bool(user32.SetWindowDisplayAffinity(hwnd, 0 if _on_show else 0x11))


def own_windows() -> set[int]:
    """All our windows that are on the screen."""
    found = set()

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and pid_of(hwnd) == OWN_PID:
            found.add(hwnd)
        return True
    user32.EnumWindows(each, 0)
    return found


class click_through:
    """While active, mouse input passes through our windows to what is behind them."""

    def __init__(self, hwnds):
        self.hwnds = list(hwnds)

    def __enter__(self):
        self.old = [(h, user32.GetWindowLongPtrW(h, -20)) for h in self.hwnds]
        for h, style in self.old:
            user32.SetWindowLongPtrW(h, -20, style | 0x20 | 0x80000)
        return self

    def __exit__(self, *exc):
        for h, style in self.old:
            user32.SetWindowLongPtrW(h, -20, style)


def see_through(hwnd: int) -> None:
    """From now on the mouse goes through this window of ours."""
    user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | 0x20 | 0x80000)


class out_of_the_way:
    """Our windows are gone from the screen for a moment, without losing their place."""

    def __init__(self, hwnds):
        self.hwnds = [h for h in hwnds if user32.IsWindowVisible(h)]

    def __enter__(self):
        for h in self.hwnds:
            user32.ShowWindow(h, 0)
        return self

    def __exit__(self, *exc):
        for h in self.hwnds:
            user32.ShowWindow(h, 8)  # shown again without taking the keyboard


# ---------------------------------------------------------------- input

VK = {
    "enter": 0x0D, "return": 0x0D, "\n": 0x0D, "\r": 0x0D, "\t": 0x09, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "page_up": 0x21, "pagedown": 0x22, "page_down": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
    "win": 0x5B, "super": 0x5B, "meta": 0x5B, "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D,
    "plus": 0xBB, "minus": 0xBD, "volumedown": 0xAE, "volumeup": 0xAF,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
EXTENDED = {0xA5, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D, 0x2C, 0xAE, 0xAF}
BUTTONS = {"left": (0x02, 0x04), "right": (0x08, 0x10), "middle": (0x20, 0x40)}


class InputBlocked(RuntimeError):
    pass


def stay_awake(on: bool) -> None:
    """While a job runs, the PC doesn't go to sleep or turn its screen off. Ends with the thread that asked for it."""
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000003 if on else 0x80000000))


def locked() -> bool:
    """Is the PC locked, or showing a Windows permission prompt? Nothing can be seen or pressed then."""
    desktop = user32.OpenInputDesktop(0, False, 0x0100)
    if not desktop:
        return True
    user32.CloseDesktop(w.HANDLE(desktop))
    hwnd = foreground()
    return bool(hwnd) and process_name(pid_of(hwnd)).lower() in ("lockapp.exe", "logonui.exe")


presses = 0  # keys and buttons that have gone down so far, which tells whether a step that failed had already done something


def _down(item: INPUT) -> bool:
    return not item.ki.dwFlags & 2 if item.type == 1 else bool(item.mi.dwFlags & (0x0002 | 0x0008 | 0x0020))


def _send(items: list[INPUT]) -> None:
    global sent_last, presses
    sent_last = time.monotonic()
    arr = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)) != len(items):
        raise InputBlocked("Windows blocked the input (an administrator window or locked screen may be in front)")
    presses += sum(_down(i) for i in items)


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (2 if up else 0) | (1 if vk in EXTENDED else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0))


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(type=0, mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))


def parse_combo(combo: str) -> list[int]:
    codes, held = [], []
    for part in combo.lower().replace(" ", "").replace("\r\n", "\n").split("+"):
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and (scan := user32.VkKeyScanW(part)) != -1:
            codes.append(scan & 0xFF)  # “?” is a key with Shift held
            held += [vk for bit, vk in ((0x100, 0x10), (0x200, 0x11), (0x400, 0x12)) if scan & bit]
        else:
            raise ValueError(f"unknown key: {part!r}")
    return [vk for vk in held if vk not in codes] + codes


def press(combo: str) -> None:
    codes = parse_combo(combo)
    try:
        _send([_key(c) for c in codes])
    finally:
        _send([_key(c, up=True) for c in reversed(codes)])


def _unicode(ch: str) -> list[INPUT]:
    raw = ch.encode("utf-16-le", "surrogatepass")
    units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    return [INPUT(type=1, ki=KEYBDINPUT(0, unit, flags, 0, 0)) for flags in (4, 6) for unit in units]


def _drain(count: int) -> None:
    """Wait until the front app has worked through `count` input events.

    Every message sent here is answered only when the app comes back for more work, and it handles
    at least one waiting event each time. A fixed pause isn't enough: an app can stall on its first
    letter in a new script while it loads the font.
    """
    hwnd, answer = user32.GetForegroundWindow(), ctypes.c_size_t()
    time.sleep(0.01)
    end = time.monotonic() + 3
    for _ in range(count * 3 + 6):  # each key can become up to three messages
        user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x2, 1000, ctypes.byref(answer))
        if time.monotonic() > end:
            break


class _Gui(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("active", w.HWND), ("focus", w.HWND), ("capture", w.HWND),
                ("menu", w.HWND), ("move", w.HWND), ("caret", w.HWND), ("rect", w.RECT)]


def text_box() -> int:
    """The standard multi-line text box the cursor is in, or 0. Notepad is the main one.

    Windows 11's Notepad scrambles keystrokes that arrive quickly, whatever kind they are, so text for
    these goes in with `insert` instead.
    """
    _drain(4)  # a click or shortcut just before may still be waiting, and `insert` would overtake it
    gui = _Gui(size=ctypes.sizeof(_Gui))
    thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    if not user32.GetGUIThreadInfo(thread, ctypes.byref(gui)) or not gui.focus:
        return 0
    kind = _text(user32.GetClassNameW, gui.focus).lower()
    style = user32.GetWindowLongPtrW(gui.focus, -16)
    multi_line, read_only = style & 0x4, style & 0x800
    return gui.focus if (kind == "edit" or kind.startswith("richedit")) and multi_line and not read_only else 0


def insert(box: int, text: str) -> None:
    """Put text at the cursor of a `text_box`, replacing any selection. It can be undone as usual."""
    line, answer = ctypes.create_unicode_buffer(text.replace("\n", "\r\n")), ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(box, 0xC2, 1, ctypes.addressof(line), 0x2, 2000, ctypes.byref(answer)):
        raise InputBlocked("the app didn't accept the text")


user32.VkKeyScanExW.argtypes, user32.VkKeyScanExW.restype = [w.WCHAR, w.HANDLE], ctypes.c_short
user32.GetKeyboardLayout.argtypes, user32.GetKeyboardLayout.restype = [w.DWORD], w.HANDLE


def _strokes(ch: str, layout, caps: bool) -> list[INPUT] | None:
    """The keys a person would press for this letter, or None if this keyboard has no simple way to write it."""
    found = user32.VkKeyScanExW(ch, layout) if ord(ch) <= 0xFFFF else -1
    vk, held = found & 0xFF, (found >> 8) & 0xFF
    if found == -1 or held & ~7 or user32.MapVirtualKeyExW(vk, 2, w.HANDLE(layout)) & 0x80000000:  # that last one: an accent key that waits for a letter
        try:
            code = f"0{ch.encode('mbcs', 'strict')[0]}" if len(ch.encode("mbcs", "strict")) == 1 else ""
        except UnicodeEncodeError:
            code = ""
        # Alt and the letter's number: the way to write é on a keyboard that has none.
        return [_key(0x12), *(_key(0x60 + int(n), up=up) for n in code for up in (False, True)), _key(0x12, up=True)] if code else None
    if caps and ch.isalpha():
        held ^= 1
    # Ctrl and Alt together mean AltGr, which is the Alt on the right. Terminals tell them apart.
    hold = [k for bit, k in ((1, 0x10), (2, 0x11), (4, 0xA5 if held & 2 else 0x12)) if held & bit]
    return [*map(_key, hold), _key(vk), _key(vk, up=True), *(_key(k, up=True) for k in reversed(hold))]


def type_chunk(text: str) -> None:
    items: list[INPUT] = []
    front = foreground()
    # PowerShell in a console drops letters that don't come from a key, without a word. It still takes Enter.
    console = is_terminal(class_name(front))
    layout = user32.GetKeyboardLayout(user32.GetWindowThreadProcessId(front, None)) or user32.GetKeyboardLayout(0) if console else None
    caps = console and bool(user32.GetKeyState(0x14) & 1)
    for ch in text:
        if ord(ch) > 0xFFFF:
            # Some apps handle emoji ahead of letters still queued, which scrambles the order.
            if items:
                _send(items)
            _drain(max(len(items), 60))  # letters from the chunk before may still be waiting too
            items = []
            emoji = _unicode(ch)
            _send(emoji)
            _drain(len(emoji))
            continue
        if ch in "\n\t\x7f":
            vk = {"\n": 0x0D, "\t": 0x09, "\x7f": 0x2E}[ch]
            items += [_key(vk), _key(vk, up=True)]
            continue
        items += console and _strokes(ch, layout, caps) or _unicode(ch)
    if items:
        _send(items)


def cursor() -> tuple[int, int]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


sent_last = 0.0  # when we last gave Windows any input


def idle_seconds() -> float:
    """How long since the person last touched the mouse or keyboard. Our own input counts too."""
    info = (ctypes.c_uint * 2)(8, 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return ((kernel32.GetTickCount() - info[1]) & 0xFFFFFFFF) / 1000


trail: deque = deque(maxlen=500)  # where we put the pointer lately, and when


def move(x: int, y: int) -> None:
    trail.append((time.monotonic(), x, y))
    _send([_to(x, y)])


def _to(x: int, y: int) -> INPUT:
    left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    nx = round((x - left) * 65535 / max(1, width - 1))
    ny = round((y - top) * 65535 / max(1, height - 1))
    return _mouse(0x0001 | 0x8000 | 0x4000, nx, ny)


class _CursorInfo(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hCursor", ctypes.c_void_p), ("at", w.POINT)]


def double_click_time() -> float:
    """Two clicks at nearly the same place within so many seconds are a double click."""
    return user32.GetDoubleClickTime() / 1000


def pointer() -> int:
    """Which look the pointer has now, as a number, or 0 if it can't be told. Programs change it to show what the mouse would do there."""
    info = _CursorInfo(cbSize=ctypes.sizeof(_CursorInfo))
    return (info.hCursor or 0) if user32.GetCursorInfo(ctypes.byref(info)) and info.flags == 1 else 0


def is_arrow(look: int) -> bool:
    """The plain arrow, which no drawing tool has."""
    user32.LoadCursorW.restype, user32.LoadCursorW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]
    return bool(look) and look == user32.LoadCursorW(None, 32512)


astray: list[str] = []  # how far the pointer had been moved from its place just before a press or release, and when


def button(name: str, up: bool = False, at: tuple[int, int] | None = None) -> None:
    """The main button is “left” even when Windows has them swapped for a left-handed person.
    `at` is where it has to happen. Remote connections put the pointer elsewhere at any moment, so the place goes
    along with the press in one piece, which Windows lets nothing come between."""
    if name in ("left", "right") and user32.GetSystemMetrics(23):
        name = "right" if name == "left" else "left"
    press = _mouse(BUTTONS[name][1 if up else 0])
    if at is None:
        return _send([press])
    x, y = cursor()
    if max(abs(x - at[0]), abs(y - at[1])) > 2:
        astray[:] = [*astray[-19:], f"{time.strftime('%H:%M:%S')} {'letting go' if up else 'pressing'}, moved {x - at[0]},{y - at[1]}"]
    trail.append((time.monotonic(), *at))
    _send([_to(*at), press])


def wheel(amount: int, horizontal: bool = False) -> None:
    _send([_mouse(0x1000 if horizontal else 0x0800, data=amount * 120)])


_far = {"answer": False, "at": float("-inf"), "asking": None}
_far_lock = threading.Lock()


def at_a_distance() -> bool:
    """Whether this PC is being used over a remote connection at the moment. That can change while we run.
    Windows asks another service about it, which can leave a question unanswered for minutes. This is asked at every
    drawing, so nobody ever waits for it longer than a moment: until there is a new answer, the last one counts."""
    if user32.GetSystemMetrics(0x1000):  # SM_REMOTESESSION
        return True
    with _far_lock:
        first = _far["at"] == float("-inf")
        asking = _far["asking"]
        if asking is None or not asking.is_alive():
            if time.monotonic() - _far["at"] < 2:
                return _far["answer"]

            def ask() -> None:
                answer = _far_away()
                _far.update(answer=answer, at=time.monotonic())
            asking = _far["asking"] = threading.Thread(target=ask, daemon=True, name="session")
            asking.start()
            wait = 0.5 if first else 0.02
        else:
            wait = 0
    if wait:
        asking.join(wait)
    return _far["answer"]


def _far_away() -> bool:
    out, size = ctypes.c_void_p(), w.DWORD()
    api = ctypes.windll.wtsapi32
    if not api.WTSQuerySessionInformationW(None, -1, 16, ctypes.byref(out), ctypes.byref(size)):  # WTSClientProtocolType
        return False
    try:
        return ctypes.cast(out, ctypes.POINTER(ctypes.c_ushort))[0] != 0  # 0 at the PC itself, 1 and 2 from elsewhere
    finally:
        api.WTSFreeMemory(out)
