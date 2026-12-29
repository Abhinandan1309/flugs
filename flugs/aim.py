"""How well a model aims at places in a picture, measured for each screen size.

A model says where something is in thousandths of the picture. On one size that can be right to the pixel, and on another
every place comes out a third too far to the right, because its server prepares the picture in its own way. So the aim is
measured with pictures of exactly the size of the screens in use, and put right with a line for each direction.
A line can fit by chance, or to a bad moment of the server. So it has to prove itself on places it wasn't made from, it is
measured again from time to time, and it is dropped when the real clicks speak against it.
"""
from __future__ import annotations

import base64
import io
import statistics as st
import time

from PIL import Image, ImageDraw

from . import models

SPOTS = [(500, 300), (90, 820), (880, 130), (250, 480), (760, 560), (60, 110), (930, 880), (420, 700), (640, 420)]  # thousandths
PROOF = [(330, 210), (180, 640), (820, 390), (570, 840), (700, 230)]  # the line is made without these
STEADY = 9  # thousandths off that count as good aim, which nothing should be done to
BETTER = 0.6  # a correction has to leave less than this of what was wrong
AGAIN, LATER, TRIES = 7 * 86400, 3600, 3  # seconds until it is measured again: a proven aim, one that wasn't even, and how often the latter
LARGE = 1680


def key(size: tuple[int, int]) -> str:
    return f"{size[0]}x{size[1]}"


def picture(size: tuple[int, int], sent: tuple[int, int], x: int, y: int) -> str:
    """A screen with a plain window on it and one red button, sent the way real screens are."""
    w, h = size
    image = Image.new("RGB", size, "#5d7f93")
    draw = ImageDraw.Draw(image)
    draw.rectangle((w * .03, h * .04, w * .97, h * .95), fill="#eef0f2")
    draw.rectangle((w * .03, h * .04, w * .97, h * .04 + 30), fill="#2b579a")
    for row in range(int(h * .04) + 80, int(h * .94), 56):
        draw.line((w * .06, row, w * .94, row), fill="#d5d9dd", width=1)
    draw.rectangle((0, h - 40, w, h), fill="#20262b")
    px, py = x * w / 1000, y * h / 1000
    draw.rectangle((px - 30, py - 12, px + 30, py + 12), fill="#d02020")
    if sent != size:
        image = image.resize(sent, Image.Resampling.BILINEAR, reducing_gap=2.0)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def line(said: list[float], true: list[float]) -> tuple[float, float, float]:
    """The line that turns what it said into where it was, and how far a typical spot lies from it.
    From the middle of all pairs, so that a few wild misses don't tilt it."""
    slopes = [(true[j] - true[i]) / (said[j] - said[i]) for i in range(len(said)) for j in range(i) if abs(said[j] - said[i]) > 60]
    a = st.median(slopes) if slopes else 1.0
    b = st.median(t - a * s for s, t in zip(said, true))
    return float(a), float(b), float(st.median(abs(a * s + b - t) for s, t in zip(said, true)))


def _off(said, true, x=(1.0, 0.0), y=(1.0, 0.0)) -> list[float]:
    """How far each click was from its button, with the places put right that way."""
    return [max(abs(x[0] * s[0] + x[1] - t[0]), abs(y[0] * s[1] + y[1] - t[1])) for s, t in zip(said, true)]


def measure(click_at, size: tuple[int, int], width: int = LARGE) -> dict | None:
    """`click_at(url, sent)` gives where the model clicked, in thousandths, or None. The answer says which picture size to send
    for a screen of this size, and how to put its places right. None if it doesn't click on pictures often enough to tell."""
    own = models.picture_size(*size, width)
    large = models.picture_size(LARGE, round(LARGE * size[1] / size[0]), LARGE)

    def ask(spots, sent):
        got = [(at, spot) for spot in spots if (at := click_at(picture(size, sent, *spot), sent))]
        return [a for a, _ in got], [t for _, t in got]
    best = None
    for sent in dict.fromkeys((own, large)):  # places that are off often mean that the server resizes the picture. Another size may spare it that
        said, true = ask(SPOTS, sent)
        if len(said) < 6:
            continue
        (ax, bx, _), (ay, by, _) = (line([s[i] for s in said], [t[i] for t in true]) for i in (0, 1))
        said, true = ask(PROOF, sent)
        if len(said) < 4:
            continue
        plain, turned = _off(said, true), _off(said, true, (ax, bx), (ay, by))
        off, mended = st.median(plain), st.median(turned)
        helps = off > STEADY and mended <= BETTER * off and sum(b < a for a, b in zip(plain, turned)) >= len(said) - 1
        found = {"sent": list(sent), "x": [round(ax, 4), round(bx, 1)] if helps else [1.0, 0.0], "y": [round(ay, 4), round(by, 1)] if helps else [1.0, 0.0],
                 "off": round(mended if helps else off, 1), "proof": [round(off, 1), round(mended, 1)], "on": int(time.time()), "tries": 1}
        if best is None or found["off"] + 4 * helps < best[0]:
            best = found["off"] + 4 * helps, found
        if off <= STEADY:
            break
    return best and best[1]


def due(aim: object, now: float | None = None) -> bool:
    """Is it time to measure? Never done, done by an older version without the proof, long ago, or in a moment when it came out uneven."""
    if not isinstance(aim, dict) or not isinstance(aim.get("proof"), list) or not isinstance(aim.get("on"), (int, float)):
        return True
    age = (time.time() if now is None else now) - aim["on"]
    return age < -86400 or age > AGAIN or aim.get("off", 99) > 2 * STEADY and aim.get("tries", 1) < TRIES and age > LATER


def turns(aim: dict) -> bool:
    """Does it change places at all?"""
    return list(aim["x"]) != [1.0, 0.0] or list(aim["y"]) != [1.0, 0.0]


def without(aim: dict) -> dict:
    """The same picture size, but places are taken as the model gives them."""
    return {**aim, "x": [1.0, 0.0], "y": [1.0, 0.0], "off": aim["proof"][0], "tries": TRIES, "on": int(time.time())}


def told(aim: dict) -> str:
    """The measurement in words, for the check."""
    sent = f"picture {aim['sent'][0]} x {aim['sent'][1]}"
    if not usable(aim):
        return f"its aim is uneven, by about {aim['off'] / 10:.1f}% of the screen, and can't be put right, so clicks by picture may miss. Clicks by button name aren't affected ({sent})"
    was, left = aim["proof"]
    return (f"it aimed about {was / 10:.1f}% of the screen off, which is now put right" if turns(aim) else "it aims well") + \
        f" (what is left: about {aim['off'] / 10:.1f}%, {sent})"


def usable(aim: object) -> bool:
    """Is a saved measurement whole and proven? A line through wild misses would only do harm."""
    try:
        (ax, bx), (ay, by), (w, h) = aim["x"], aim["y"], aim["sent"]
        return isinstance(aim["proof"], list) and 0.5 < ax < 2 and 0.5 < ay < 2 and abs(bx) < 400 and abs(by) < 400 and w > 0 and h > 0 and aim["off"] <= 40
    except (KeyError, TypeError, ValueError):
        return False


def right(action: dict, aim: dict) -> dict:
    """The same action with its places where they really are."""
    (ax, bx), (ay, by) = aim["x"], aim["y"]
    within = lambda v: round(max(0.0, min(1000.0, v)), 2)  # noqa: E731
    return models.moved(action, lambda x: within(ax * x + bx), lambda y: within(ay * y + by))


def as_seen(x: float, y: float, aim: dict) -> tuple[float, float]:
    """A true place, put the way this model sees places, so that the list of controls and its picture agree."""
    (ax, bx), (ay, by) = aim["x"], aim["y"]
    return (x - bx) / ax, (y - by) / ay


class Watch:
    """Whether the real clicks agree with a correction. A click by picture is meant for something, and most buttons are listed with
    their exact place. So if the places as the model gave them hit buttons again and again, and the corrected ones the gaps beside
    them, the correction is wrong."""

    def __init__(self) -> None:
        self.helps = self.harms = 0

    def saw(self, said: tuple[float, float], turned: tuple[float, float], boxes: list[tuple[float, float, float, float]]) -> bool:
        """All in thousandths of the picture. True once it is clear that the correction does harm."""
        inside = lambda p: any(l <= p[0] < r and t <= p[1] < b for l, t, r, b in boxes)  # noqa: E731
        with_, plain = inside(turned), inside(said)
        self.helps += with_ and not plain
        self.harms += plain and not with_
        return self.harms >= 4 and self.harms >= 3 * self.helps
