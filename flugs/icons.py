"""What does a button without a name do? Several clues, none of them tied to one program.

1. Other words the program gives to Windows: a tooltip text, or an internal id such as “btnSendMessage”.
2. What it looks like, compared with the icon fonts that come with Windows, two common open icon sets, and icons that
   had a name wherever they were seen on this PC.
3. What it did or what its tooltip said the last time, in the same program.
4. What it is beside.
Anything still unknown is shown to the model enlarged, with its number.

Icon outlines: Material Icons (Google, Apache 2.0) and Feather (Cole Bemis, MIT).
"""
from __future__ import annotations

import base64
import io
import json
import re
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FILE = Path(__file__).resolve().parent.parent / "icons.json"
SIDE = 20  # shapes are compared at this size
LINES, BLUR = 0.3, 1.0  # how much the lines count against the silhouette, and how much a small shift is forgiven
ALIKE, SAME, CLEAR = 0.80, 0.93, 0.04  # like a known icon, the very same one, and how far ahead of the next best meaning
SMALLEST, LARGEST = 9, 76  # pixels at which something counts as an icon

# Words that say what a control does. Only names made of these are kept from what is seen on the screen,
# so that no person's name or subject line ever is.
ACTIONS = set("""send submit reply forward attach attachment file files emoji sticker gif mic microphone voice record search find filter sort
menu more options settings close cancel dismiss back next previous forward up down left right add new create compose edit rename delete remove trash
bin save download upload print share copy paste cut undo redo refresh reload call phone video camera mute unmute volume play pause stop start home
help info notifications bell calendar bookmark favorite favourite star like heart pin unpin archive lock unlock link image photo picture insert
expand collapse maximize minimize fullscreen full screen zoom in out bold italic underline list table user account profile people message chat
comment log sign exit open folder show hide view details clear confirm ok apply message a the to of on off toggle button and""".split())
NOISE = set("btn button icon ico img image svg id ctl control cmd wrapper container inner outer root item lbl label ui main view default the".split())
# What the tools of drawing, editing and labelling programs are called, for the hints that come up on them.
TOOLS = ACTIONS | set("""tool tools draw drawing brush paint pen pencil eraser erase highlighter polygon polyline rectangle rect square box boxes bounding circle ellipse oval
line lines arrow point points keypoint keypoints marker lasso magic wand smart auto select selection pointer cursor move pan hand rotate flip mirror crop scale resize
measure ruler shape shapes text label labels tag tags class category mask masks segment segmentation annotate annotation annotations fill bucket colour color picker
eyedropper layer layers opacity brightness contrast grid snap group ungroup duplicate frame frames object objects region area reset fit width height page vertex node
curve spline cuboid 3d skeleton freehand free form align merge split cut join track invert clear all none same new last first toggle visibility visible hidden to by with
sticky note stamp signature table column row chart header footer font size style paragraph heading bullet number numbered quote code comment run debug step breakpoint
build test deploy branch commit push pull sync export import""".split())
SHORTCUT = re.compile(r"\s*(?:[(\[]\s*((?:(?:ctrl|shift|alt|cmd)\s*\+\s*)*(?:[a-z0-9]|f\d{1,2}|del|delete|esc|space|enter))\s*[)\]]|((?:(?:ctrl|shift|alt)\s*\+\s*)+[a-z0-9]+))\s*$", re.I)
SMALL = set("a the to of on off toggle and in out up down left right full".split())  # these say nothing by themselves
SENDS = re.compile(r"\b(?:send|submit|post|reply)\b", re.I)

_MATERIAL = {
    "Send": ["M2.01 21 23 12 2.01 3 2 10l15 2-15 2z"],
    "Attach file": ["M16.5 6v11.5c0 2.21-1.79 4-4 4s-4-1.79-4-4V5c0-1.38 1.12-2.5 2.5-2.5s2.5 1.12 2.5 2.5v10.5c0 .55-.45 1-1 1s-1-.45-1-1V6H10v9.5c0 1.38 1.12 2.5 2.5 2.5s2.5-1.12 2.5-2.5V5c0-2.21-1.79-4-4-4S7 2.79 7 5v12.5c0 3.04 2.46 5.5 5.5 5.5s5.5-2.46 5.5-5.5V6h-1.5z"],
    "Microphone": ["M12 14c1.66 0 2.99-1.34 2.99-3L15 5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3zm5.3-3c0 3-2.54 5.1-5.3 5.1S6.7 14 6.7 11H5c0 3.41 2.72 6.23 6 6.72V21h2v-3.28c3.28-.48 6-3.3 6-6.72h-1.7z"],
    "Search": ["M15.5 14h-.79l-.28-.27C15.41 12.59 16 11.11 16 9.5 16 5.91 13.09 3 9.5 3S3 5.91 3 9.5 5.91 16 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"],
    "Delete": ["M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"],
    "Close": ["M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"],
    "Add": ["M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z"],
    "Menu": ["M3 18h18v-2H3v2zm0-5h18v-2H3v2zm0-7v2h18V6H3z"],
    "More options": ["M12 8c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zm0 2c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm0 6c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z",
                     "M6 10c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm12 0c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm-6 0c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z"],
    "Edit": ["M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04c.39-.39.39-1.02 0-1.41l-2.34-2.34c-.39-.39-1.02-.39-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z"],
    "Call": ["M6.62 10.79c1.44 2.83 3.76 5.14 6.59 6.59l2.2-2.2c.27-.27.67-.36 1.02-.24 1.12.37 2.33.57 3.57.57.55 0 1 .45 1 1V20c0 .55-.45 1-1 1-9.39 0-17-7.61-17-17 0-.55.45-1 1-1h3.5c.55 0 1 .45 1 1 0 1.25.2 2.45.57 3.57.11.35.03.74-.25 1.02l-2.2 2.2z"],
    "Video call": ["M17 10.5V7c0-.55-.45-1-1-1H4c-.55 0-1 .45-1 1v10c0 .55.45 1 1 1h12c.55 0 1-.45 1-1v-3.5l4 4v-11l-4 4z"],
    "Home": ["M10 20v-6h4v6h5v-8h3L12 3 2 12h3v8z"],
    "Download": ["M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z"],
    "Reply": ["M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z"],
    "Play": ["M8 5v14l11-7z"], "Pause": ["M6 19h4V5H6v14zm8-14v14h4V5h-4z"],
    "Back": ["M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z"],
    "Emoji": ["M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm3.5-9c.83 0 1.5-.67 1.5-1.5S16.33 8 15.5 8 14 8.67 14 9.5s.67 1.5 1.5 1.5zm-7 0c.83 0 1.5-.67 1.5-1.5S9.33 8 8.5 8 7 8.67 7 9.5 7.67 11 8.5 11zm3.5 6.5c2.33 0 4.31-1.46 5.11-3.5H6.89c.8 2.04 2.78 3.5 5.11 3.5z"],
}
_FEATHER = {
    "Send": ["M22 2 11 13M22 2 15 22 11 13 2 9z"],
    "Attach file": ["M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"],
    "Microphone": ["M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3zM19 10v2a7 7 0 0 1-14 0v-2M12 19V23M8 23H16"],
    "Search": ["M19 11a8 8 0 1 1-16 0a8 8 0 0 1 16 0zM21 21 16.65 16.65"],
    "Delete": ["M3 6H21M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"],
    "Close": ["M18 6 6 18M6 6 18 18"], "Add": ["M12 5V19M5 12H19"], "Menu": ["M3 12H21M3 6H21M3 18H21"],
    "Edit": ["M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"],
    "Call": ["M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"],
    "Video call": ["M23 7 16 12 23 17zM3 5h11a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"],
    "Home": ["M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 22V12H15V22"],
    "Download": ["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10 12 15 17 10M12 15V3"],
    "Reply": ["M9 14 4 9 9 4M20 20v-7a4 4 0 0 0-4-4H4"],
    "Play": ["M5 3 19 12 5 21z"], "Back": ["M19 12H5M12 19 5 12 12 5"],
    "Emoji": ["M22 12a10 10 0 1 1-20 0a10 10 0 0 1 20 0zM8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01"],
}
# Places in Segoe Fluent Icons and Segoe MDL2 Assets, which come with Windows 11 and 10
_SEGOE = {
    "Send": "E724 E725", "Attach file": "E723", "Microphone": "E720", "Search": "E721", "Delete": "E74D", "Close": "E711 E8BB", "Add": "E710",
    "Menu": "E700", "More options": "E712", "Edit": "E70F", "Call": "E717", "Video call": "E714", "Home": "E80F", "Download": "E896",
    "Reply": "E97A E8CA", "Play": "E768", "Pause": "E769", "Back": "E72B", "Emoji": "E76E E899", "Settings": "E713", "Refresh": "E72C", "Save": "E74E",
    "Share": "E72D", "Copy": "E8C8", "Print": "E749", "Filter": "E71C", "Calendar": "E787", "Pin": "E718", "Lock": "E72E", "Link": "E71B",
    "Camera": "E722", "Undo": "E7A7", "Redo": "E7A6", "Upload": "E898", "Volume": "E767", "Mute": "E74F", "Folder": "E8B7", "Image": "E8B9",
    "Help": "E897", "Info": "E946", "Favorite": "E734 E735", "Notifications": "EA8F", "Confirm": "E73E", "Next": "E72A", "User": "E77B",
    "Archive": "E7B8", "Full screen": "E740", "Expand": "E70D", "Collapse": "E70E",
}


def words(text: str) -> str:
    """“btnSendMessage”, “send-button” or “ic_send_24” as “Send message” or “Send”. Nothing if it isn't made of action words."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    parts = [p.lower() for p in re.split(r"[^A-Za-z]+", text) if p]
    parts = [p for i, p in enumerate(parts) if p not in NOISE and p not in parts[:i]]
    known = [p for p in parts if p in ACTIONS]
    if all(p in SMALL for p in known):
        return ""
    return " ".join(known).capitalize() if known and len(known) >= len(parts) - 1 and len(known) <= 4 else ""


def hint(text: str) -> str:
    """What a hint says, such as “Polygon tool (P)”, if it is made of words for tools and actions. Otherwise nothing, as it could be a person's name."""
    text = " ".join(text.split())
    key = SHORTCUT.search(text)
    said = [w for w in re.split(r"[^A-Za-z0-9]+", text[:key.start()] if key else text) if w]
    if not 1 <= len(said) <= 6 or not all(w.lower() in TOOLS or w.isdigit() and len(w) < 3 for w in said) or all(w.lower() in SMALL for w in said):
        return ""
    return " ".join(said).capitalize() + (f" ({(key[1] or key[2]).replace(' ', '')})" if key else "")


def from_classes(text: str) -> str:
    """Web pages give the style names of an element, such as “icon-btn fa-paper-plane”."""
    if re.search(r"paper-?plane", text, re.I):
        return "Send"
    found = [words(part) for part in text.split()[:12]]
    return next((f for f in found if f and f.lower() not in ("a", "the", "on", "off", "in", "out", "up", "down", "left", "right", "full", "view", "user", "start")), "")


# ------------------------------------------------------------ shapes

def shape(crop: Image.Image) -> np.ndarray | None:
    """An icon freed from its size, colours and background. None if there is nothing there."""
    a = np.asarray(crop.convert("RGB"), np.float32)
    h, w = a.shape[:2]
    if h < 8 or w < 8:
        return None
    # The icon may sit on a coloured round or square button, so what surrounds it is judged from near the middle.
    cut_x, cut_y = max(1, w // 7), max(1, h // 7)
    a = a[cut_y:h - cut_y, cut_x:w - cut_x]
    coarse = (a // 24).astype(np.int32)
    codes = coarse[..., 0] * 400 + coarse[..., 1] * 20 + coarse[..., 2]
    values, counts = np.unique(codes, return_counts=True)
    ground = np.median(a[codes == values[counts.argmax()]], axis=0)
    ink = np.abs(a - ground).max(axis=2)
    ys, xs = np.ogrid[:h, :w]
    away = np.hypot((ys - (h - 1) / 2) / h, (xs - (w - 1) / 2) / w)[cut_y:h - cut_y, cut_x:w - cut_x]
    ink[away > 0.47] = 0  # the corners outside a round button
    if ink.max() < 40:
        return None
    ink = np.clip(ink / np.percentile(ink, 99.5) if np.percentile(ink, 99.5) > 40 else ink / ink.max(), 0, 1)
    ys, xs = np.nonzero(ink > 0.35)
    if len(xs) < 6 or len(xs) > 0.8 * ink.size:
        return None
    ink = ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    ih, iw = ink.shape
    if max(ih, iw) < 6:
        return None
    side = max(ih, iw)
    square = np.zeros((side, side), np.float32)
    square[(side - ih) // 2:(side - ih) // 2 + ih, (side - iw) // 2:(side - iw) // 2 + iw] = ink
    small = Image.fromarray((square * 255).astype(np.uint8)).resize((SIDE, SIDE), Image.Resampling.BOX if side >= SIDE else Image.Resampling.BICUBIC)
    # The lines themselves, and the outline filled in, which a drawn and a solid version of an icon have in common.
    solid = Image.new("L", (side + 2, side + 2), 0)
    solid.paste(Image.fromarray(((square > 0.35) * 255).astype(np.uint8)), (1, 1))
    ImageDraw.floodfill(solid, (0, 0), 128)
    solid = solid.point(lambda p: 0 if p == 128 else 255).crop((1, 1, side + 1, side + 1)).resize((SIDE, SIDE), Image.Resampling.BOX if side >= SIDE else Image.Resampling.BICUBIC)
    parts = []
    for part, weight in ((small, LINES), (solid, 1 - LINES)):
        v = np.asarray(part.filter(ImageFilter.GaussianBlur(BLUR)), np.float32).ravel()
        v = v - v.mean()
        norm = float(np.linalg.norm(v))
        if norm <= 1:
            return None
        parts.append(v / norm * weight ** 0.5)
    return np.concatenate(parts)


def _svg(paths: list[str], stroke: bool, size: int = 60) -> Image.Image | None:
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    how = 'fill="none" stroke="#000" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' if stroke else 'fill="#000"'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-3 -3 30 30">{"".join(f"""<path d="{p}" {how}/>""" for p in paths)}</svg>'
    image = QImage(size, size, QImage.Format.Format_RGB888)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return Image.frombytes("RGB", (size, size), bytes(image.constBits()), "raw", "RGB", image.bytesPerLine())


def templates(sets: tuple = ("segoe", "material", "feather")) -> list[tuple[str, np.ndarray]]:
    out = []

    def add(name, picture):
        time.sleep(0.001)  # this runs while the app starts, and must not hold up a first click
        if picture is not None and (v := shape(picture)) is not None:
            out.append((name, v))
    if "segoe" in sets:
        for file in ("SegoeIcons.ttf", "segmdl2.ttf"):
            try:
                font = ImageFont.truetype(file, 40)
            except OSError:
                continue
            blank = font.getmask("\uE000").getbbox()
            for name, codes in _SEGOE.items():
                for code in codes.split():
                    picture = Image.new("RGB", (60, 60), "white")
                    glyph = chr(int(code, 16))
                    if font.getmask(glyph).getbbox() not in (None, blank):
                        ImageDraw.Draw(picture).text((30, 30), glyph, "black", font, anchor="mm")
                        add(name, picture)
    for key, table, stroke in (("material", _MATERIAL, False), ("feather", _FEATHER, True)):
        if key in sets:
            for name, drawings in table.items():
                for d in drawings:
                    try:
                        add(name, _svg([d], stroke))
                        if stroke and name in ("Send", "Play", "Home", "Edit", "Video call", "Call"):
                            add(name, _svg([d], False))  # the same outline, filled
                    except ImportError:
                        return out
    if "feather" in sets or "material" in sets:  # paper planes point every which way
        plane = [_svg([d], s) for d, s in ((_MATERIAL["Send"][0], False), (_FEATHER["Send"][0], True), (_FEATHER["Send"][0], False))]
        for picture in plane if "feather" in sets else plane[:1]:
            for turn in (-45, 20, 45, -20):
                add("Send", picture.rotate(turn, Image.Resampling.BICUBIC, fillcolor="white"))
    return out


class Icons:
    """Recognises icons by their looks, and remembers what each one turned out to do."""

    MOST = 400

    def __init__(self, file: Path | None = ..., sets: tuple = ("segoe", "material", "feather")) -> None:
        self.file, self._lock, self._sets = FILE if file is ... else file, threading.Lock(), sets
        self._names: list[str] = []
        self._shapes = np.zeros((0, 2 * SIDE * SIDE), np.float32)
        self._ready = False
        self.known: dict[str, list[tuple[str, np.ndarray]]] = {}  # by program, and under "" for everywhere
        self.passing: dict[str, list[tuple[str, np.ndarray]]] = {}  # the same, but only until Flugs is closed
        try:
            data = json.loads(self.file.read_text("utf-8")) if self.file and self.file.exists() else {}
            for app, icons in data.items():
                self.known[app] = [(str(n), self._unpack(code)) for n, code in icons]
        except (OSError, ValueError, TypeError, AttributeError):
            self.known = {}  # a damaged file only costs what was learnt

    def prepare(self) -> None:
        """Draw the icons to compare with, about 0.2 s, once."""
        with self._lock:
            if not self._ready:
                found = templates(self._sets)
                self._names = [n for n, _ in found]
                self._shapes = np.stack([v for _, v in found]) if found else self._shapes
                self._ready = True

    def recognise(self, crop: Image.Image, app: str = "") -> str:
        """What it does, or nothing if it isn't clear."""
        v = shape(crop)
        if v is None:
            return ""
        with self._lock:
            mine, everywhere = [*self.known.get(app, []), *self.passing.get(app, [])], list(self.known.get("", []))
        best = max(((float(v @ s), n) for n, s in mine), default=(0, ""))
        if best[0] >= SAME:  # what it did here before counts for more than what it looks like
            other = max((float(v @ s) for n, s in mine if n != best[1]), default=0)
            return best[1] if best[0] - other >= 0.01 else ""  # two tools can look nearly the same, such as a box and a filled box
        self.prepare()
        scores: dict[str, float] = {}
        for name, score in zip(self._names, self._shapes @ v):
            scores[name] = max(scores.get(name, 0), float(score))
        for name, s in everywhere:
            scores[name] = max(scores.get(name, 0), float(v @ s))
        ranked = sorted(scores.items(), key=lambda x: -x[1])
        if ranked and ranked[0][1] >= ALIKE and (len(ranked) < 2 or ranked[0][1] - ranked[1][1] >= CLEAR
                                                 or ranked[0][0].split()[0].lower() == ranked[1][0].split()[0].lower()):
            return ranked[0][0]
        return ""

    @staticmethod
    def alike(crops: list[Image.Image]) -> bool:
        """Whether these are all the same icon, as on every row of a list."""
        shapes = [s for c in crops if (s := shape(c)) is not None]
        return len(shapes) == len(crops) and all(float(shapes[0] @ s) >= 0.9 for s in shapes[1:])

    def learn(self, crop: Image.Image, name: str, app: str = "") -> None:
        """Without an app the name is taken to mean the same everywhere, and must be made of action words. For one app
        any hint will do, but only one made of words for tools and actions is written to the disk."""
        name, passing = " ".join(name.split())[:40], False
        if not app:
            name = words(name)
        elif said := hint(name) or words(name):
            name = said
        else:
            passing = True
        v = shape(crop) if name else None
        if v is None:
            return
        with self._lock:
            icons = (self.passing if passing else self.known).setdefault(app, [])
            for i, (old, s) in enumerate(icons):
                if float(v @ s) >= (0.995 if app and old != name else SAME + 0.03):
                    if app:
                        icons[i] = (name, s)  # the newest finding wins
                    return
            icons.append((name, v))
            del icons[:-self.MOST if not app else -60]

    @staticmethod
    def _pack(v: np.ndarray) -> str:
        return base64.b64encode(np.clip(v * 400 + 128, 0, 255).astype(np.uint8).tobytes()).decode()

    @staticmethod
    def _unpack(code: str) -> np.ndarray:
        v = np.frombuffer(base64.b64decode(code), np.uint8).astype(np.float32) - 128
        if len(v) != 2 * SIDE * SIDE:
            raise ValueError("not an icon")
        return (v - v.mean()) / max(1e-6, float(np.linalg.norm(v - v.mean())))

    def save(self) -> None:
        if self.file:
            try:
                with self._lock:
                    self.file.write_text(json.dumps({a: [(n, self._pack(v)) for n, v in icons] for a, icons in self.known.items() if icons}), "utf-8")
            except OSError:
                pass

    def forget(self) -> None:
        self.known, self.passing = {}, {}
        if self.file:
            self.file.unlink(missing_ok=True)


def crop_of(frame: Image.Image, rect: tuple, origin: tuple[int, int]) -> Image.Image:
    l, t, r, b = rect
    small = max(0, 30 - min(r - l, b - t)) // 2  # an icon that fills its box needs some ground around it
    return frame.crop((l - origin[0] - small, t - origin[1] - small, r - origin[0] + small, b - origin[1] + small))


def close_up(frame: Image.Image, elements: list, origin: tuple[int, int]) -> str:
    """The unknown icons, enlarged, each under its number, as one small picture."""
    tile, top = 92, 20
    columns = min(8, len(elements))
    rows = -(-len(elements) // columns)
    sheet = Image.new("RGB", (columns * tile, rows * (tile + top)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("segoeuib.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    for i, e in enumerate(elements):
        x, y = i % columns * tile, i // columns * (tile + top)
        icon = crop_of(frame, e.rect, origin)
        scale = min((tile - 8) / icon.width, (tile - 8) / icon.height, 4)
        icon = icon.resize((max(1, round(icon.width * scale)), max(1, round(icon.height * scale))), Image.Resampling.LANCZOS)
        draw.text((x + tile // 2, y + top // 2), str(e.id), (0, 0, 0), font, anchor="mm")
        sheet.paste(icon, (x + (tile - icon.width) // 2, y + top + (tile - icon.height) // 2))
        draw.rectangle((x, y, x + tile - 1, y + tile + top - 1), outline=(200, 200, 200))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
