"""Watches the main screen continuously and always has the newest frame ready."""
from __future__ import annotations

import base64
import io
import threading
import time
from collections import deque

import numpy as np
from PIL import Image

from . import eye, win32
from .models import picture_size

FPS = 25
REACT, QUIET = 0.2, 0.12  # measured: shorter waits sometimes returned a stale view
PIXEL_DELTA = 12        # brightness change that counts as a changed pixel
CHANGED_SHARE = 0.0008  # share of changed pixels that counts as a changed screen
TILE = 16               # side of the squares used to spot videos and animations, in sampled pixels
BUSY = 0.45             # a square that keeps changing this often is something playing, not a result


def shrink(raw, size: tuple[int, int]) -> np.ndarray:
    """Every second pixel of the green channel: enough to see change, and nearly free."""
    width, height = size
    return np.frombuffer(raw, np.uint8).reshape(height, width, 4)[::2, ::2, 1].copy()


def difference(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.maximum(a, b) - np.minimum(a, b) > PIXEL_DELTA


STIR_GAP = 0.3  # seconds; a cursor blinks more slowly than this
RESTED = 8  # captures without movement before something that always moved counts as stopped
LEARN = 0.07  # about 9 changed captures in a row, a third of a second, make a spot count as always moving


TASKBAR = 48  # pixels at the bottom of the screen
SPECK, LASTS = 8, 0.6  # sampled pixels that make a small change, and seconds it must stay. A text cursor blinks off sooner


class Motion:
    """Tells a real change from something that never stops moving, such as a video."""

    def __init__(self) -> None:
        self.last: np.ndarray | None = None
        self.rate: np.ndarray | None = None
        self.still = 0  # captures since anything that is always moving last moved
        self.stirs = False  # did anything at all move in the newest capture, however small?
        self.where: np.ndarray | None = None  # how much of each square was news in the newest change. None for all of the screen

    def changed(self, small: np.ndarray) -> bool:
        before, self.last = self.last, small
        self.stirs, self.where = False, None
        if before is None or before.shape != small.shape:
            self.rate = None
            return True
        diff = None if np.array_equal(before, small) else difference(before, small)  # most captures are the same, which is quickly told
        self.stirs = diff is not None and int(diff.sum()) > 3  # a text cursor is smaller
        if self.rate is None:
            h, w = small.shape
            self.rate = np.zeros((h // TILE + 1, w // TILE + 1))
        moving = self.rate >= BUSY
        if diff is None or not diff.any():
            self.rate *= 1 - LEARN
            return self._stopped(moving, None)
        ys, xs = np.nonzero(diff)
        counts = np.zeros(self.rate.shape)
        np.add.at(counts, (ys // TILE, xs // TILE), 1)
        busy = np.pad(moving, 1)  # and right beside it, where a video's edge comes and goes
        busy = (busy[1:-1, 1:-1] | busy[:-2, 1:-1] | busy[2:, 1:-1] | busy[1:-1, :-2] | busy[1:-1, 2:]
                | busy[:-2, :-2] | busy[:-2, 2:] | busy[2:, :-2] | busy[2:, 2:])
        calm = counts[~busy].sum()
        self.rate = self.rate * (1 - LEARN) + LEARN * (counts > 2)
        if calm > CHANGED_SHARE * small.size:
            self.where = np.where(busy, 0, counts)
            return True
        return self._stopped(moving, counts)

    def quiet(self) -> np.ndarray | None:
        """Where nothing has been moving lately, for every pixel of `last`."""
        if self.rate is None or self.last is None:
            return None
        return ~self._where(LEARN * 2.5)

    def playing(self) -> np.ndarray | None:
        """Where something never stops moving, such as a video, for every pixel of `last`."""
        return self._where(BUSY) if self.rate is not None and self.last is not None else None

    def _where(self, rate: float) -> np.ndarray:
        lively = np.pad(self.rate >= rate, 1)
        lively = np.logical_or.reduce([np.roll(lively, (y, x), (0, 1)) for y in (-1, 0, 1) for x in (-1, 0, 1)])[1:-1, 1:-1]
        h, w = self.last.shape
        return np.repeat(np.repeat(lively, TILE, 0), TILE, 1)[:h, :w]

    def _stopped(self, moving: np.ndarray, counts: np.ndarray | None) -> bool:
        """A loading spinner or a video that has come to rest is news: what it was hiding is probably there now."""
        if self.still == 0 and not moving.any():
            return False
        if counts is not None and counts[moving].any():
            self.still = 1
            return False
        self.still += 1
        if self.still <= RESTED:
            return False
        self.where = np.where(moving, float(self.last.size), 0) if moving.any() else None  # however small it is
        self.still, self.rate[:] = 0, 0
        return True


class ScreenWatcher:
    """Keeps the newest picture of the screen that the front window is on."""

    def __init__(self, fps: int = FPS) -> None:
        self.fps = fps
        self.follow = win32.foreground  # gives the window whose screen matters
        self._cond = threading.Condition()
        self._shot = None  # the newest capture, turned into a picture only when needed
        self._starting = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None
        self.origin = (0, 0)
        self.size = (0, 0)
        self.version = 0
        self.small: np.ndarray | None = None  # the newest capture, for noticing small changes
        self.taken = 0.0  # when that one was begun
        self._motion: Motion | None = None
        self._news: deque = deque(maxlen=100)  # the newest versions, and where on the screen each of them differed from the one before
        self.captures = 0
        self.last_change = 0.0
        self.began = 0.0  # when the newest capture was started
        self.stir_began = self.stirred = 0.0  # the newest stretch in which something kept moving

    def start(self) -> None:
        with self._starting:
            if self._thread and self._thread.is_alive():
                return
            self._shot, self.error, self.began = None, None, 0.0
            self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True, name="screen")
            self._thread.start()

    def stop(self) -> None:
        with self._starting:
            self._stop.set()
            if self._thread:
                self._thread.join(1)
            self._stop = threading.Event()
            self._thread = None
            self._shot = None

    def _run(self, stop: threading.Event) -> None:
        motion, before, failed = Motion(), None, 0
        while not stop.is_set():
            try:
                shown = win32.on_show()
                with eye.camera() as grabber:  # opened afresh after a failure, because the screens may have changed
                    while not stop.is_set() and shown == win32.on_show():
                        started = time.monotonic()
                        box = win32.monitor_of(self.follow() or 0).box
                        shot = grabber.grab({"left": box[0], "top": box[1], "width": box[2] - box[0], "height": box[3] - box[1]})
                        if box != before:
                            motion, before = Motion(), box  # another screen is news, however alike it looks
                        moved = motion.changed(shrink(shot.raw, shot.size))
                        failed = 0
                        self.small, self._motion, self.taken = motion.last, motion, started
                        self._keep(shot, box, moved, started, motion.stirs, motion.where)
                        stop.wait(max(0.002, 1 / self.fps - (time.monotonic() - started)))
            except Exception as exc:  # locked screen, display change. Opening and closing the camera can fail then too, and this thread has to go on
                failed += 1
                if failed > 1:  # one bad capture happens now and then, and the next is fine
                    with self._cond:
                        self.error = f"{type(exc).__name__}: {exc}"
                        self._cond.notify_all()
                stop.wait(0.05 if failed < 4 else 0.5)

    def _keep(self, shot, box: tuple[int, int, int, int], moved: bool, started: float, stirs: bool = False,
              where: np.ndarray | None = None) -> None:
        with self._cond:
            if stirs:
                now = time.monotonic()
                if now - self.stirred > STIR_GAP:
                    self.stir_began = now
                self.stirred = now
            self.error = None
            self.origin, self.size = box[:2], shot.size
            self.captures += 1
            self.began = started
            if moved:
                self.version += 1
                self._news.append((self.version, where))
                self.last_change = time.monotonic()
            self._shot = shot, box
            self._cond.notify_all()

    def changed_in(self, boxes: list[tuple[int, int, int, int]], version: int) -> bool:
        """Has anything changed in these parts of the screen since that version of it? What counts as a change is the same as for all of it."""
        with self._cond:
            news, (left, top), size = [n for n in self._news if n[0] > version], self.origin, self.size
        if len(news) < self.version - version:
            return True  # too long ago to tell
        side, enough = TILE * 2, CHANGED_SHARE * (size[0] // 2) * (size[1] // 2)
        for _, where in news:
            if where is None:
                return True
            inside = np.zeros(where.shape, bool)
            for l, t, r, b in boxes:
                inside[max(0, t - top) // side:max(0, -(-(b - top) // side)), max(0, l - left) // side:max(0, -(-(r - left) // side))] = True
            if where[inside].sum() > enough:
                return True
        return False

    def loading(self, since: float) -> bool:
        """Has something started to move after `since`, such as a loading spinner, and is it still going?

        A video that was already playing doesn't count, and nor does a blinking cursor. The button lighting up
        under the pointer can run straight into the spinner, so movement may start just before `since`."""
        with self._cond:
            now = time.monotonic()
            return self.stir_began > since - 0.6 and now - self.stirred <= STIR_GAP and self.stirred - self.stir_began > 0.3

    def _is_settled(self, since: float, timeout: float) -> bool:
        now = time.monotonic()
        if now - since >= timeout:
            return True
        moved = self.last_change > since
        return self.began > since and (now - self.last_change >= QUIET if moved else now - since >= REACT)

    def settled(self, since: float, timeout: float = 1.5) -> bool:
        """Has the action at `since` finished showing on screen?

        Apps get REACT seconds to start changing. Once they do, the screen must hold still for QUIET.
        """
        with self._cond:
            return self._is_settled(since, timeout)

    def first_look(self, since: float, still: float = 0.045, timeout: float = 0.5) -> None:
        """Wait only for a capture that began after `since` and isn't in the middle of a change, however long after `since` that comes."""
        with self._cond:
            begun = time.monotonic()
            while (now := time.monotonic()) - begun < timeout:
                if self.began > since and (self.last_change <= since or now - self.last_change >= still):
                    return
                self._cond.wait(0.01)

    def playing(self) -> np.ndarray | None:
        motion = self._motion
        return motion.playing() if motion else None

    def since(self, when: float, timeout: float = 0.08) -> np.ndarray | None:
        """The newest capture, once there is one from after that moment. None if none comes in time."""
        end = time.monotonic() + timeout
        while self.taken <= when:
            if time.monotonic() > end:
                return None
            time.sleep(0.004)
        return self.small

    def specks(self, before: np.ndarray | None) -> int:
        """How much differs from an earlier capture, leaving out videos and the taskbar with its clock."""
        now, motion = self.small, self._motion
        if before is None or now is None or motion is None or before.shape != now.shape:
            return 0
        differs, quiet = difference(before, now), motion.quiet()
        if quiet is not None and quiet.shape == differs.shape:
            differs &= quiet
        return int(differs[:-(TASKBAR // 2)].sum())

    def wait(self, seconds: float) -> None:
        """Sleep until the next capture, or `seconds` at most."""
        with self._cond:
            self._cond.wait(seconds)

    def light(self, box: tuple[int, int, int, int]) -> float | None:
        """How light the screen is there, from 0 to 1. From the newest picture, or from a small one of its own when
        nothing is being watched, as between two tasks, or another screen is."""
        shot = self._shot
        (left, top, right, bottom), picture = box, None
        if shot:
            at, (w, h) = shot[1], shot[0].size
            l, t, r, b = max(0, left - at[0]), max(0, top - at[1]), min(w, right - at[0]), min(h, bottom - at[1])
            if r - l >= 4 and b - t >= 4:
                picture = np.frombuffer(shot[0].raw, np.uint8).reshape(h, w, 4)[t:b, l:r]
        if picture is None:
            x, y = (left + right) // 2, (top + bottom) // 2
            whole = next((m.box for m in win32.monitors() if m.box[0] <= x < m.box[2] and m.box[1] <= y < m.box[3]), None)
            if not whole:
                return None
            l, t, r, b = max(left, whole[0]), max(top, whole[1]), min(right, whole[2]), min(bottom, whole[3])
            if r - l < 4 or b - t < 4:
                return None
            try:
                with eye.camera() as camera:
                    got = camera.grab({"left": l, "top": t, "width": r - l, "height": b - t})
            except Exception:  # a locked screen, a display that has just gone
                return None
            picture = np.frombuffer(got.raw, np.uint8).reshape(b - t, r - l, 4)
        return float(picture[::4, ::4, :3].mean()) / 255

    def latest(self, timeout: float = 3.0) -> tuple[Image.Image, int]:
        """The newest picture, and the version of the screen it shows."""
        end = time.monotonic() + timeout
        with self._cond:
            while (self._shot is None or self.error) and time.monotonic() < end:  # a screen that is just being plugged in is back in a moment
                self._cond.wait(0.1)
            if self._shot is None or self.error:
                raise RuntimeError(f"Could not capture the screen ({self.error or 'timed out'})")
            (shot, _), version = self._shot, self.version
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"), version

    def of(self, box: tuple[int, int, int, int], timeout: float = 0.5) -> bool:
        """Wait until the newest picture shows this screen. False if it doesn't come."""
        end = time.monotonic() + timeout
        with self._cond:
            while self._shot is not None and self._shot[1] != box:
                if (left := end - time.monotonic()) <= 0:
                    return False
                self._cond.wait(left)
        return True


def thumbnail(frame: Image.Image, box: tuple[int, int, int, int]) -> np.ndarray | None:
    """A window as 48 x 32 grey dots. Leaves out the taskbar, where the clock alone would count as a change."""
    left, top, right, bottom = max(box[0], 0), max(box[1], 0), min(box[2], frame.width), min(box[3], frame.height)
    if right - left < 48 or bottom - top < 32:
        return None
    return np.asarray(frame.resize((48, 32), Image.Resampling.BOX, (left, top, right, bottom), reducing_gap=1.5).convert("L"))


def to_data_url(frame: Image.Image, width: int, size: tuple[int, int] | None = None) -> str:
    size = size or picture_size(frame.width, frame.height, width)
    if frame.size != size:
        frame = frame.resize(size, Image.Resampling.BILINEAR, reducing_gap=2.0)
    buf = io.BytesIO()
    frame.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
