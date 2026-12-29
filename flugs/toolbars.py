"""Rows and columns of icon buttons that a program draws itself, without telling Windows about them.

Many drawing and special tools do this. Nothing here knows any particular program: a toolbar is simply several small
things of about the same size, the same distance apart, in a line. What each of them does is read from the hint that
comes up when the pointer rests on it.
"""
from __future__ import annotations

import base64
import io
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

THIN, SMALLEST, LARGEST = 2, 7, 56  # pixels: the thinnest icon is three dots, and one side at least is longer
ENOUGH = 4  # so many in a line make a toolbar
PATIENCE = 0.15  # seconds after which a very large or very full screen is not gone through once more


def _parts(marked: np.ndarray) -> list[tuple[int, int, int, int]]:
    """The connected areas of a black and white picture, as (left, top, right, bottom)."""
    flat = np.diff(np.pad(marked.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    rows, starts = np.nonzero(flat == 1)
    ends = np.nonzero(flat == -1)[1]
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = i = parent[parent[i]]
        return i
    rows, starts, ends = rows.tolist(), starts.tolist(), ends.tolist()
    above, here, now = 0, 0, -1
    for i, y in enumerate(rows):
        if y != now:
            above, here = (here if y == now + 1 else i), i
            now, j = y, above
        while j < here and ends[j] <= starts[i]:
            j += 1
        k = j
        while k < here and starts[k] < ends[i]:
            a, b = root(i), root(k)
            if a != b:
                parent[max(a, b)] = min(a, b)
            k += 1
    boxes: dict[int, list[int]] = {}
    for i, y in enumerate(rows):
        b = boxes.setdefault(root(i), [starts[i], y, ends[i], y + 1])
        b[0], b[2], b[3] = min(b[0], starts[i]), max(b[2], ends[i]), y + 1
    return [tuple(b) for b in boxes.values()]


def _median(values: list[float]) -> float:
    """As numpy has it, but far quicker for the few values here."""
    values, half = sorted(values), len(values) // 2
    return float(values[half]) if len(values) % 2 else (values[half - 1] + values[half]) / 2


def _lines(boxes: list[tuple], along: int) -> list[list[tuple]]:
    """Those that stand in one row (along 0) or column (along 1), the same distance apart.
    A page of text has thousands of parts, so each is only compared with those in its own narrow band."""
    across, out = 1 - along, []
    left = sorted((((b[across] + b[across + 2]) / 2, (b[along] + b[along + 2]) / 2, b) for b in boxes), key=lambda x: x[0])
    used, end = set(), 0
    for i, (level, _, first) in enumerate(left):
        if first in used:
            continue
        end = max(end, i)
        while end < len(left) and left[end][0] - level <= 7:
            end += 1
        if end - i < ENOUGH:
            continue
        same = sorted((x for x in left[i:end] if x[2] not in used), key=lambda x: x[1])
        if len(same) < ENOUGH:
            continue
        run, reach = same[:1], 3.2 * max(20, _median([max(b[2] - b[0], b[3] - b[1]) for _, _, b in same]))
        for x in [*same[1:], None]:
            gap = x[1] - run[-1][1] if x else 1e9
            if x and gap < 6:
                continue
            if x and gap <= reach:
                run.append(x)
                continue
            if len(run) >= ENOUGH and _even([y[1] for y in run]):
                out.append([y[2] for y in run])
                used.update(y[2] for y in run)
            run = [x] if x else []
    return out


def _even(places: list[float], share: float = 0.6) -> bool:
    """Whether most steps are equally long. A line between two groups of tools makes one of them longer."""
    steps = [b - a for a, b in zip(places, places[1:])]
    usual = _median(steps)
    near = max(3.0, 0.12 * usual)
    return sum(abs(x - usual) <= near for x in steps) / len(steps) >= share


def find(frame: Image.Image, area: tuple[int, int, int, int]) -> list[list[tuple[tuple[int, int, int, int], str]]]:
    """The buttons of such toolbars within an area of the picture, each with where it is: “3rd of 9 in the column on the left”."""
    left, top, right, bottom = (max(0, area[0]), max(0, area[1]), min(frame.width, area[2]), min(frame.height, area[3]))
    if right - left < 60 or bottom - top < 60:
        return []
    grey = np.asarray(frame.crop((left, top, right, bottom)).convert("L"), dtype=np.int16)
    edge = np.zeros(grey.shape, bool)
    edge[:, 1:] |= np.abs(np.diff(grey, axis=1)) > 22
    edge[1:] |= np.abs(np.diff(grey, axis=0)) > 22
    h, w = edge.shape[0] // 2, edge.shape[1] // 2
    small = edge[:h * 2, :w * 2].reshape(h, 2, w, 2).any(axis=(1, 3))  # half the size is plenty
    found, out, begun = {}, [], time.monotonic()
    for reach in (2, 0, 5):  # parts of one icon lie close together, so they are joined: further apart in a large one, and not at all where buttons with a frame would touch
        boxes, parts = [], []
        for l, t, r, b in _parts(_joined(small, reach)):
            l, t, r, b = (l + reach) * 2, (t + reach) * 2, (r - reach) * 2, (b - reach) * 2
            parts.append((l, t, r, b))
            if min(r - l, b - t) >= THIN and SMALLEST <= max(r - l, b - t) <= LARGEST:
                boxes.append((l, t, r, b))
        for along in (1, 0):
            for line in _lines(boxes, along):
                sizes, thin = [max(b[2] - b[0], b[3] - b[1]) for b in line], [min(b[2] - b[0], b[3] - b[1]) for b in line]
                little = 8 if _even([(b[along] + b[along + 2]) / 2 for b in line], 0.8) else 13  # small ones only if they are placed very regularly
                if max(sizes) > 2.3 * float(np.median(sizes)) or np.median(sizes) < little or np.median(thin) < little - 2 or np.median(np.divide(sizes, thin)) > 1.7:
                    continue  # words
                gaps = [b[along] - a[along + 2] for a, b in zip(line, line[1:])]
                if min(gaps) < 0.2 * float(np.median(sizes)) and max(sizes) - min(sizes) > 3:
                    continue  # only buttons with a frame stand that close, and those are all of one size
                if any(_over(b, o) for b in line for o in found) or sum(_in_text(b, parts, along) for b in line) * 2 > len(line):
                    continue
                where = ("column" if along else "row") + _side(line, along, w * 2, h * 2)
                full = int(np.median(sizes)) // 2  # all of them are as large as most, so that a small sign can be hit and seen well
                line = [(min(b[0], x - full), min(b[1], y - full), max(b[2], x + full), max(b[3], y + full)) for b in line for x, y in [((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)]]
                found |= dict.fromkeys(line)
                out.append([((l + left, t + top, r + left, b + top), f"{_nth(n)} of {len(line)} in the {where}") for n, (l, t, r, b) in enumerate(line, 1)])
        if out or time.monotonic() - begun > PATIENCE:
            break
    return out


def faces(frame: Image.Image, line: list) -> list[np.ndarray]:
    """What each button of a toolbar looks like, small."""
    return [np.asarray(frame.crop(box).convert("L").resize((12, 12)), dtype=np.int16) for box, _ in line]


def steady(old: list[tuple[list, list]], new: list, frame: Image.Image) -> list:
    """The toolbars that are there now. Choosing a tool or resting on it gives it another background, and then fewer of the
    buttons are found, or others. As long as most of them still look as before, it is the same toolbar with the same buttons."""
    here = []
    for line, looked in old:
        same = sum(float(np.abs(a - b).mean()) < 10 for a, b in zip(looked, faces(frame, line)))
        if same * 10 >= len(line) * 6:
            here.append(line)
    out = []
    for line in sorted([*here, *new], key=len, reverse=True):  # the fullest count of the same buttons is the right one
        if not any(_over(a, b) for a, _ in line for other in out for b, _ in other):
            out.append(line)
    return out


def _joined(marked: np.ndarray, reach: int) -> np.ndarray:
    for way in (0, 1):
        one = marked.copy()
        for by in range(1, reach + 1):
            a, b = [slice(None)] * 2, [slice(None)] * 2
            a[way], b[way] = slice(by, None), slice(None, -by)
            one[tuple(a)] |= marked[tuple(b)]
            one[tuple(b)] |= marked[tuple(a)]
        marked = one
    return marked


def _in_text(b: tuple, parts: list[tuple], along: int) -> bool:
    """Whether it has something close by across the line, as a word has in the lines of a text."""
    across, near = 1 - along, 0.6 * max(b[2] - b[0], b[3] - b[1])
    return any(o is not b and o[along] < b[along + 2] and b[along] < o[along + 2] and 0 < max(o[across] - b[across + 2], b[across] - o[across + 2]) < near for o in parts)


def _over(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _nth(n: int) -> str:
    return f"{n}{'th' if 10 < n % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _side(line: list[tuple], along: int, width: int, height: int) -> str:
    at = sum(b[0] + b[2] for b in line) / 2 / len(line) / width if along else sum(b[1] + b[3] for b in line) / 2 / len(line) / height
    return (" on the left" if along else " at the top") if at < 0.25 else (" on the right" if along else " at the bottom") if at > 0.75 else " in the middle"


def hint_in(before: Image.Image, now: Image.Image, button: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """Where a hint has come up near a button, from the picture alone, for programs that draw their hints themselves."""
    l, t, r, b = button
    around = (max(0, l - 340), max(0, t - 110), min(now.width, r + 340), min(now.height, b + 110))
    if around[2] - around[0] < 20 or around[3] - around[1] < 20:
        return None
    one, two = (np.asarray(x.crop(around).convert("L"), dtype=np.int16) for x in (before, now))
    changed = np.abs(one - two) > 14
    changed[max(0, t - 8 - around[1]):b + 8 - around[1], max(0, l - 8 - around[0]):r + 8 - around[0]] = False  # the button itself lights up
    h, w = changed.shape[0] // 4, changed.shape[1] // 4
    if not h or not w:
        return None
    blocks = changed[:h * 4, :w * 4].reshape(h, 4, w, 4).any(axis=(1, 3))
    joined = blocks.copy()
    for by in (1, 2):
        joined[:, by:] |= blocks[:, :-by]
        joined[:, :-by] |= blocks[:, by:]
    parts = [(x0 * 4, y0 * 4, x1 * 4, y1 * 4) for x0, y0, x1, y1 in _parts(joined)]
    parts = [p for p in parts if p[2] - p[0] >= 20 and 10 <= p[3] - p[1] <= 120]
    if not parts:
        return None
    x0, y0, x1, y1 = max(parts, key=lambda p: (p[2] - p[0]) * (p[3] - p[1]))
    return around[0] + x0 - 4, around[1] + y0 - 4, min(now.width, around[0] + x1 + 4), min(now.height, around[1] + y1 + 4)


def sheet(rows: list[tuple[int, Image.Image, Image.Image]]) -> str:
    """Each icon beside the hint that came up on it, under its number, for the model to read."""
    try:
        font = ImageFont.truetype("segoeuib.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    height, half = 46, 440
    page = Image.new("RGB", (half * 2, -(-len(rows) // 2) * height), (255, 255, 255))
    draw = ImageDraw.Draw(page)
    for i, (number, icon, hint) in enumerate(rows):
        x, y = i % 2 * half, i // 2 * height
        draw.text((x + 22, y + height // 2), str(number), (0, 0, 0), font, anchor="mm")
        for picture, at, room in ((icon, 46, 40), (hint, 96, half - 106)):
            scale = min(room / picture.width, (height - 6) / picture.height, 2.0)
            picture = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.Resampling.LANCZOS)
            page.paste(picture, (x + at, y + (height - picture.height) // 2))
        draw.rectangle((x, y, x + half - 1, y + height - 1), outline=(200, 200, 200))
    buf = io.BytesIO()
    page.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
