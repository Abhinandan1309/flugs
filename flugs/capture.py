"""Screenshots and short screen recordings, ready to paste into a message or document.

They stay on this PC, in the user's own Pictures folder. Flugs's own windows are never in them.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from . import eye, win32

FOLDER = Path.home() / "Pictures" / "Flugs"  # not the one OneDrive may have put in its place, which goes to the internet
FPS, WIDEST, LONGEST = 8, 960, 20.0


def new_file(name: str, ending: str, folder: Path) -> Path:
    """A name that isn't taken, so that nothing is ever replaced."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = " ".join(re.sub(r"[^\w \-]+", " ", name).split())[:60] or time.strftime("Screen %Y-%m-%d %H.%M.%S")
    path, n = folder / f"{stem}.{ending}", 2
    while path.exists():
        path, n = folder / f"{stem} ({n}).{ending}", n + 1
    return path


def _grab(screen, box: tuple[int, int, int, int]) -> Image.Image:
    left, top, right, bottom = box
    shot = screen.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def picture(box: tuple[int, int, int, int], name: str = "", folder: Path | None = None) -> Path:
    with eye.camera() as screen:
        image = _grab(screen, box)
    return save(image, name, folder)


def save(image: Image.Image, name: str = "", folder: Path | None = None) -> Path:
    path = new_file(name, "png", folder or FOLDER)
    image.save(path)
    win32.to_clipboard(path, image)
    return path


def look(box: tuple[int, int, int, int]) -> Image.Image:
    with eye.camera() as screen:
        return _grab(screen, box)


def trimmed(image: Image.Image) -> Image.Image:
    """Without the empty page around what is in it."""
    a = np.asarray(image.convert("RGB")).astype(np.int16)
    drawn = np.abs(a - a[-1, -1]).max(axis=2) > 12
    down, across = np.flatnonzero(drawn.any(axis=1)), np.flatnonzero(drawn.any(axis=0))
    return image.crop((int(across[0]), int(down[0]), int(across[-1]) + 1, int(down[-1]) + 1)) if len(down) else image


def together(looks: list[tuple[Image.Image, int, int]], wide: int, high: int) -> tuple[Image.Image, int]:
    """One picture from several looks at something taller than the window. Each comes with the row it begins at, and the row
    that was in the middle of the window: a row is taken from where it was closest to the middle, because bars that stay
    on the screen lie over the edges. Also how many rows nobody saw."""
    middles, whole, best = np.array([m for *_, m in looks], np.float64), np.full((high, wide, 3), 255, np.uint8), np.full(high, -1)
    away = np.full(high, np.inf)
    for n, (im, top, _) in enumerate(looks):
        rows = np.arange(max(0, top), min(high, top + im.height))
        off = np.abs(rows - middles[n])
        closer = rows[off < away[rows]]
        away[closer] = np.abs(closer - middles[n])
        best[closer] = n
    for n, (im, top, _) in enumerate(looks):
        rows = np.flatnonzero(best == n)
        whole[rows] = np.asarray(im)[rows - top]
    seen = np.flatnonzero(best >= 0)
    if not len(seen):
        return Image.new("RGB", (wide, 1)), high
    return Image.fromarray(whole[seen[0]:seen[-1] + 1]), high - len(seen)


def recording(box: tuple[int, int, int, int], seconds: float, check: Callable[[], None], name: str = "",
              folder: Path | None = None) -> Path:
    """A moving picture (GIF), because that plays anywhere without extra software."""
    frames, times = [], []
    with eye.camera() as screen:
        begun = time.monotonic()
        while (now := time.monotonic() - begun) < min(seconds, LONGEST):
            check()
            image = _grab(screen, box)
            if image.width > WIDEST:
                image = image.resize((WIDEST, max(1, image.height * WIDEST // image.width)), Image.Resampling.BILINEAR)
            frames.append(image.quantize(128, Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))
            times.append(now)
            time.sleep(max(0.0, begun + len(frames) / FPS - time.monotonic()))
        times.append(time.monotonic() - begun)
    path = new_file(name, "gif", folder or FOLDER)
    frames[0].save(path, save_all=True, append_images=frames[1:], loop=0,
                   duration=[max(20, round((b - a) * 1000)) for a, b in zip(times, times[1:])])
    win32.to_clipboard(path)
    return path


def pixels(box: tuple[int, int, int, int]) -> np.ndarray:
    """What is on this part of the screen now, without our own windows."""
    left, top, right, bottom = box
    with eye.camera() as screen:
        shot = screen.grab({"left": left, "top": top, "width": max(1, right - left), "height": max(1, bottom - top)})
    return np.asarray(shot)[:, :, :3].copy()
