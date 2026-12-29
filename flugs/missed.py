"""Shows a model where its last click landed, when that changed nothing.

A place that was picked by eye and did nothing is usually a near miss, and the next try from the same picture is often the same
near miss. With a cross on the spot, a model can see which way it was off. Not every model gains from it, and one could take the
cross for something to click on. So check.py measures it on the model in use, and it is only done if that one hits clearly more.
"""
from __future__ import annotations

import base64
import io
import statistics as st

from PIL import Image, ImageDraw

SAID = ". The pink cross on the picture isn't part of the screen: it is where your click landed. See which way it is off"
PINK = (255, 0, 170)
DOTS = [(212, 341, 21, 0), (644, 188, -17, 12), (871, 603, 0, -24), (395, 742, -19, -9), (538, 466, 14, 20), (127, 869, 24, -8), (760, 92, -9, 23), (301, 555, 0, 19)]  # thousandths, and how far off the click before was
NEAR = 6  # thousandths from the middle of the dot that still hit it


def _open(url: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")


def _url(image: Image.Image) -> str:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def marked(url: str, x: float, y: float) -> str:
    """The picture with a cross at a place given in thousandths. Open in the middle, so that what is there can still be seen."""
    image = _open(url)
    draw = ImageDraw.Draw(image)
    px, py = x * image.width / 1000, y * image.height / 1000
    for wide, colour in ((5, "white"), (3, PINK)):
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            draw.line((px + 7 * dx, py + 7 * dy, px + 20 * dx, py + 20 * dy), fill=colour, width=wide)
    return _url(image)


def dot(x: int, y: int, size: tuple[int, int]) -> str:
    """A window with many small grey dots and a red one."""
    w, h = size
    image = Image.new("RGB", size, "#eef0f2")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, w, 34), fill="#2b579a")
    spot = lambda px, py, colour: draw.ellipse((px - 5, py - 5, px + 5, py + 5), fill=colour)  # noqa: E731
    cx, cy = x * w / 1000, y * h / 1000
    for i in range(-3, 4):
        for j in range(-2, 3):
            if i or j:
                spot(cx + 32 * i, cy + 26 * j, "#8a939c")
    spot(cx, cy, "#d02020")
    return _url(image)


def helps(click_at, size: tuple[int, int]) -> tuple[bool, int, int]:
    """`click_at(url, x, y, crossed)` gives where the model clicks after a miss at x, y. Is it better with the cross? With the hits of both ways."""
    hits, off = {False: 0, True: 0}, {False: [], True: []}
    for x, y, dx, dy in DOTS:
        plain = dot(x, y, size)
        for crossed in (False, True):
            at = click_at(marked(plain, x + dx, y + dy) if crossed else plain, x + dx, y + dy, crossed)
            far = max(abs(at[0] - x), abs(at[1] - y)) if at else 1000.0
            off[crossed].append(far)
            hits[crossed] += far <= NEAR
    return hits[True] >= hits[False] + 2 and st.median(off[True]) <= st.median(off[False]), hits[False], hits[True]
