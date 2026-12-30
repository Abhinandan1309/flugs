"""Notices when the person moves the mouse or types, so their input always wins.

The mouse is polled rather than hooked, so the cursor never lags. The keyboard uses a
low-level hook, which can tell real key presses from the agent's own.
"""
from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from ctypes import wintypes as w
from typing import Callable

from . import trouble, win32

MOVE_LIMIT = 12
VK_ESC = 0x1B
HOTKEY_ID = 1
# Tried in order, because another program may already own one. 1 = Alt, 2 = Ctrl, 4 = Shift.
HOTKEYS = (("Ctrl+Alt+Space", 1 | 2, 0x20), ("Ctrl+Shift+Space", 2 | 4, 0x20), ("Ctrl+Alt+D", 1 | 2, 0x44),
           ("Ctrl+Space", 2, 0x20))
LATE = 2.0  # seconds after which a place we put the pointer can't come back any more
TREMBLE, STEADY = 4, 4.0  # pixels that a mouse may tremble by itself, and seconds of nothing but that after which nobody is holding it
UNMOVED = 0.15  # seconds in which Windows would have told of a hand, if one had moved the pointer
LONE = 0.12  # seconds in which a hand that moves the mouse over a remote connection is seen to go on
PUSH = 24  # pixels by which a hand has to pull the pointer off a line that is being drawn
TYPING_HOLD = 4.0  # seconds after the last key in a window of ours in which the keyboard stays with them
ENTER, MODIFIERS = 0x0D, (0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6))
GRACE = 0.4  # after starting, let the hand that pressed the button come to rest


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
u = win32.user32
u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, w.HINSTANCE, w.DWORD]
u.SetWindowsHookExW.restype = w.HHOOK
u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
u.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
RENEW = 15_000  # ms after which the keyboard is listened to afresh
u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
u.CallNextHookEx.restype = LRESULT
_raw = ctypes.WinDLL("user32", use_last_error=True)  # its own copy, so these signatures can't clash with another library's
_raw.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
_raw.CreateWindowExW.restype = w.HWND
_raw.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), w.UINT, w.UINT]
_raw.GetRawInputData.argtypes = [w.HANDLE, w.UINT, w.LPVOID, ctypes.POINTER(w.UINT), w.UINT]
_raw.GetRawInputData.restype = w.UINT
_raw.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
_raw.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
HEADER = ctypes.sizeof(w.DWORD) * 2 + ctypes.sizeof(ctypes.c_void_p) * 2  # of what Windows tells about one movement or press


def pressed_or_turned(report: bytes) -> bool:
    """Whether the mouse tells of a button or the wheel there, and not only of a movement."""
    return report[:4] == bytes(4) and any(report[HEADER + 4:HEADER + 6])


class Takeover:
    def __init__(self, on_takeover: Callable[[], None], on_stop: Callable[[], None],
                 on_hotkey: Callable[[], None], preferred: str = "") -> None:
        self.on_takeover, self.on_stop, self.on_hotkey = on_takeover, on_stop, on_hotkey
        self.preferred = preferred
        self.active = False
        self._grace = 0.0
        self.hotkey = ""  # the shortcut that was free, if any
        self.ready = threading.Event()
        self.hook_ok = False
        self._lock = threading.RLock()
        self._baseline = self._seen_at = self._theirs = win32.cursor()  # and where the person's own hand last left it
        self._last_esc = 0.0
        self.reason = ""  # what the last takeover was: never which key
        self._jump: tuple[float, int, int] | None = None  # a movement from far away that hasn't gone on yet
        self._pulled = 0
        self._still = self._seen_at  # around here the pointer stays, but for trembling
        self._stirred = self._trembled = 0.0  # when it last really went somewhere, and when it only trembled
        self._strange: tuple[float, int, int] | None = None  # since when the pointer is somewhere else without any input that explains it, and where
        self._used = 0.0  # when a button or the wheel was used last
        self.writing: Callable[[bool], None] = lambda on: None  # they type in a window of ours, or have finished
        self.seen: deque[str] = deque(maxlen=8)  # the last movements and what was made of them, for the details in the activity list

    def start(self) -> None:
        threading.Thread(target=self._messages, daemon=True, name="keyboard").start()
        threading.Thread(target=self._poll, daemon=True, name="mouse").start()

    def arm(self, grace: float = GRACE) -> None:
        with self._lock:
            self._grace = time.monotonic() + grace
            self._baseline, self._jump = win32.cursor(), None
            self.active = True

    def disarm(self) -> None:
        with self._lock:
            self.active = False

    def injecting(self) -> "_Injecting":
        """Wrap the agent's own mouse input so it isn't mistaken for the person's."""
        return _Injecting(self)

    def _poll(self) -> None:
        while True:
            time.sleep(0.02)
            with trouble.kept():  # this is how they stop it by hand, so it must never end
                self._glance()

    def _glance(self) -> None:
        fire = False
        with self._lock:
            spot = win32.cursor()
            if spot != self._seen_at and spot != self._baseline:  # the agent sets the baseline each time it moves the mouse itself
                self._touched()
                if not self.active:
                    self._theirs = spot
            self._follow(spot)
            self._seen_at = spot
            if self.active and time.monotonic() < self._grace:
                self._baseline = win32.cursor()
            elif self.active:
                x, y = win32.cursor()
                bx, by = self._baseline
                fire = abs(x - bx) > MOVE_LIMIT or abs(y - by) > MOVE_LIMIT
                if fire and self._only_put_back(x, y):
                    fire = False
                    self._saw(x - bx, y - by, "put back, not a hand")
                    self._baseline, self._jump = (x, y), None
                elif not fire:
                    self._jump = None  # it is back where it was, or we have moved it since
                if fire and not self._by_hand(x, y):
                    fire = False
                    now = time.monotonic()
                    self._strange = self._strange or (now, x, y)
                    if now - self._strange[0] > UNMOVED:
                        self._saw(x - bx, y - by, "another program, not a hand")
                        self._baseline, self._jump, self._strange = (x, y), None, None
                else:
                    self._strange = None
                fire = fire and self._goes_on(x, y)
                if fire:
                    self._saw(x - bx, y - by, "paused")
                    self._theirs = x, y
                    self.active = False
                    self.reason = f"mouse moved {x - bx},{y - by}"
        if fire:
            self.on_takeover()

    def _follow(self, spot: tuple[int, int]) -> None:
        now = time.monotonic()
        if max(abs(a - b) for a, b in zip(spot, self._still)) > TREMBLE:
            self._still, self._stirred = spot, now
        elif spot != self._seen_at:
            self._trembled = now

    def let_go(self) -> float:
        """Seconds since they last did something. A mouse that trembles where it lies is nobody, though Windows calls it input.
        Whoever reads with the wheel or clicks in one place is somebody, though the pointer hardly moves then."""
        idle, now = win32.idle_seconds(), time.monotonic()
        steady = now - max(self._stirred, self.last_key, self._used)
        return max(idle, steady) if steady > STEADY and now - self._trembled < STEADY else idle

    def _by_hand(self, x: int, y: int) -> bool:
        """Windows knows when there was input. If the last was our own or long ago, a program has moved the pointer, as some do to a button.
        While we type, though, the last is always our own. Keys don't move the pointer, and a program puts it somewhere in one go: if it goes on, it's a hand."""
        idle = win32.idle_seconds()
        if idle >= UNMOVED:
            return False
        return time.monotonic() - idle > win32.sent_last + 0.03 or bool(self._strange) and max(abs(x - self._strange[1]), abs(y - self._strange[2])) > TREMBLE

    def _goes_on(self, x: int, y: int) -> bool:
        """At the PC itself any movement is a hand. Over a remote connection, the pointer is sometimes put somewhere in one
        jump, as when their window comes to the front. A hand goes on moving, which the very next look shows."""
        if not win32.at_a_distance():
            return True
        now = time.monotonic()
        if self._jump is None:
            self._jump = now, x, y
            return False
        since, jx, jy = self._jump
        if max(abs(x - jx), abs(y - jy)) > 2:
            self._jump = None
            return True
        if now - since > LONE:
            bx, by = self._baseline
            self._saw(x - bx, y - by, "a single jump, not a hand")
            self._baseline = self._theirs = x, y
            self._jump = None
        return False

    def pulled_away(self) -> bool:
        """Asked while a line is being drawn, when our own movements would hide theirs: is a hand pulling the pointer off it?"""
        if not self.active or not win32.trail:
            return False
        (x, y), (_, px, py) = win32.cursor(), win32.trail[-1]
        off = max(abs(x - px), abs(y - py))
        self._pulled = self._pulled + off if off > 2 and not (off > MOVE_LIMIT and self._only_put_back(x, y)) else 0
        if self._pulled <= PUSH:
            return False
        self._pulled, self.active, self._theirs = 0, False, (x, y)
        self._saw(x - px, y - py, "paused, while drawing")
        self.reason = f"mouse moved {x - px},{y - py}"
        self._touched()
        self.on_takeover()
        return True

    def _saw(self, dx: int, dy: int, what: str) -> None:
        """Only sizes and times, so that a list the person passes on can tell a hand from the connection."""
        (x, y), now = win32.cursor(), time.monotonic()
        near = min(((max(abs(x - a), abs(y - b)), now - t) for t, a, b in list(win32.trail)), default=None)
        self.seen.append(f"{time.strftime('%H:%M:%S')} moved {dx},{dy}: {what}" + (f"; {near[0]} pixels from where Flugs had put it {near[1]:.1f} s before" if near else "")
                         + ("; no input came with it" if win32.idle_seconds() + 0.05 >= now - win32.sent_last else ""))

    def _only_put_back(self, x: int, y: int) -> bool:
        """Through a remote connection the mouse tells its place rather than its movement, and late. So a hand that merely
        rests on it brings the pointer back to where it was before we moved it, or to one of the places we put it since.
        That isn't taking over: a real movement goes on."""
        since = time.monotonic() - LATE
        near = lambda a, b: abs(x - a) <= MOVE_LIMIT and abs(y - b) <= MOVE_LIMIT  # noqa: E731
        return (near(*self._theirs) or any(near(a, b) for t, a, b in list(win32.trail) if t > since)) and win32.at_a_distance()

    def _on_key(self, code, wparam, lparam):
        if code == 0 and wparam in (0x100, 0x104):
            info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if not info.flags & 0x10:
                self._real_key(info.vkCode)
        return u.CallNextHookEx(None, code, wparam, lparam)

    last_key = 0.0  # when the person last pressed a key; never which one
    last_touch = time.monotonic()  # or used the mouse

    def _touched(self) -> None:
        self.last_touch = time.monotonic()

    def _real_key(self, vk: int) -> None:
        now = self.last_key = self.last_touch = time.monotonic()
        if vk == VK_ESC:
            if now - self._last_esc < 1.0:
                self._last_esc = 0.0
                self._later(self.on_stop)
                return
            self._last_esc = now
        if win32.is_own(win32.user32.GetForegroundWindow()):  # the bar, a question or Settings: the keyboard stays there until they have finished
            if vk not in MODIFIERS:
                self.writing(vk not in (VK_ESC, ENTER))
        elif self.active:
            self.active = False
            self.reason = "key pressed"
            self._later(self.on_takeover)

    @staticmethod
    def _later(fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _buttons(self) -> None:
        """Windows sends a copy of what the mouse does, on a thread of its own: unlike a hook, that can't hold up the pointer or a click.
        Without it, or where it stays silent, everything goes by the movements and by what Windows calls input."""
        try:
            target = _raw.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)  # it only gets messages, and is never seen
            if not target or not _raw.RegisterRawInputDevices(ctypes.byref(RAWINPUTDEVICE(1, 2, 0x100, target)), 1, ctypes.sizeof(RAWINPUTDEVICE)):
                return
        except (OSError, AttributeError):
            return
        msg, report = w.MSG(), ctypes.create_string_buffer(128)
        while _raw.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x00FF:
                size = w.UINT(len(report))
                got = _raw.GetRawInputData(msg.lParam, 0x10000003, report, ctypes.byref(size), HEADER)
                if 0 < got <= len(report) and pressed_or_turned(report.raw[:got]):
                    self._used = time.monotonic()
            _raw.DispatchMessageW(ctypes.byref(msg))  # Windows clears it away there

    def _messages(self) -> None:
        threading.Thread(target=self._buttons, daemon=True, name="buttons").start()
        self._proc = HOOKPROC(self._on_key)  # keep a reference or Windows calls freed memory
        hook = u.SetWindowsHookExW(13, self._proc, None, 0)
        self.hook_ok = bool(hook)
        # Ctrl+Space is used inside Excel and code editors, so it is only taken when chosen.
        usual = [h for h in HOTKEYS if h[0] != "Ctrl+Space"]
        order = [h for h in HOTKEYS if h[0] == self.preferred] + usual
        self.hotkey = next((name for name, mods, vk in order
                            if u.RegisterHotKey(None, HOTKEY_ID, mods | 0x4000, vk)), "")
        self.ready.set()
        u.SetTimer(None, 0, RENEW, None)
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            with trouble.kept():
                if msg.message == 0x0312:
                    self.writing(False)
                    self.on_hotkey()
                elif msg.message == 0x0113 and (new := u.SetWindowsHookExW(13, self._proc, None, 0)):
                    # Windows drops a hook that answered late a few times, as on a busy PC, and tells nobody. Esc would stay dead.
                    if hook:
                        u.UnhookWindowsHookEx(hook)
                    hook, self.hook_ok = new, True


class _Injecting:
    def __init__(self, owner: Takeover) -> None:
        self.o = owner

    def __enter__(self):
        self.o._lock.acquire()

    def __exit__(self, *exc):
        time.sleep(0.005)
        self.o._baseline, self.o._jump = win32.cursor(), None  # a jump from before has nothing to do with the next one
        self.o._lock.release()
