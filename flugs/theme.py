"""How Flugs looks: its colours in light and dark, its icons, and the few parts Qt has no nice version of.

One calm look everywhere: one accent colour, room instead of lines, two weights of one typeface. It follows Windows'
own light or dark setting, and stands still if Windows is told to leave animations out.
"""
from __future__ import annotations

import ctypes
import math
import time
import winreg
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QStyle, QStyleOptionButton, QWidget

from . import win32

ART = Path(__file__).parent / "art"
LIGHT = {"surface": "#ffffff", "hover": "#f1f3f4", "press": "#e6eaec", "field": "#f5f6f7", "line": "#e1e5e8", "text": "#16191d", "text2": "#5b646c",
         "text3": "#6b747c", "accent": "#3f4fb8", "accent2": "#333f96", "on": "#ffffff", "wait": "#8f5a00", "error": "#b3261e", "chosen": "#eceefa"}
DARK = {"surface": "#202428", "hover": "#2c3137", "press": "#373d44", "field": "#2a2f35", "line": "#3b4148", "text": "#f3f5f6", "text2": "#aab3ba",
        "text3": "#8d979f", "accent": "#93a1ff", "accent2": "#aab5ff", "on": "#10142b", "wait": "#f2b84b", "error": "#ff8a80", "chosen": "#2a2f4c"}
INK, PAPER = ("#111417", "#ffffff"), ("#ffffff", "#111417")  # a note's back and its text
DRAW = {False: "#0e8f9e", True: "#4fd6e3"}  # circles and arrows on light and on dark pages
GLYPHS = {"mic": "\ue720", "muted": "\uec54", "more": "\ue712"}


def dark() -> bool:
    """What Windows is set to for programs."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def moves() -> bool:
    """Whether Windows' animation effects are on. Over a remote connection, every
    small movement has to be sent as a picture, which holds up what matters, so there nothing moves."""
    if win32.at_a_distance():
        return False
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)


def colours() -> dict:
    return DARK if dark() else LIGHT


def fill(style: str, t: dict | None = None) -> str:
    """Put the colours in a style sheet, longest names first."""
    t = t or colours()
    for name in sorted(t, key=len, reverse=True):
        style = style.replace(f"%{name}%", t[name])
    return style.replace("%ART%", ART.as_posix()).replace("%DOWN%", "down-dark" if t is DARK else "down")


FACE = "* { font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 13px; color: %text%; }"
BUTTONS = """
QPushButton { background: %hover%; border: 1px solid transparent; border-radius: 8px; padding: 7px 15px; }
QPushButton:hover { background: %press%; } QPushButton:focus { border-color: %accent%; } QPushButton:disabled { color: %text3%; }
QPushButton#primary { background: %accent%; color: %on%; font-weight: 600; } QPushButton#primary:hover { background: %accent2%; }
QPushButton#primary:focus { border-color: %text%; }
QPushButton#flat { background: transparent; padding: 6px 8px; color: %text2%; }
QPushButton#flat:hover { background: %hover%; color: %text%; } QPushButton#flat:focus { border-color: %accent%; }
QToolTip { background: %surface%; color: %text%; border: 1px solid %line%; padding: 4px 7px; }
"""
MENU = """
QMenu { background: %surface%; border: 1px solid %line%; border-radius: 12px; padding: 6px; }
QMenu::item { background: transparent; border-radius: 7px; padding: 8px 26px 8px 12px; }
QMenu::item:selected { background: %hover%; } QMenu::item:checked { color: %accent%; }
QMenu::indicator { width: 0; } QMenu::separator { height: 1px; background: %line%; margin: 5px 12px; }
QMenu::right-arrow { width: 9px; height: 9px; right: 8px; }
"""
DIALOG = FACE + BUTTONS + """
QDialog, #page { background: %surface%; }
QLineEdit, QPlainTextEdit, QComboBox { background: %field%; border: 1px solid transparent; border-radius: 8px; padding: 7px 10px;
  selection-background-color: %accent%; selection-color: %on%; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border-color: %accent%; }
QComboBox { min-height: 18px; } QComboBox QLineEdit, QComboBox QLineEdit:focus { background: transparent; border: none; padding: 0; min-height: 18px; }
QComboBox::drop-down { border: none; width: 26px; } QComboBox::down-arrow { image: url("%ART%/%DOWN%.svg"); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: %surface%; border: 1px solid %line%; selection-background-color: %chosen%; selection-color: %text%; }
#heading { font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 20px; font-weight: 600; }
#title { font-size: 14px; } #status, #help { color: %text2%; font-size: 12px; } #rule { background: %line%; }
QPushButton#tab { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 8px 1px; color: %text2%; }
QPushButton#tab:hover { color: %text%; } QPushButton#tab:focus { color: %accent%; }
QPushButton#tab:checked { color: %text%; font-weight: 600; border-bottom-color: %accent%; }
#key { background: %hover%; border: 1px solid %line%; border-bottom-width: 3px; border-radius: 8px; padding: 9px 16px; font-size: 15px; font-weight: 600; }
QScrollArea, QScrollArea > QWidget > QWidget, #log { background: transparent; border: none; }
QScrollBar:vertical { width: 8px; background: transparent; }
QScrollBar::handle:vertical { background: %line%; border-radius: 4px; min-height: 24px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""
BAR = FACE + BUTTONS + MENU + """
#pill, #box, #message, #lag, #ask, #todo { background: %surface%; border: 1px solid %line%; }
#pill QLabel, #ask QLabel { background: transparent; }
#pill { border-radius: 15px; } #box { border-radius: 20px; } #box[busy="true"] { border: 2px solid %accent%; }
#message { border-radius: 14px; padding: 9px 14px; } #ask { border-radius: 14px; }
#todo { border-radius: 14px; padding: 9px 14px; }
#lag { border-radius: 11px; padding: 3px 11px; font-size: 12px; color: %text2%; }
#job { font-weight: 600; }
QLineEdit { background: transparent; border: none; padding: 6px 4px; font-size: 14px; selection-background-color: %accent%; selection-color: %on%; }
QPushButton#icon { background: transparent; border-radius: 14px; padding: 0; color: %text2%; }
QPushButton#icon:hover { background: %hover%; color: %text%; } QPushButton#icon[live="true"] { background: %accent%; color: %on%; }
QPushButton#halt { background: %text%; border: none; border-radius: 10px; padding: 0; color: %surface%; } QPushButton#halt:hover { background: %error%; }
"""


def shades(back: str, text: str) -> tuple[str, str, str]:
    """For the parts of a note: two steps from its back towards its text, and a colour for warnings that can be read on it."""
    a, b = QColor(back).getRgb()[:3], QColor(text).getRgb()[:3]
    step = lambda k: QColor(*(round(x + (y - x) * k) for x, y in zip(a, b))).name()  # noqa: E731
    return step(0.13), step(0.22), "#ffb74d" if QColor(back).lightnessF() < 0.5 else "#8f5a00"


def icon_font(size: int) -> QFont:
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in QFontDatabase.families():
            font = QFont(name)
            break
    else:
        font = QFont()
    font.setPixelSize(size)
    return font


class IconButton(QPushButton):
    """Shows an icon. Its words are still there for screen readers and for the hint."""

    def __init__(self, text: str, glyph: str, tip: str, name: str = "icon", size: int = 28) -> None:
        super().__init__(text)
        self.glyph, self.side = glyph, size
        self.setObjectName(name)
        self.setToolTip(tip)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.setFixedSize(size, size)
        self._font = None

    def paintEvent(self, e) -> None:
        p, look = QPainter(self), QStyleOptionButton()
        self.initStyleOption(look)
        look.text = ""
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, look, p, self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(look.palette.buttonText().color())
        if self.glyph == "stop":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(look.palette.buttonText())
            side = self.width() * 0.36
            p.drawRoundedRect(QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side), 2, 2)
            return
        self._font = self._font or icon_font(15)
        p.setFont(self._font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, GLYPHS[self.glyph])


class Words(QLabel):
    """A line of text that changes softly, and has a band of light passing through it while there is work going on."""

    CHANGE, SWEEP, REST = 0.12, 1.8, 0.6

    def __init__(self, name: str) -> None:
        super().__init__("", objectName=name)
        self._old: QPixmap | None = None
        self._since, self._busy = 0.0, False
        self.timer = QTimer(self, timeout=self._tick)

    def setText(self, text: str) -> None:
        if text == self.text():
            return
        if self.isVisible() and self.text() and text and moves() and not text.startswith(self.text()):  # words that stay, stay still
            self._old, self._since = self._drawn(), time.monotonic()
            self.timer.start(16)
        super().setText(text)

    def set_busy(self, on: bool) -> None:
        if on != self._busy:
            self._busy = on and moves()
            self.timer.start(33) if self._busy else None
            self.update()

    def _tick(self) -> None:
        if self._old and time.monotonic() - self._since > self.CHANGE:
            self._old = None
            self.timer.setInterval(33)
        if not self._old and not (self._busy and self.isVisible()):
            self.timer.stop()
        self.update()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self._busy:
            self.timer.start(33)

    def _drawn(self) -> QPixmap:
        k = self.devicePixelRatioF()
        picture = QPixmap(self.size() * k)
        picture.setDevicePixelRatio(k)
        picture.fill(Qt.GlobalColor.transparent)
        p = QPainter(picture)
        p.setFont(self.font())
        p.setPen(self.palette().windowText().color())
        p.drawText(self.contentsRect(), int(self.alignment()), self.text())
        p.end()
        return picture

    def paintEvent(self, e) -> None:
        if not (self._old or self._busy):
            super().paintEvent(e)
            return
        p, share = QPainter(self), 1.0
        if self._old:
            share = min(1.0, (time.monotonic() - self._since) / self.CHANGE)
            p.setOpacity(1 - share)
            p.drawPixmap(0, 0, self._old)
        p.setOpacity(share)
        colour, ink = self.palette().windowText().color(), None
        if self._busy:
            at = (time.monotonic() % (self.SWEEP + self.REST)) / self.SWEEP * 1.5 - 0.25  # comes in from the left, goes out on the right
            pale, ink = QColor(colour), QLinearGradient(0, 0, max(1, self.width()), 0)
            pale.setAlphaF(0.42)
            for spot, c in ((at - 0.22, colour), (at, pale), (at + 0.22, colour)):
                ink.setColorAt(max(0.0, min(1.0, spot)), c)
        p.setFont(self.font())
        p.setPen(QPen(ink, 1) if ink else colour)
        p.drawText(self.contentsRect(), int(self.alignment()), self.text())


class Switch(QCheckBox):
    """On or off. The words stand in the row beside it, so it draws only itself."""

    def sizeHint(self) -> QSize:
        return QSize(38, 22)

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, e) -> None:
        t, p = colours(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1 if self.isEnabled() else 0.4)
        track = QRectF(1, 1, 36, 20)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen if on else QPen(QColor(t["text3"]), 1.2))
        p.setBrush(QColor(t["accent"]) if on else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(track, 10, 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t["on"] if on else t["text3"]))
        p.drawEllipse(QPointF(27 if on else 11, 11), 7, 7)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(t["text"]), 1.4))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.7, 0.7, -0.7, -0.7), 11, 11)


class Orb(QWidget):
    """Flugs itself: a small lit ball at the top of the screen. Its colour, its sign and its glow show what is going on."""

    clicked = Signal()
    LOOKS = {"idle": ("#e6e8f4", "#b4badb", "#8289b3"), "working": ("#c0c9ff", "#6b7ff0", "#343f9c"), "confirm": ("#ffe2a0", "#f2b84b", "#c98512"),
             "error": ("#ffc9c2", "#e5766b", "#b3453b")}
    SAME = {"paused": "idle", "listening": "idle", "hearing": "working", "done": "working"}

    def __init__(self, size: int = 48, glow: int = 7, behind: int = 0) -> None:
        super().__init__()
        self.size_, self.glow = size, glow
        self.setFixedSize(size + 2 * glow, size + 2 * glow - behind)  # its foot may stand behind what is under it
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Open or close the text box")
        self.level = lambda: 0.0  # how loud the person is right now, from 0 to 1
        self.mood, self._moving = "idle", False
        self._from, self._to, self._changed = self.LOOKS["idle"], self.LOOKS["idle"], 0.0
        self._loud, self._last, self._began = 0.0, 0.0, 0.0
        self.timer = QTimer(self, timeout=self._tick)

    def set_mood(self, mood: str, moving: bool) -> None:
        if mood != self.mood:
            self._from, self._to = self._now(), self.LOOKS[self.SAME.get(mood, mood)]
            self.mood = mood
            self._changed = self._began = time.monotonic()
        self._moving = moving and moves()
        self.timer.start(16 if moves() else 200)
        self.update()

    def _now(self) -> tuple:
        share = min(1.0, (time.monotonic() - self._changed) / 0.3) if moves() else 1.0
        mix = lambda a, b: QColor(*(round(x + (y - x) * share) for x, y in zip(QColor(a).getRgb()[:3], QColor(b).getRgb()[:3]))).name()  # noqa: E731
        return tuple(mix(a, b) for a, b in zip(self._from, self._to))

    def _tick(self) -> None:
        now = time.monotonic()
        settled = now - self._changed > 0.5
        want = min(1.0, max(0.0, self.level())) if self.mood == "hearing" else 0.0
        speed = 0.06 if want > self._loud else 0.25  # quick to brighten, slow to fade
        self._loud += (want - self._loud) * min(1.0, (now - self._last) / speed)
        self._last = now
        if settled and not self._moving and self._loud < 0.01:
            self.timer.stop()  # nothing runs while nothing changes
        elif settled:
            self.timer.setInterval(33)
        self.update()

    def paintEvent(self, e) -> None:
        p, r, c = QPainter(self), self.size_ / 2, QPointF(self.width() / 2, self.width() / 2)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        light, middle, deep = (QColor(x) for x in self._now())
        p.setPen(Qt.PenStyle.NoPen)
        beat = 0.5 + 0.5 * math.sin((time.monotonic() - self._began) * 2.6) if self._moving else 0.0
        shine = max(self._loud, beat * 0.45) if self.mood != "idle" else 0.0
        halo = QRadialGradient(c, r + self.glow)
        soft = QColor(middle if shine > 0.02 else QColor("#000000"))
        edge = r / (r + self.glow)
        soft.setAlpha(round(40 + 150 * shine) if shine > 0.02 else 40)
        halo.setColorAt(edge * 0.96, soft)
        soft.setAlpha(0)
        halo.setColorAt(1, soft)
        p.setBrush(halo)
        p.drawEllipse(c, r + self.glow, r + self.glow)
        r *= 1 + 0.04 * self._loud
        body = QLinearGradient(c - QPointF(r * 0.7, r * 0.7), c + QPointF(r * 0.7, r * 0.7))
        for at, colour in ((0, light), (0.45, middle), (1, deep)):
            body.setColorAt(at, colour)
        p.setBrush(body)
        p.drawEllipse(c, r, r)
        gloss = QRadialGradient(c - QPointF(r * 0.36, r * 0.5), r * 0.9)
        gloss.setColorAt(0, QColor(255, 255, 255, 130))
        gloss.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(gloss)
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        rim = max(1.0, r / 16)
        p.setPen(QPen(QColor(255, 255, 255, 140), rim))
        p.drawEllipse(c, r - rim / 2, r - rim / 2)
        self._sign(p, c, r / 24)

    def _sign(self, p: QPainter, c: QPointF, k: float) -> None:
        at = lambda *spots: QPolygonF([c + QPointF(x * k, y * k) for x, y in spots])  # noqa: E731
        pen = QPen(QColor("#ffffff"), 2.8 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if self.mood == "done":
            share = min(1.0, (time.monotonic() - self._changed) / 0.24) if moves() else 1.0
            spots = [(-8, 0.5), (-2.5, 6), (8, -5.5)]
            p.setPen(pen)
            first = min(1.0, share / 0.4)
            line = [spots[0], (spots[0][0] + 5.5 * first, spots[0][1] + 5.5 * first)]
            if share > 0.4:
                rest = (share - 0.4) / 0.6
                line.append((spots[1][0] + 10.5 * rest, spots[1][1] - 11.5 * rest))
            p.drawPolyline(at(*line))
        elif self.mood == "paused":
            p.setPen(pen)
            p.drawPolyline(at((-3.6, -5.5), (-3.6, 5.5)))
            p.drawPolyline(at((3.6, -5.5), (3.6, 5.5)))
        elif self.mood == "error":
            p.setPen(pen)
            p.drawPolyline(at((0, -7), (0, 1.5)))
            p.drawPoint(c + QPointF(0, 7 * k))
        else:  # the swift of the logo
            spot = lambda x, y: c + QPointF((x - 130) * k / 9, (y - 138) * k / 9)  # noqa: E731
            bird = QPainterPath(spot(222, 62))
            for a, b, to in (((182, 66), (154, 84), (138, 112)), ((112, 88), (74, 78), (30, 88)), ((70, 98), (98, 116), (112, 142)), ((104, 166), (88, 188), (64, 208)),
                             ((92, 200), (114, 186), (130, 168))):
                bird.cubicTo(spot(*a), spot(*b), spot(*to))
            bird.lineTo(spot(144, 212))
            bird.lineTo(spot(152, 158))
            bird.cubicTo(spot(162, 124), spot(186, 90), spot(222, 62))
            p.setPen(QPen(QColor("#ffffff"), 1.4 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(QColor("#ffffff"))
            p.drawPath(bird)


def glide(owner, begin: float, end: float, ms: int, step, done=None, curve=QEasingCurve.Type.OutCubic) -> QVariantAnimation | None:
    """Go from one number to another, or be there at once if Windows leaves animations out."""
    if not moves():
        step(end)
        if done:
            done()
        return None
    a = QVariantAnimation(owner, startValue=float(begin), endValue=float(end), duration=ms)
    a.setEasingCurve(curve)
    a.valueChanged.connect(step)
    if done:
        a.finished.connect(done)
    a.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
    return a
