"""Things shown on the screen itself: replies, circles, arrows and question pop-ups.

Replies hold what the person wanted to know. Progress goes in the main window, never here.

They are hidden from the model's view of the screen, and the agent's clicks pass through them.
Drawings and notes stay until the person closes them or the model clears them.
"""
from __future__ import annotations

import html
import math
import re
import time
from typing import Callable, NamedTuple

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from . import theme, win32
from .follow import Anchor, Finder, belongs

ACCENT = QColor("#6b7ff0")
GAP = 18
MAX_NOTES = 12
POINTED_FOR = 120.0  # seconds a circle, arrow, label or drawing stays once the work is done and nobody has used it
SHORT = 60  # characters that still fit in a small label
MOVING_FOR = 12.0  # seconds
DRAWN_IN = 0.28  # seconds from the first to the last bit of a circle or arrow
LINE = 2.6  # pixels
ANSWER = "reply"  # the name of the card that a task's answers are gathered on
REPLY = """
* { font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 14px; color: %TEXT%; }
#mark { background: %BACK%; border: none; border-radius: 14px; }
QLabel { background: transparent; }
QPushButton#x { background: %BACK%; border: 1px solid %SOFT%; border-radius: 10px; padding: 0; font-size: 10px; color: %TEXT%; }
QPushButton#x:hover { background: %SOFT%; }
"""
CARD = REPLY + """
QLineEdit { background: %SOFT%; border: 1px solid transparent; border-radius: 15px; padding: 5px 13px; selection-background-color: #6b7ff0; }
QLineEdit:focus { border-color: #6b7ff0; }
QPushButton { background: %SOFT%; border: 1px solid transparent; border-radius: 15px; padding: 5px 14px; }
QPushButton:hover { background: %SOFTER%; } QPushButton:focus { border-color: #6b7ff0; }
QPushButton#quiet { background: transparent; padding: 5px 9px; } QPushButton#quiet:hover { background: %SOFT%; }
#small { font-size: 12px; } #careful { font-weight: 600; color: %WARN%; }
"""
LABEL = REPLY.replace("#mark { background: %BACK%; border: none; border-radius: 14px", "#mark { background: %BACK%; border: none; border-radius: 15px").replace("font-size: 14px", "font-size: 14px; font-weight: 600")
BIG = REPLY.replace("%BACK%", "#000000").replace("%TEXT%", "#ffffff").replace("border: none; border-radius: 14px", "border-radius: %ROUND%px") \
    .replace("font-size: 14px", "font-size: %SIZE%px")
PLAIN = REPLY.replace("background: %BACK%;", "background: transparent;") \
    .replace("font-size: 14px", "font-size: %SIZE%px; font-weight: 600")
SIZES = {"": 15, "large": 30, "huge": 60}
OWN_COLOURS = ("#ffffff", "#16191d")  # nothing asked for, so a note is dark on light pages and light on dark ones
EDGE = (14, 12, 14, 18)  # room round a card for its shadow and close button
TOP = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)


CELLS = re.compile(r"\s*\|?(?:[^|\n]*\|)+[^|\n]*")  # a row of a table, with or without a line at its ends
RULE = re.compile(r"[\s|:+-]*-{2,}[\s|:+-]*")  # what stands under the head of one
BULLET = re.compile(r"\s*(?:[•‣▪●*–-]|(\d{1,2}[.)]))\s+(.+)")
LEAD = re.compile(r"((?:\S+ ){0,3}\S+?:)(?= )")


def in_lines(text: str, letters: QFontMetrics, wide: int) -> str:
    """The text broken between words, so that no line is wider than this unless a single word is."""
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        lines[len(lines) - 1:] = [longer] if not lines[-1] or letters.horizontalAdvance(longer) <= wide else [lines[-1], word]
    return "\n".join(lines)


class Rows(NamedTuple):
    cells: list[list[str]]
    numbers: list[bool]  # for each column, whether it holds numbers, which stand under each other from the right
    lines: int


def table(lines: list[str]) -> Rows | None:
    """The table these lines begin with, if they begin with one: two rows or more with the same number of cells."""
    cells, used = [], 0
    for line in lines:
        if cells and RULE.fullmatch(line):
            used += 1
            continue
        row = [c.strip() for c in line.strip().strip("|").split("|")] if CELLS.fullmatch(line) else []
        if len(row) < 2 or cells and len(row) != len(cells[0]):
            break
        cells.append(row)
        used += 1
    if len(cells) < 2:
        return None
    number = re.compile(r"[-+−]?[^\w\s]?\s?\d[\d.,:\s]*\s?(?:%|[^\W\d]{1,3})?")
    return Rows(cells, [all(number.fullmatch(r[i]) or not r[i] for r in cells[1:]) for i in range(len(cells[0]))], used)


def laid_out(text: str) -> str:
    """The words of a reply set like a printed page: room between lines, points with a hanging indent, their first
    words a little stronger. Only the look is added; whatever is in the text itself is shown as text."""
    def words(line: str, point: bool = False) -> str:
        line = html.escape(line, quote=False)
        bold = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        if point and bold == line:
            bold = LEAD.sub(r"<b>\1</b>", line, count=1) if LEAD.match(line) else line
        return bold.replace("**", "")

    out, gap, lines = [], 0, text.strip().split("\n")
    at = 0
    while at < len(lines):
        line, end = lines[at], at + 1
        if rows := table(lines[at:]):
            out.append(f'<table cellspacing="0" cellpadding="0" style="margin-top:{max(gap, 5) if out else 0}px">' + "".join(
                "<tr>" + "".join(f'<td align="{"right" if rows.numbers[i] else "left"}" style="padding:2px {0 if i == len(row) - 1 else 18}px 3px 0">'
                                 + (f"<b>{words(cell)}</b>" if n == 0 else words(cell)) + "</td>" for i, cell in enumerate(row)) + "</tr>"
                for n, row in enumerate(rows.cells)) + "</table>")
            end, gap = at + rows.lines, 8
        elif not line.strip():
            gap = 10
        elif m := BULLET.fullmatch(line):
            out.append(f'<table cellspacing="0" cellpadding="0" style="margin-top:{max(gap, 5) if out else 0}px"><tr><td width="{22 if m[1] else 16}" style="color:#8d979f">{m[1] or "•"}</td>'
                       f'<td><p style="line-height:128%;margin:0">{words(m[2], True)}</p></td></tr></table>')
            gap = 5
        else:
            head = re.match(r"\s*#{1,4}\s+(.+)", line)
            shown = f"<b>{words(head[1])}</b>" if head else words(line.strip())
            out.append(f'<p style="line-height:132%;margin:{gap if out else 0}px 0 0 0">{shown}</p>')
            gap = 4
        at = end
    return "".join(out)


def place(size: tuple[int, int], target: QRect | None, screen: QRect, taken: list[QRect]) -> tuple[int, int]:
    """A spot beside the target that covers neither it nor another card, if there is one."""
    w, h = size
    if target is None:
        # Down the right-hand side, each below the last.
        x = screen.right() - w - GAP
        below = [r.bottom() + GAP for r in taken if r.right() > x]
        spots = [(x, y) for y in [screen.top() + 60, *below]]
    else:
        cx, cy = target.center().x(), target.center().y()
        spots = [(target.right() + GAP, cy - h // 2), (target.left() - GAP - w, cy - h // 2),
                 (cx - w // 2, target.bottom() + GAP), (cx - w // 2, target.top() - GAP - h)]

    def inside(x, y):
        return (max(screen.left() + 8, min(x, screen.right() - w - 8)),
                max(screen.top() + 8, min(y, screen.bottom() - h - 8)))

    def overlap(spot):
        r = QRect(*spot, w, h)
        return sum((o := r.intersected(t)).width() * o.height() for t in [*taken, *([target] if target else [])]
                   if r.intersects(t))

    return min((inside(*s) for s in spots), key=overlap)


def aside(size: tuple[int, int], busy: QRect | None, screen: QRect, taken: list[QRect], target: QRect | None = None,
          first: tuple[int, int] | None = None) -> tuple[int, int]:
    """A spot out of the way: off the window being worked in if there is room, else in the corner that hides least."""
    w, h = size
    right, bottom = screen.right() - w - GAP, screen.bottom() - h - GAP
    spots = [(right, bottom), (right, screen.top() + 60), (screen.left() + GAP, bottom), (screen.left() + GAP, screen.top() + 60)]
    if first:
        spots.insert(0, first)
    if busy:
        middle = max(screen.top() + 8, min(busy.center().y() - h // 2, bottom))
        spots += [(x, middle) for x in (busy.right() + GAP, busy.left() - GAP - w) if screen.left() <= x <= right + GAP - 8]

    def hidden(spot) -> int:
        r = QRect(*spot, w, h)
        area = lambda t, weight: (o := r.intersected(t)).width() * o.height() * weight if t and r.intersects(t) else 0
        return area(busy, 1) + area(target, 1000) + sum(area(t, 50) for t in taken)

    return min(spots, key=hidden)


SECRET = re.compile(r"\b(type|enter|fill|put|key)\b.*\b(passwords?|passcode|passphrase|pin|otp|cvv|(?:card|account) number|"
                    r"(?:security|verification|one-time|sms) codes?)\b", re.I | re.S)


def screen_at(x: float, y: float):
    """The screen that shows this spot, given in real pixels. Qt places each screen at its real corner
    but measures it in its own scaled units."""
    def away(s) -> float:
        g, k = s.geometry(), s.devicePixelRatio()
        return max(g.left() - x, x - g.left() - g.width() * k + 1, 0) + max(g.top() - y, y - g.top() - g.height() * k + 1, 0)
    return min(QGuiApplication.screens(), key=away)


def logical(x: float, y: float, screen=None) -> tuple[float, float]:
    screen = screen or screen_at(x, y)
    g, k = screen.geometry(), screen.devicePixelRatio()
    return g.left() + (x - g.left()) / k, g.top() + (y - g.top()) / k


class Canvas(QWidget):
    """A see-through sheet over one screen for circles and arrows. The mouse ignores it."""

    def __init__(self, shapes: list[tuple] | None = None) -> None:
        super().__init__(None, TOP | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Flugs drawing")
        self.shapes: list[tuple] = [] if shapes is None else shapes  # kind, place, and for lines (points, closed, colour, "thin" or a colour to fill with)
        self.tone: Callable[[tuple], str] = lambda shape: theme.DRAW[False]
        self.since: Callable[[tuple], float] = lambda shape: 0.0
        self._drawing = QTimer(self, interval=16, timeout=self._go_on)
        self._moving = QTimer(self, interval=40, timeout=self._move)
        self._until = 0.0

    def begin(self) -> None:
        """Draw what is new the way a pen would."""
        if theme.moves():
            self._drawing.start()

    def _share(self, shape: tuple) -> float:
        """How much of it is on the screen by now."""
        if not self._drawing.isActive():
            return 1.0
        t = min(1.0, max(0.02, (time.monotonic() - self.since(shape)) / DRAWN_IN))
        return 1 - (1 - t) ** 3

    def _go_on(self) -> None:
        if all(time.monotonic() - self.since(s) > DRAWN_IN for s in self.shapes):
            self._drawing.stop()
        self.update()

    def set_moving(self) -> None:
        """Arrows and circles that ask for attention do so for a while, then hold still."""
        self._until = time.monotonic() + MOVING_FOR
        self._moving.start()

    def _move(self) -> None:
        moving = [s[1] for s in self.shapes if s[0].endswith("+")]
        if not moving or time.monotonic() > self._until:
            self._moving.stop()
        for rect in moving:
            self.update(rect.translated(-self.pos()).adjusted(-130, -100, 130, 100))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for item in self.shapes:
            shape, rect, *line = item
            share, own = self._share(item), QColor(self.tone(item))
            if line:
                points, closed, colour, *extra = line
                thin, fill = "thin" in extra, next((x for x in extra if x.startswith("#")), "")
                spots = QPolygonF([QPointF(x, y) - QPointF(self.pos()) for x, y in points])
                path = QPainterPath()
                path.addPolygon(spots)
                if closed:
                    path.closeSubpath()
                if fill:
                    p.fillPath(path, QColor(fill))
                self._stroke(p, path, QColor(colour) if colour else own, 1.6 if thin else 3, share)
                continue
            r = QRectF(rect.translated(-self.pos()))
            swing = (1 + math.sin(time.monotonic() * 7)) * 7 if shape.endswith("+") and self._moving.isActive() else 0.0
            shape = shape.rstrip("+")
            if swing:
                r.adjust(-swing, -swing / 2, swing, swing / 2)
            for path in self._arrow(r) if shape == "arrow" else [self._ring(r)]:
                self._stroke(p, path, own, LINE, share)

    @staticmethod
    def _stroke(p: QPainter, path: QPainterPath, colour: QColor, width: float, share: float) -> None:
        """A fine line, with just enough of an edge to be seen on a picture as well."""
        edge = QColor(0, 0, 0, 60) if colour.lightnessF() > 0.45 else QColor(255, 255, 255, 90)
        for c, wide in ((edge, width + 1.6), (colour, width)):
            pen = QPen(c, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            if share < 1:  # one dash as long as what is drawn by now
                long = max(0.01, path.length() / wide)
                pen.setDashPattern([max(0.01, long * share), long * 2])
            p.strokePath(path, pen)

    @staticmethod
    def _ring(r: QRectF) -> QPainterPath:
        """Round the target, starting at the top left like a hand would."""
        r = r.adjusted(-8, -8, 8, 8)
        bend = min(26.0, r.height() / 2)
        path = QPainterPath(QPointF(r.left() + bend, r.top()))
        for corner, to in ((QPointF(r.right(), r.top()), QPointF(r.right(), r.top() + bend)), (QPointF(r.right(), r.bottom()), QPointF(r.right() - bend, r.bottom())),
                           (QPointF(r.left(), r.bottom()), QPointF(r.left(), r.bottom() - bend)), (QPointF(r.left(), r.top()), QPointF(r.left() + bend, r.top()))):
            before = path.currentPosition()
            path.lineTo(QPointF(corner.x() - bend if corner.x() > before.x() else corner.x() + bend if corner.x() < before.x() else corner.x(),
                                corner.y() - bend if corner.y() > before.y() else corner.y() + bend if corner.y() < before.y() else corner.y()))
            path.quadTo(corner, to)
        return path

    def _arrow(self, r: QRectF) -> list[QPainterPath]:
        """One gentle curve that comes in from the side with more room, with an open head."""
        side = 1 if r.center().x() < self.width() / 2 else -1
        down = 1 if r.center().y() < self.height() / 2 else -1
        tip = QPointF(r.right() + 6 if side > 0 else r.left() - 6, r.center().y())
        tail, bend = tip + QPointF(84 * side, 52 * down), tip + QPointF(48 * side, 4 * down)
        shaft = QPainterPath(tail)
        shaft.quadTo(bend, tip)
        angle = math.atan2(bend.y() - tip.y(), bend.x() - tip.x())
        ends = [tip + QPointF(math.cos(angle + s) * 13, math.sin(angle + s) * 13) for s in (0.55, -0.55)]
        head = QPainterPath(ends[0])
        head.lineTo(tip)
        head.lineTo(ends[1])
        return [shaft, head]


def is_emoji(text: str) -> bool:
    return bool(text.strip()) and len(text) <= 12 and all(ord(c) > 0x2000 or c.isspace() for c in text)


def leader(card: QRect, target: QRect) -> list[tuple[int, int]]:
    """The short line that joins a label to what it's about."""
    def nearest(r: QRect, to: QPoint) -> tuple[int, int]:
        return max(r.left(), min(to.x(), r.right())), max(r.top(), min(to.y(), r.bottom()))
    start = nearest(card, target.center())
    return [start, nearest(target, QPoint(*start))]


NARROW, WIDEST = 308, 548  # of a reply. Lines longer than about 75 letters are hard to read


class Card(QWidget):
    def __init__(self, text: str, on_close: Callable[[], None], takes_focus: bool,
                 colours: tuple[str, str] = ("#ffffff", "#16191d"), look: str = "", size: str = "") -> None:
        super().__init__(None, TOP if takes_focus else TOP | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not takes_focus)
        self.setWindowTitle("Flugs question" if takes_focus else "Flugs note")
        self.look, self.size_name, self.text = look, size, text
        self.is_ink = QColor(colours[0]).lightnessF() < 0.5
        points = SIZES[size] * (2 if look == "plain" and size and is_emoji(text) else 1)
        style = CARD if takes_focus else {"label": LABEL, "big": BIG, "plain": PLAIN}.get(look, REPLY)
        for name, value in (("%BACK%", colours[0]), ("%TEXT%", colours[1]), ("%SIZE%", str(points)), ("%ROUND%", str(points)),
                            *(zip(("%SOFT%", "%SOFTER%", "%WARN%"), theme.shades(*colours)))):
            style = style.replace(name, value)
        self.setStyleSheet(style)
        if takes_focus:
            self.setMinimumWidth(190)
            self.setMaximumWidth(360)
        elif not look:
            self.setFixedWidth(308)
        else:
            self.setMaximumWidth(900)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*EDGE)
        frame = QFrame(objectName="mark")
        outer.addWidget(frame)
        self.body = QVBoxLayout(frame)
        self.body.setContentsMargins(*{"label": (12, 5, 12, 6), "plain": (0, 0, 0, 0),
                                       "big": (points, points // 3, points, points // 3)}.get(look, (16, 12, 14, 12)))
        self.body.setSpacing(8)
        self._set = not takes_focus and not look  # as a page and not as plain text
        label = QLabel(laid_out(text) if self._set else text)
        label.setTextFormat(Qt.TextFormat.RichText if self._set else Qt.TextFormat.PlainText)
        label.setOpenExternalLinks(False)
        label.setWordWrap(look not in ("label", "plain") and len(text) > (34 if takes_focus else 0) and not (look == "big" and len(text) < 24))
        if look == "plain":  # readable on dark and light alike
            glow = QGraphicsDropShadowEffect(label, blurRadius=9, xOffset=0, yOffset=0)
            glow.setColor(QColor(colours[0]))
            label.setGraphicsEffect(glow)
        self.scroll = None
        if takes_focus or not look:  # long words scroll, so that a card never outgrows a small screen
            self.scroll = QScrollArea(objectName="long", widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
            self.scroll.setStyleSheet(
                "#long, #long > QWidget > QWidget { background: transparent; }"
                "QScrollBar:vertical { background: transparent; width: 7px; margin: 0; }"
                "QScrollBar::handle:vertical { background: rgba(128, 134, 140, 150); border-radius: 3px; min-height: 24px; }"
                "QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; height: 0; }")
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            self.scroll.setWidget(label)
            self.body.addWidget(self.scroll)
        else:
            self.body.addWidget(label)
        self.label = label
        self.born = time.monotonic()
        self.moved = False  # someone put it where it is, so it stays there
        self.x = QPushButton("✕", self, objectName="x")
        self.x.setToolTip("Close")
        self.x.setFixedSize(20, 20)
        self.x.setVisible(takes_focus)
        self.x.clicked.connect(on_close)
        self._always_x = takes_focus
        self.anchored, self.about = False, None
        self._held: QPoint | None = None  # where it is held while someone drags it

    def _widen(self, highest: int, across: int) -> None:
        """A short answer stays small. A long one, such as a summary, gets wider as far as the screen has room, so that
        it can be read at a glance instead of scrolled. It never gets narrower while it is shown."""
        most = max(NARROW, min(WIDEST, across * 36 // 100))
        steps = [w for w in range(NARROW, most, 48)] + [most]
        comfortable = min(highest, 300)
        wide = next((w for w in steps if self.label.heightForWidth(w - 58) <= comfortable and self.label.minimumSizeHint().width() <= w - 58), most)
        self.setFixedWidth(max(wide, self.width() if self.isVisible() else 0))

    def fit(self, highest: int, across: int = 0) -> None:
        """As tall as its words need, but no taller than this."""
        if self.scroll and not self.look and not self._always_x:
            self.ensurePolished()
            self.label.ensurePolished()
            self._widen(highest, across)
        if self.scroll:
            self.ensurePolished()
            self.label.ensurePolished()  # the real font, or the height is a guess
            if self.label.wordWrap():
                wide = self.width() - 58 if self._set else 302
                tall = self.label.heightForWidth(wide)
            else:
                wide, tall = self.label.sizeHint().width(), self.label.sizeHint().height()
            self.scroll.setMinimumWidth(min(wide, 300))
            self.scroll.setFixedHeight(max(20, min(tall + 2, highest)))
            self.layout().activate()
            self.resize(self.layout().sizeHint().expandedTo(self.minimumSize()))  # adjustSize never goes below 100 pixels
        else:
            self.adjustSize()

    hovered: Callable[[bool], None] = staticmethod(lambda on: None)

    def say(self, text: str) -> None:
        self.text, self.born = text, time.monotonic()
        self.label.setText(laid_out(text) if self._set else text)

    def appear(self) -> None:
        """Readable from the first moment, and settled a tenth of a second later."""
        self._fade = QPropertyAnimation(self, b"windowOpacity", self, duration=120, startValue=0.4, endValue=1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        if not theme.moves():
            self.show()
            return
        self.setWindowOpacity(0.4)
        self.show()
        self._fade.start()

    def vanish(self) -> None:
        """Go quickly and softly. From this moment on it is as good as gone."""
        if not self.isVisible() or not theme.moves():
            self.hide()
            self.deleteLater()
            return
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        win32.see_through(int(self.winId()))
        self._fade = QPropertyAnimation(self, b"windowOpacity", self, duration=110, startValue=self.windowOpacity(), endValue=0.0)
        self._fade.finished.connect(self.deleteLater)
        self._fade.start()

    def paintEvent(self, e) -> None:
        if self.look == "plain":
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, top, right, bottom = EDGE
        body = QRectF(self.rect()).adjusted(left, top, -right, -bottom)
        bend = {"label": 15, "big": SIZES[self.size_name]}.get(self.look, 14)
        p.setPen(Qt.PenStyle.NoPen)
        for spread in range(1, 11):  # a soft shadow that falls downwards
            p.setBrush(QColor(0, 0, 0, max(1, (11 - spread) // 3)))
            p.drawRoundedRect(body.adjusted(-spread, 3 - spread, spread, 3 + spread), bend + spread, bend + spread)
        p.setBrush(QColor(255, 255, 255, 56) if self.is_ink else QColor(0, 0, 0, 30))  # a hair line, so that it has an edge on its own colour too
        p.drawRoundedRect(body.adjusted(-0.8, -0.8, 0.8, 0.8), bend + 0.8, bend + 0.8)

    def lasts(self) -> float:
        """Seconds it is worth keeping once the work is done. Long enough to read twice; a long answer stays, because it
        may be needed beside the work, and so does anything someone has put somewhere."""
        words = len(self.text.split())
        if self.moved or not self.look and (words > 25 or self.text.count("\n") > 1):
            return math.inf
        return POINTED_FOR if self.look or self.anchored else 12 + 0.5 * words

    def to_newest(self) -> None:
        if self.scroll:
            bar = self.scroll.verticalScrollBar()
            QTimer.singleShot(0, bar, lambda: bar.setValue(bar.maximum()))  # once it knows how long it is

    def enterEvent(self, e) -> None:
        self.hovered(True)  # a countdown waits while they are on its card
        self.x.show()
        self.x.raise_()

    def mousePressEvent(self, e) -> None:
        self._held = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e) -> None:
        if self._held is not None:
            self.move(e.globalPosition().toPoint() - self._held)
            self.moved = True

    def mouseReleaseEvent(self, e) -> None:
        self._held = None

    def leaveEvent(self, e) -> None:
        self.hovered(False)
        self.x.setVisible(self._always_x)


class Countdown(QWidget):
    """A small ring that runs out."""

    def __init__(self, over: Callable[[int], None]) -> None:
        super().__init__()
        self.setFixedSize(18, 18)
        self.over, self.seconds, self._begun = over, 0.0, 0.0
        self.timer = QTimer(self, interval=16, timeout=self._tick)

    def run(self, seconds: float) -> None:
        """0 stands still, with the line full again. `over` hears the seconds left, or -1 while it stands still."""
        self.seconds, self._begun = seconds, time.monotonic()
        self.timer.start() if seconds else self.timer.stop()
        self._tick()

    def left(self) -> float:
        return max(0.0, self.seconds - (time.monotonic() - self._begun))

    def _tick(self) -> None:
        self.over(math.ceil(self.left()) if self.seconds else -1)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink, ring = self.palette().windowText().color(), QRectF(2, 2, 14, 14)
        pale = QColor(ink)
        pale.setAlphaF(0.22)
        p.setPen(QPen(pale, 2))
        p.drawEllipse(ring)
        p.setPen(QPen(ink, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(ring, 90 * 16, round(360 * 16 * (self.left() / self.seconds if self.seconds else 1)))


class Flash(QWidget):
    """Briefly outlines a button that was pressed without moving the mouse."""

    def __init__(self) -> None:
        super().__init__(None, TOP | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Flugs press")
        win32.hide_from_capture(int(self.winId()))
        self.timer = QTimer(self, interval=16, timeout=self._tick)
        self._begun = 0.0

    LASTS = 0.5

    def _tick(self) -> None:
        if time.monotonic() - self._begun >= self.LASTS:
            self.timer.stop()
            self.hide()
        self.update()

    def _start(self, rect: QRect) -> None:
        self._begun = time.monotonic()
        self.setGeometry(rect)
        self.show()
        self.update()
        self.timer.start()

    def _left(self) -> float:
        """From 1 when it begins to 0 when it's over."""
        return max(0.0, 1 - (time.monotonic() - self._begun) / self.LASTS)

    def around(self, rect: QRect) -> None:
        self._start(rect.adjusted(-5, -5, 5, 5))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(min(1.0, self._left() * 3))
        p.setPen(QPen(ACCENT, 2.2))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 8, 8)


class Tap(Flash):
    """A ring that spreads from the spot where the mouse clicks."""

    LASTS = 0.3

    def at(self, spot: QPoint) -> None:
        self._start(QRect(spot.x() - 32, spot.y() - 32, 64, 64))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        left = self._left()
        p.setOpacity(left)
        reach = 9 + 16 * (1 - left * left)
        for colour, width in ((QColor(0, 0, 0, 50), 3.4), (ACCENT, 2)):
            p.setPen(QPen(colour, width))
            p.drawEllipse(QPointF(32, 32), reach, reach)


class DrawingX(QPushButton):
    """The close button that appears when the mouse is over a drawing."""

    def __init__(self) -> None:
        super().__init__("✕")
        self.setWindowFlags(TOP | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Flugs close drawing")
        self.setFixedSize(22, 22)
        self.setStyleSheet("background: #111417; color: #ffffff; border: 1px solid #5b646c; font-size: 10px;")
        win32.hide_from_capture(int(self.winId()))


def page_name(hwnd: int) -> str:
    """The title of a window without what changes in it by itself, such as the number of new messages or a mark for unsaved."""
    return re.sub(r"[\d*●•()\[\]\s]+", " ", win32.describe(hwnd).title).strip()


class Marks:
    def __init__(self, answer: Callable[[str], None]) -> None:
        self.answer = answer
        self.colours = OWN_COLOURS
        self.dark = theme.dark()  # what Windows is set to, for when it isn't known what is behind a note
        self.behind: Callable[[QRect], float | None] = lambda place_: None  # how bright the screen is there, from 0 to 1
        self._tones: dict[int, str] = {}  # the colour of each circle and arrow
        self._x: DrawingX | None = None
        self._under: tuple | None = None  # the drawing the mouse is over
        self._hover = QTimer(interval=120, timeout=self._watch_mouse)
        self.canvas: Canvas | None = None
        self._drawn: dict[int, float] = {}  # since when each drawing is up
        self._sheets: dict[str, Canvas] = {}  # one more for every other screen, showing the same shapes
        self.home: Callable[[], object] = QGuiApplication.primaryScreen  # where a card goes that isn't about any one spot
        self.anchors: list[Anchor] = []  # what has to stay on something in a window
        self._finder = Finder()
        self._track = QTimer(interval=30, timeout=self.track)
        self._tap: Tap | None = None
        self.reviewed: Card | None = None  # what is about to be sent, deleted or paid
        self._outline: Flash | None = None
        self.decide: Callable[[bool], None] = lambda yes: None
        self.hovering: Callable[[bool], None] = lambda on: None
        self.work: Callable[[], tuple | None] = lambda: None  # the window being worked in, which cards keep clear of
        self._flash: Flash | None = None
        self.notes: list[tuple[Card, tuple | None]] = []  # card and the drawing it explains
        self.named: dict[str, tuple[Card | None, tuple | None]] = {}  # what can be changed or removed on its own
        self.gone: Callable[[str], None] = lambda name: None  # something with a name went away by itself, or with its ✕
        self.question: Card | None = None
        self.go = ""  # what the button on the last card says
        self._asked_in: tuple[int, str] | None = None  # the window and page a question was about
        self._passed = 0.0  # since when that is gone
        self.field: QLineEdit | None = None

    def _cards(self) -> list[Card]:
        return [c for c, _ in self.notes] + [c for c in (self.question, self.reviewed) if c]

    def make_way(self) -> None:
        """When the work moves underneath a card that isn't about one spot, move the card to where it's clear."""
        busy = self._logical(self.work())
        if not busy:
            return
        for card in self._cards():
            if card is self.reviewed and card.about:
                continue  # it belongs beside its button. Jumping to a corner halfway looked like a second countdown
            if card.moved or not card.isVisible() or card.look or (card not in (self.question, self.reviewed) and card.anchored):
                continue
            here = card.geometry()
            if here.contains(QCursor.pos()) or card is self.question and self.field and self.field.text():
                continue  # it is being used
            area = (QGuiApplication.screenAt(here.center()) or self.home()).availableGeometry()
            others = [c.geometry() for c in self._cards() if c is not card]
            spot = QPoint(*aside((here.width(), here.height()), busy, area, others, card.about, first=(here.x(), here.y())))
            hides = lambda r: (o := r.intersected(busy)).width() * o.height() if r.intersects(busy) else 0
            if hides(QRect(spot, here.size())) < hides(here) * 0.5:  # not for a sliver
                card.move(spot)

    def _on_dark(self, place_: QRect | None) -> bool:
        bright = self.behind(place_) if place_ else None
        return self.dark if bright is None else bright < 0.45

    def _paint(self, place_: QRect | None) -> tuple[str, str]:
        """Back and text of a note: what was asked for, or whatever stands out there."""
        return self.colours if tuple(self.colours) != OWN_COLOURS else theme.PAPER if self._on_dark(place_) else theme.INK

    def handles(self) -> list[int]:
        """Windows the agent's own clicks must pass through."""
        return [int(c.winId()) for c in self._cards()] + ([int(self._x.winId())] if self._x else [])

    def _logical(self, rect) -> QRect | None:
        if not rect:
            return None
        left, top, right, bottom = rect
        screen = screen_at((left + right) / 2, (top + bottom) / 2)
        (x, y), k = logical(left, top, screen), screen.devicePixelRatio()
        return QRect(round(x), round(y), max(1, round((right - left) / k)), max(1, round((bottom - top) / k)))

    def _put(self, card: Card, target: QRect | None, out_of_the_way: bool = False) -> None:
        others = [c.geometry() for c in self._cards() if c is not card]
        area = (QGuiApplication.screenAt(target.center()) if target else None) or self.home()
        area = area.availableGeometry()
        card.fit(area.height() * 45 // 100, area.width())
        w, h = card.width(), card.height()
        if out_of_the_way:
            spot = QPoint(*aside((w, h), self._logical(self.work()), area, others, target))
        elif card.look == "plain" and target:  # right on the spot
            spot = target.center() - QPoint(w // 2, h // 2)
        elif card.size_name and not target:
            spot = QPoint(area.center().x() - w // 2, area.top() + area.height() * 2 // 5 - h // 2)
        elif target:
            spot = QPoint(*place((w, h), target, area, others))
        else:
            spot = QPoint(*aside((w, h), self._logical(self.work()), area, others, first=place((w, h), None, area, others)))
        card.move(spot)
        win32.hide_from_capture(int(card.winId()))
        card.appear()

    def _sheet(self, shapes: list | None = None) -> Canvas:
        sheet = Canvas(shapes)
        sheet.tone = lambda shape: self._tones.get(id(shape), theme.DRAW[self.dark])
        sheet.since = lambda shape: self._drawn.get(id(shape), 0.0)
        return sheet

    def _draw(self) -> None:
        if self.canvas is None:
            self.canvas = self._sheet()
            win32.hide_from_capture(int(self.canvas.winId()))
        main = QGuiApplication.primaryScreen()
        around = [s[1].adjusted(-100, -70, 100, 70) for s in self.canvas.shapes]
        for name in set(self._sheets) - {s.name() for s in QGuiApplication.screens()}:
            self._sheets.pop(name).deleteLater()  # unplugged
        for screen in QGuiApplication.screens():
            place_ = screen.geometry()
            wanted = any(place_.intersects(r) for r in around)
            if screen is main:
                sheet = self.canvas
            elif (sheet := self._sheets.get(screen.name())) is None:
                if not wanted:
                    continue
                sheet = self._sheets[screen.name()] = self._sheet(self.canvas.shapes)
                win32.hide_from_capture(int(sheet.winId()))
            sheet.setGeometry(place_)
            sheet.setVisible(wanted)
            sheet.update()
        if self.canvas.shapes:
            if self._x is None:
                self._x = DrawingX()
                self._x.clicked.connect(self._close_drawing)
            self._hover.start()
        else:
            self._hover.stop()
            self._under = None
            if self._x:
                self._x.hide()

    def refit(self) -> None:
        """Bring back any card that was on a screen that is gone."""
        for card in [c for c, _ in self.notes] + ([self.question] if self.question else []):
            if not QGuiApplication.screenAt(card.geometry().center()):
                self._put(card, None)
        if self.canvas:
            self._draw()

    def remove(self, name: str) -> QPoint | None:
        """Take one named item off the screen. Says where its card was."""
        card, drawing = self.named.pop(name, (None, None))
        spot = card.pos() if card else None
        if card:
            self._close(card)
        elif drawing and self.canvas:
            self._let_go(None, drawing)
            if drawing in self.canvas.shapes:
                self.canvas.shapes.remove(drawing)
                self._draw()
        return spot

    def draw(self, points: list[tuple[int, int]], closed: bool, colour: str, fill: str = "", name: str = "") -> None:
        self.remove(name)
        screen = screen_at(*points[0])
        spots = [logical(x, y, screen) for x, y in points]
        xs, ys = [x for x, _ in spots], [y for _, y in spots]
        place_ = QRect(round(min(xs)), round(min(ys)), max(1, round(max(xs) - min(xs))), max(1, round(max(ys) - min(ys))))
        drawing = ("line", place_, spots, closed, colour, *([fill] if fill else []))
        self._add(drawing)
        if name:
            self.named[name] = None, drawing

    def _add(self, drawing: tuple) -> None:
        if self.canvas is None:
            self._draw()
        self.canvas.shapes.append(drawing)
        self._drawn.pop(id(drawing), None)  # an older one that is gone may have had the same
        self._drawn = {id(s): self._drawn.get(id(s), time.monotonic()) for s in self.canvas.shapes}
        self._tones = {id(s): self._tones[id(s)] for s in self.canvas.shapes if id(s) in self._tones and s is not drawing}
        self._tones[id(drawing)] = theme.DRAW[self._on_dark(drawing[1].adjusted(-12, -12, 12, 12))]
        self._draw()
        for sheet in (self.canvas, *self._sheets.values()):
            sheet.begin()

    def tidy(self, since: float, last_touch: float) -> None:
        """Take away what has done its job. The clock runs from the end of the work, and stands still while the person
        is away: nothing goes before they have come back to it."""
        now = time.monotonic()
        if now - last_touch > 30:
            return
        for card, _ in list(self.notes):
            if card.isVisible() and now - max(card.born, since) > card.lasts() and not card.geometry().contains(QCursor.pos()):
                self._close(card)
        with_card = [d for _, d in self.notes if d]
        for shape in [s for s in (self.canvas.shapes if self.canvas else []) if s not in with_card]:
            if now - max(self._drawn.get(id(shape), now), since) > POINTED_FOR:
                self._drop(shape)
        for a in [a for a in self.anchors if not win32.user32.IsWindow(a.hwnd)]:  # the window it was about has been closed
            self._close(a.card) if a.card else self._drop(a.drawing)

    def outgrown(self, since: float) -> None:
        """Work on something new has begun, so an answer from before `since` has had its time; it can still be read under Activity.
        What someone has moved to a place of their own stays, and so does one they have the mouse on, and what has a name, such as a score."""
        kept = [card for name, (card, _) in self.named.items() if card and name != ANSWER]
        for card, _ in list(self.notes):
            if card.born <= since and card not in kept and not card.moved and not card.geometry().contains(QCursor.pos()):
                self._close(card)
        kept_too = [d for _, d in self.notes if d] + [d for name, (_, d) in self.named.items() if d and name != ANSWER]
        for shape in [s for s in (self.canvas.shapes if self.canvas else []) if s not in kept_too]:
            if self._drawn.get(id(shape), since + 1) <= since:
                self._drop(shape)

    def used(self, spot: QPoint) -> None:
        """What was pointed at has been clicked, so nobody needs to be shown it any more."""
        for shape in [s for s in (self.canvas.shapes if self.canvas else []) if s[0].rstrip("+") in ("circle", "arrow")]:
            if shape[1].adjusted(-6, -6, 6, 6).contains(spot):
                card = next((c for c, d in self.notes if d is shape), None)
                self._close(card) if card else self._drop(shape)

    def _drop(self, shape: tuple | None) -> None:
        """Take away a drawing that has no card."""
        for name in [k for k, (_, d) in self.named.items() if d is shape]:
            del self.named[name]
            self.gone(name)
        self._let_go(None, shape)
        if shape in self.canvas.shapes:
            self.canvas.shapes.remove(shape)
            self._draw()

    def _watch_mouse(self) -> None:
        spot = QCursor.pos()
        if win32.user32.GetAsyncKeyState(2 if win32.user32.GetSystemMetrics(23) else 1) & 0x8001:
            self.used(spot)
            if not self.canvas.shapes:
                return
        if self._under and self._x.isVisible() and self._x.geometry().adjusted(-6, -6, 6, 6).contains(spot):
            return
        self._under = next((s for s in reversed(self.canvas.shapes)
                            if s[-1] != "thin" and s[1].adjusted(-14, -14, 14, 14).contains(spot)), None)
        if self._under:
            corner = self._under[1].topLeft()
            self._x.move(corner.x() - 24, corner.y() - 24)
        self._x.setVisible(self._under is not None)

    def _close_drawing(self) -> None:
        shape = self._under
        if not shape:
            return
        card = next((c for c, d in self.notes if d is shape), None)
        if card:
            self._close(card)
        elif shape in self.canvas.shapes:
            self._drop(shape)

    def note(self, text: str, rect=None, shape: str = "", size: str = "", plain: bool = False,
             name: str = "", moving: bool = False, about: tuple | None = None) -> None:
        old, its_drawing = self.named.get(name, (None, None)) if name else (None, None)
        if old and not rect and old.isVisible() and old.text == text:
            return  # it already says this
        if old and text and not (rect or size or plain or old.look or its_drawing) and old.isVisible():
            self._reword(old, text)  # the same card, so that nothing flickers
            return
        was_moved = bool(old and old.moved)
        before = self.remove(name) if name else None
        target = self._logical(rect)
        drawing = (shape + "+" * moving, target) if shape and target else None
        if drawing:
            self._add(drawing)
            if moving:
                for sheet in (self.canvas, *self._sheets.values()):
                    sheet.set_moving()
        card = None
        if text:
            look = "plain" if plain or size and is_emoji(text) else "big" if size else \
                "label" if target and len(text) <= SHORT and "\n" not in text else ""
            if size and not target:  # the next big words take the place of the last
                for old in [c for c, _ in self.notes if c.size_name and c.at_centre]:
                    self._close(old)
            card = Card(text, lambda: self._close(card), takes_focus=False, colours=self._paint(self._about_there(target)), look=look, size=size)
            card.at_centre = bool(size) and not target
            card.anchored = target is not None
            self.notes.append((card, drawing))
            self._put(card, target)
            if name and before:
                card.to_newest()
            if before and not target:
                area = (QGuiApplication.screenAt(before) or self.home()).availableGeometry()  # new words, same place
                card.move(before.x(), max(area.top() + 8, min(before.y(), area.bottom() - card.height() - 8)))
                card.moved = was_moved
            if look == "label" and not drawing:
                ends = leader(self._body(card), target)
                drawing = ("line", QRect(QPoint(*ends[0]), QPoint(*ends[1])).normalized(), ends, False, "", "thin")
                self.notes[-1] = card, drawing
                self._add(drawing)
            loose = [c for c, _ in self.notes if not c.anchored]  # what stands beside something was asked for there, and none of it may go missing
            if len(loose) > MAX_NOTES:
                self._close(loose[0])
        if name and (card or drawing):
            self.named[name] = card, drawing
        self._anchor(about, target, card, drawing)

    def _reword(self, card: Card, text: str) -> None:
        area = (QGuiApplication.screenAt(card.geometry().center()) or self.home()).availableGeometry()
        card.say(text)
        card.fit(area.height() * 45 // 100, area.width())
        card.move(max(area.left() + 8, min(card.pos().x(), area.right() - card.width() - 8)), max(area.top() + 8, min(card.pos().y(), area.bottom() - card.height() - 8)))
        card.to_newest()

    def _close(self, card: Card) -> None:
        for name in [k for k, v in self.named.items() if v[0] is card]:
            self.gone(name)
        self.named = {k: v for k, v in self.named.items() if v[0] is not card}
        for item in [n for n in self.notes if n[0] is card]:
            self.notes.remove(item)
            self._let_go(card, item[1])
            if item[1] and self.canvas and item[1] in self.canvas.shapes:
                self.canvas.shapes.remove(item[1])
                self._draw()
        card.vanish()

    def _about_there(self, target: QRect | None) -> QRect | None:
        """Roughly where a note about this will be, to see what is behind it."""
        return target.adjusted(-60, -30, 200, 60) if target else self._logical(self.work())

    def ask(self, text: str, options: list[str], rect=None) -> None:
        self.close_question()
        secret = bool(SECRET.search(text))
        if secret and not options:
            options = ["Done, carry on"]
        card = Card(text, self.close_question, takes_focus=True, colours=self._paint(self._about_there(self._logical(rect))))
        card.label.setStyleSheet("font-weight: 600")
        line, wide = None, 0
        for option in options:  # side by side while they fit
            b = QPushButton(option, card)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, o=option: self._reply(o))
            b.ensurePolished()  # measured in the letters it will be drawn with
            if b.fontMetrics().horizontalAdvance(option) + 40 > 300:  # whole, on as many lines as it takes
                b.setText(in_lines(option, b.fontMetrics(), 260))
                b.setAccessibleName(option)
                b.setStyleSheet("text-align: left")
            need = max(b.fontMetrics().horizontalAdvance(part) for part in b.text().split("\n")) + 40
            if line is None or wide + need > 300:
                line, wide = QHBoxLayout(), 0
                line.setSpacing(6)
                line.setAlignment(Qt.AlignmentFlag.AlignLeft)
                card.body.addLayout(line)
            line.addWidget(b)
            wide += need
        self.field = None
        if not secret:  # what is typed here goes to the model
            self.field = QLineEdit(placeholderText="Or type an answer…" if options else "Type your answer…")
            self.field.returnPressed.connect(lambda: self._reply(self.field.text()))
            row = QHBoxLayout()
            row.addWidget(self.field)
            card.body.addLayout(row)
        self.question = card
        self._asked_in, self._passed = None, 0.0
        card.about = self._logical(rect)
        self._put(card, card.about, out_of_the_way=True)
        # Focus is left where it is: the person may be typing something else when this appears.

    def question_over(self, front: int, last_touch: float) -> bool:
        """Whether a question has outlived what it was about: its window was closed, another page came up in it, or
        nobody has answered for two minutes although they were there. The bar still says what was asked."""
        card, now = self.question, time.monotonic()
        if not card or card.moved or self.field and self.field.text() or card.geometry().contains(QCursor.pos()):
            return False
        if not self._asked_in:
            self._asked_in = (front, page_name(front)) if front else None
        elif not win32.user32.IsWindow(self._asked_in[0]) or page_name(self._asked_in[0]) != self._asked_in[1]:
            self._passed = self._passed or now
            return now - self._passed > 1.0  # a title may change for a moment while a page loads
        else:
            self._passed = 0.0
        return now - card.born > POINTED_FOR and now - last_touch < 30

    def _reply(self, text: str) -> None:
        if text.strip():
            self.answer(text.strip())  # while the question is still there, so that its choices are known as such
            self.close_question()

    def prepare(self) -> None:
        """Draw one of each kind of thing unseen, so that the first real one is as quick as the next: fonts and styles load once."""
        self.behind(QGuiApplication.primaryScreen().geometry().adjusted(0, 0, -100, -100))
        card = Card("Sending in 3…", lambda: None, takes_focus=True, colours=self._paint(None))
        ring = Countdown(lambda left: None)
        for w in (ring, QPushButton("Send now", objectName="quiet"), QPushButton("Cancel"), QLabel("“Send”", objectName="small"), QLabel("⚠", objectName="careful")):
            card.body.addWidget(w)
        card.winId()
        card.grab()
        card.deleteLater()

    def review(self, kind: str, reason: str, rect, seconds: float, warning: str = "") -> None:
        """What is about to be sent, deleted or paid, with a few seconds to cancel."""
        self.close_review()
        doing, now = {"delete": ("Deleting", "Delete now"), "pay": ("Paying", "Pay now"), "run": ("Running", "Run now"), "allow": ("Allowing", "Allow now"),
                      "submit": ("Submitting", "Submit now") if not (m := re.search(r"“(approve|reject|book|register|reserve)\b", reason, re.I)) else
                      {"approve": ("Approving", "Approve now"), "reject": ("Rejecting", "Reject now"), "book": ("Booking", "Book now"), "register": ("Registering", "Register now"),
                       "reserve": ("Reserving", "Reserve now")}[m[1].lower()],
                      "agree": ("Accepting", "Accept now"), "install": ("Installing", "Install now"), "share": ("Giving access", "Go ahead"), "connect": ("Connecting", "Connect now"),
                      "subscribe": ("Unsubscribing", "Unsubscribe now") if re.search("unsubscribe", reason, re.I) else ("Subscribing", "Subscribe now"),
                      "power": ("Restarting", "Restart now") if re.search(r"restart|reboot|\s[-/]r\b", reason, re.I) else ("Signing out", "Sign out now") if re.search(r"sign out|log ?off|\s[-/]l\b", reason, re.I)
                      else ("Going to sleep", "Sleep now") if "sleep" in reason else ("Shutting down", "Shut down now")}.get(kind, ("Sending", "Send now"))
        self.go = now  # saying what is on the button means the same as pressing it
        target = self._logical(rect)
        card = Card("", lambda: self.decide(False), takes_focus=True, colours=self._paint(self._about_there(target)))
        card.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)  # the button to press keeps the keyboard
        card.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.countdown = Countdown(lambda left: card.say(f"{doing} in {left}…" if left > 0 else f"{doing} on hold" if left else f"{doing}…"))
        words = re.sub(r"^(?:Click|Press|Run) ", "", reason)
        # A long path or address has nowhere to break, and its end would be cut off at the edge of the card
        what = QLabel(re.sub(r"(\S{30})(?=\S)", "\\1\u200b", words[:700] + "…" * (len(words) > 700)), objectName="small")
        what.setTextFormat(Qt.TextFormat.PlainText)
        what.setWordWrap(True)
        card.body.setContentsMargins(14, 9, 9, 10)
        card.body.setSpacing(5)
        row = QHBoxLayout()  # one line: the ring, what happens, and the two answers
        row.setSpacing(6)
        card.body.removeWidget(card.scroll)
        card.scroll.hide()
        card.label = QLabel(card.scroll.takeWidget().text())
        card.label.setStyleSheet("font-weight: 600")
        card.label.setMinimumWidth(card.label.fontMetrics().horizontalAdvance(f"{doing} on hold") + 26)
        card.scroll = None
        card._always_x = False
        card.x.hide()
        row.addWidget(self.countdown)
        row.addSpacing(3)
        row.addWidget(card.label)
        row.addStretch()
        for text, yes in ((now, True), ("Cancel", False)):
            b = QPushButton(text, objectName="quiet" if yes else "")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, yes=yes: self.decide(yes))
            row.addWidget(b)
        card.body.addLayout(row)
        card.body.addWidget(what)
        if warning:
            careful = QLabel(f"⚠ {warning[:1].upper()}{warning[1:200]}", objectName="careful")
            careful.setTextFormat(Qt.TextFormat.PlainText)
            careful.setWordWrap(True)
            card.body.addWidget(careful)
        card.setMaximumWidth(380)
        card.ensurePolished()
        what.ensurePolished()  # the real font, or the height is a guess
        room = 380 - 28 - EDGE[0] - EDGE[2]
        if (tall := what.heightForWidth(room)) > 3 * what.fontMetrics().lineSpacing():  # a long command is shown to its end
            card.setFixedWidth(380)
            what.setMinimumHeight(tall)
        card.hovered = self.hovering
        self.countdown.run(seconds)
        self.reviewed = card
        card.about = self._logical(rect)
        self._put(card, card.about, out_of_the_way=not target)
        if rect:
            self._outline = self._outline or Flash()
            self._outline.LASTS = 1e9
            self._outline.around(card.about)

    def close_review(self) -> None:
        card, self.reviewed = self.reviewed, None
        if card:
            self.countdown.timer.stop()
            self.hovering(False)
            self._close(card)
        if self._outline:
            self._outline.hide()
            self._outline.timer.stop()

    def close_question(self) -> None:
        if self.question:
            self.question.vanish()
            self.question = self.field = None

    def _body(self, card: Card) -> QRect:
        left, top, right, bottom = EDGE
        return card.geometry().adjusted(left, top, -right, -bottom)

    def _anchor(self, about: tuple | None, target: QRect | None, card: Card | None, drawing: tuple | None) -> None:
        if about and target and (card or drawing) and belongs(about[0], about[3]):
            self.anchors.append(Anchor(*about, target=target, card=card, drawing=drawing))
            self._anchors_changed()

    def _anchors_changed(self) -> None:
        self._finder.watch(self.anchors)
        self._track.start() if self.anchors else self._track.stop()

    def _let_go(self, card: Card | None, drawing: tuple | None) -> None:
        left = [a for a in self.anchors if not (card and a.card is card or drawing and a.drawing is drawing)]
        if len(left) != len(self.anchors):
            self.anchors = left
            self._anchors_changed()

    def track(self) -> None:
        """Move what is anchored along with its window, and put it away while its place can't be seen."""
        changed = False
        for a in self.anchors:
            rect = a.now()
            target = self._logical(rect)
            if (target is None) != a.hidden:
                a.hidden, changed = target is None, True
                if a.card:
                    a.card.setVisible(not a.hidden)
                if a.drawing and a.hidden and a.drawing in self.canvas.shapes:
                    self.canvas.shapes.remove(a.drawing)
                elif a.drawing and not a.hidden:
                    self.canvas.shapes.append(a.drawing)
            if target and target != a.target:
                changed = True
                self._shift(a, target)
        if changed and self.canvas:
            self._draw()

    def _shift(self, a: Anchor, target: QRect) -> None:
        by, a.target = target.center() - a.target.center(), target
        if a.card and not a.card.moved:
            area = (QGuiApplication.screenAt(target.center()) or self.home()).availableGeometry()
            spot = a.card.pos() + by
            a.card.move(max(area.left(), min(spot.x(), area.right() - a.card.width())),
                        max(area.top(), min(spot.y(), area.bottom() - a.card.height())))
        if not a.drawing:
            return
        if a.drawing[-1] == "thin":
            ends = leader(self._body(a.card), target)
            new = ("line", QRect(QPoint(*ends[0]), QPoint(*ends[1])).normalized(), ends, *a.drawing[3:])
        else:
            new = (a.drawing[0], target)
        old, a.drawing = a.drawing, new
        self._drawn[id(new)] = self._drawn.pop(id(old), time.monotonic())
        if tone := self._tones.pop(id(old), ""):
            self._tones[id(new)] = tone
        if old in self.canvas.shapes:
            self.canvas.shapes[self.canvas.shapes.index(old)] = new
        self.notes = [(c, new if d is old else d) for c, d in self.notes]
        self.named = {k: (c, new if d is old else d) for k, (c, d) in self.named.items()}
        self._under = new if self._under is old else self._under

    def tap(self, x: int, y: int) -> None:
        self._tap = self._tap or Tap()
        self._tap.at(QPoint(*(round(v) for v in logical(x, y))))
        self.used(QPoint(*(round(v) for v in logical(x, y))))

    def flash(self, rect) -> None:
        self._flash = self._flash or Flash()
        self._flash.around(self._logical(rect))

    def clear(self) -> None:
        self.close_question()
        for card, _ in list(self.notes):
            self._close(card)
        self.named.clear()
        self.anchors = []
        self._anchors_changed()
        if self.canvas:
            self.canvas.shapes.clear()
            self._draw()
