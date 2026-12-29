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

from . import win32

MOVE_LIMIT = 12
VK_ESC = 0x1B
HOTKEY_ID = 1
# Tried in order, because another program may already own one. 1 = Alt, 2 = Ctrl, 4 = Shift.
HOTKEYS = (("Ctrl+Alt+Space", 1 | 2, 0x20), ("Ctrl+Shift+Space", 2 | 4, 0x20), ("Ctrl+Alt+D", 1 | 2, 0x44),
           ("Ctrl+Space", 2, 0x20))
LATE = 2.0  # seconds after which a place we put the pointer can't come back any more
LONE = 0.12  # seconds in which a hand that moves the mouse over a remote connection is seen to go on
PUSH = 24  # pixels by which a hand has to pull the pointer off a line that is being drawn
GRACE = 0.4  # after starting, let the hand that pressed the button come to rest


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
u = win32.user32
u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, w.HINSTANCE, w.DWORD]
u.SetWindowsHookExW.restype = w.HHOOK
u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
u.CallNextHookEx.restype = LRESULT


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
            fire = False
            with self._lock:
                spot = win32.cursor()
                if spot != self._seen_at and spot != self._baseline:  # the agent sets the baseline each time it moves the mouse itself
                    self._touched()
                    if not self.active:
                        self._theirs = spot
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
                    fire = fire and self._goes_on(x, y)
                    if fire:
                        self._saw(x - bx, y - by, "paused")
                        self._theirs = x, y
                        self.active = False
                        self.reason = f"mouse moved {x - bx},{y - by}"
            if fire:
                self.on_takeover()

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
        if self.active and not win32.is_own(win32.foreground()):
            self.active = False
            self.reason = "key pressed"
            self._later(self.on_takeover)

    @staticmethod
    def _later(fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _messages(self) -> None:
        self._proc = HOOKPROC(self._on_key)  # keep a reference or Windows calls freed memory
        self.hook_ok = bool(u.SetWindowsHookExW(13, self._proc, None, 0))
        # Ctrl+Space is used inside Excel and code editors, so it is only taken when chosen.
        usual = [h for h in HOTKEYS if h[0] != "Ctrl+Space"]
        order = [h for h in HOTKEYS if h[0] == self.preferred] + usual
        self.hotkey = next((name for name, mods, vk in order
                            if u.RegisterHotKey(None, HOTKEY_ID, mods | 0x4000, vk)), "")
        self.ready.set()
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:
                self.on_hotkey()


class _Injecting:
    def __init__(self, owner: Takeover) -> None:
        self.o = owner

    def __enter__(self):
        self.o._lock.acquire()

    def __exit__(self, *exc):
        time.sleep(0.005)
        self.o._baseline = win32.cursor()
        self.o._lock.release()
