"""Draws the pictures in the README: Flugs's real windows, off screen, over made-up programs with made-up people.

    .venv\\Scripts\\python docs/draw_pictures.py            all of them, into docs/pictures
    .venv\\Scripts\\python docs/draw_pictures.py demo       only the ones named: demo, cards, banner

Nothing on the real screen is read or shown, and nothing is clicked or typed.
"""
import json
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDE, HIGH = 800, 500  # of the pretend screen
SCREEN = Path(tempfile.mkdtemp()) / "screen.json"
SCREEN.write_text(json.dumps({"screens": [{"name": "pretend", "x": 0, "y": 0, "width": WIDE, "height": HIGH, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}), "ascii")
os.chdir(SCREEN.parent)  # Qt splits this setting at every colon, and a full path has one
os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=screen.json"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))
sys.path.insert(0, str(HERE.parent))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from flugs import cursor, marks, theme, ui, win32  # noqa: E402
from flugs.agent import IDLE, REVIEW, WORKING  # noqa: E402
from flugs.config import Settings  # noqa: E402

OUT = HERE / "pictures"
FACE = ["Segoe UI Variable Text", "Segoe UI"]
Settings.save = lambda self: None
theme.dark, theme.moves = (lambda: False), (lambda: True)
cursor.show = lambda on: None
win32.activate = lambda *a, **k: True
marks.Marks._on_dark = lambda self, place: False
ui.Overlay._call_over = ui.Overlay._needs_them = lambda self, *a, **k: None


def font(size: float, bold: bool = False) -> QFont:
    f = QFont(FACE)
    f.setPixelSize(round(size))
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def text(p: QPainter, at: QRectF, words: str, size: float = 13, colour: str = "#20252b", bold: bool = False, how=Qt.AlignmentFlag.AlignLeft) -> None:
    p.setFont(font(size, bold))
    p.setPen(QColor(colour))
    p.drawText(at, int(how | Qt.TextFlag.TextWordWrap), words)


def box(p: QPainter, r: QRectF, fill: str, round_: float = 8, line: str = "") -> None:
    p.setPen(QPen(QColor(line), 1) if line else Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill))
    p.drawRoundedRect(r, round_, round_)


def desk(p: QPainter) -> None:
    sky = QLinearGradient(0, HIGH, WIDE, 0)
    sky.setColorAt(0, QColor("#1d2140"))
    sky.setColorAt(1, QColor("#5b66b8"))
    p.fillRect(QRectF(0, 0, WIDE, HIGH), sky)


def window(p: QPainter, r: QRectF, title: str) -> None:
    for i in range(14, 0, -2):
        box(p, r.adjusted(-i, -i + 5, i, i + 5), "#07000000", 12 + i)
    box(p, r, "#ffffff", 10)
    whole = QPainterPath()
    whole.addRoundedRect(r, 10, 10)
    p.save()
    p.setClipPath(whole)
    p.fillRect(QRectF(r.x(), r.y(), r.width(), 40), QColor("#eef1f4"))
    p.restore()
    text(p, QRectF(r.x() + 16, r.y() + 11, 300, 20), title, 12.5, "#4c555e")
    p.setPen(QPen(QColor("#6b747c"), 1.1))
    x, y = r.right() - 22, r.y() + 20
    p.drawLine(QPointF(x - 4, y - 4), QPointF(x + 4, y + 4))
    p.drawLine(QPointF(x - 4, y + 4), QPointF(x + 4, y - 4))
    p.drawLine(QPointF(x - 34, y), QPointF(x - 26, y))


MAIL = QRectF(60, 84, 680, 388)  # drawn DOWN lower, so that the bar has room above it
DOWN = 18
SEND = QRect(632, 422, 76, 30)
REPLY = QRectF(246, 300, 474, 164)


def mail(p: QPainter, written: str, sent: bool, clock: float) -> None:
    window(p, MAIL, "Mail")
    side = QRectF(MAIL.x(), MAIL.y() + 40, 170, MAIL.height() - 40)
    for i, (who, about) in enumerate((("Maya Lind", "Dinner on Friday"), ("Library", "Your book is due"), ("Omar Reyes", "Photos of the trip"), ("Cinema", "Your two tickets"))):
        r = QRectF(side.x() + 8, side.y() + 10 + i * 56, side.width() - 16, 50)
        if not i:
            box(p, r, "#eceefa", 8)
        text(p, r.adjusted(12, 7, -6, 0), who, 13, bold=not i)
        text(p, r.adjusted(12, 26, -6, 0), about, 11.5, "#6b747c")
    p.setPen(QPen(QColor("#e4e8eb"), 1))
    p.drawLine(QPointF(side.right(), side.y()), QPointF(side.right(), MAIL.bottom()))
    x = side.right() + 16
    text(p, QRectF(x, 144, 460, 24), "Dinner on Friday", 17, bold=True)
    text(p, QRectF(x, 174, 460, 20), "Maya Lind", 12.5, "#4c555e", True)
    text(p, QRectF(x, 193, 470, 60), "Hi! Shall we have dinner on Friday? 7 pm would suit me, and Omar would like to come along too.", 13)
    if sent:
        box(p, QRectF(x, 254, 474, 92), "#eceefa", 10)
        text(p, QRectF(x + 14, 263, 440, 20), "You, just now", 12, "#3f4fb8", True)
        text(p, QRectF(x + 14, 283, 446, 60), written, 13)
        return
    box(p, REPLY.translated(0, -36).adjusted(0, 0, 0, 30), "#ffffff", 10, "#cfd6db")
    text(p, QRectF(x + 14, 273, 300, 20), "To: Maya Lind", 12, "#6b747c")
    text(p, QRectF(x + 14, 296, 446, 120), written or "Write a reply", 13, "#20252b" if written else "#98a1a8")
    if written and math.fmod(clock, 1) < 0.6:
        p.setFont(font(13))
        end = p.boundingRect(QRectF(x + 14, 296, 446, 120), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), written)
        last = written.rsplit("\n", 1)[-1]
        if "\n" in written or end.height() < 24:
            p.fillRect(QRectF(x + 15 + p.fontMetrics().horizontalAdvance(last), end.bottom() - 16, 1.3, 15), QColor("#20252b"))
    box(p, QRectF(SEND), "#2563c9", 7)
    text(p, QRectF(SEND), "Send", 13, "#ffffff", True, Qt.AlignmentFlag.AlignCenter)


def inbox(p: QPainter, *a) -> None:
    desk(p)
    p.save()
    p.translate(0, DOWN)
    mail(p, *a)
    p.restore()


class Stage:
    """A pretend screen with Flugs's real windows on it."""

    def __init__(self) -> None:
        self.app = QApplication.instance() or QApplication([])
        self.bar = ui.Overlay(Settings(server_url="http://127.0.0.1:1/v1", speak="never"))
        self.bar.agent.watcher.stop()
        self.bar.clear_way.stop()
        for name in ("submit", "stop", "answer", "warm", "guess", "read_ahead"):
            setattr(self.bar.agent, name, lambda *a, **k: None)
        type(self.bar.voice).on = True
        self.bar.show()
        self.bar._open_box(False)
        self.spot = QPointF(560, 330)

    def wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.002)

    def picture(self, behind, scale: float, pointer: bool = True) -> QImage:
        image = QImage(round(WIDE * scale), round(HIGH * scale), QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(scale)
        p = QPainter(image)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        behind(p)
        for w in self.app.topLevelWidgets():
            if w.isVisible() and w.width() > 4 and w.windowTitle().startswith("Flugs"):
                layer = QImage(round(w.width() * scale), round(w.height() * scale), QImage.Format.Format_ARGB32_Premultiplied)
                layer.setDevicePixelRatio(scale)
                layer.fill(Qt.GlobalColor.transparent)
                w.render(layer)
                p.setOpacity(w.windowOpacity())
                p.drawImage(w.pos(), layer)
                p.setOpacity(1)
        if pointer:
            arrow, tip = cursor.picture(round(32 * scale))
            arrow.setDevicePixelRatio(scale)
            p.drawImage(self.spot - QPointF(tip / scale, tip / scale), arrow)
        p.end()
        return image


def sheet(p: QPainter) -> None:
    """Made-up numbers: a short table and a chart."""
    desk(p)
    r = QRectF(40, 96, 720, 384)
    window(p, r, "Visitors 2026.xlsx")
    months = (("Jul", 64), ("Aug", 58), ("Sep", 81), ("Oct", 93), ("Nov", 88), ("Dec", 128))
    for i, (a, b) in enumerate((("Month", "Visitors"), *((m, str(v)) for m, v in months))):
        row = QRectF(62, 150 + i * 27, 190, 27)
        if not i:
            p.fillRect(row, QColor("#eceefa"))
        p.setPen(QPen(QColor("#dfe4e8"), 1))
        p.drawLine(row.bottomLeft(), row.bottomRight())
        text(p, row.adjusted(10, 5, 0, 0), a, 13, bold=not i)
        text(p, row.adjusted(0, 5, -10, 0), b, 13, bold=not i, how=Qt.AlignmentFlag.AlignRight)
    text(p, QRectF(408, 150, 300, 24), "Visitors per month", 15, bold=True)
    for i, (m, v) in enumerate(months):
        x, high = 408 + i * 40, v * 1.72
        box(p, QRectF(x, 440 - high, 26, high), "#5b66b8" if m == "Dec" else "#d3d6ee", 4)
        text(p, QRectF(x - 9, 446, 44, 18), m, 12, "#5b646c", how=Qt.AlignmentFlag.AlignHCenter)
    p.setPen(QPen(QColor("#cfd6db"), 1))
    p.drawLine(QPointF(402, 440.5), QPointF(640, 440.5))


def cards() -> None:
    """A circle round the best month, a note beside it, and a question with its choices."""
    stage = Stage()
    bar = stage.bar
    bar.agent.state = WORKING
    bar._title = "Explain the chart"
    bar._on_event("state", (WORKING, None))
    bar._on_event("doing", "Pointing at December")
    bar._on_event("mark", {"text": "Best month: 128", "rect": (604, 212, 638, 464), "shape": "circle", "options": []})
    bar._on_event("question", {"text": "Shall I add a forecast for January?", "options": ["Yes, a simple one", "No, leave it"], "rect": (62, 154, 252, 364)})
    bar.marks.question.move(48, 340)  # where someone could have dragged it on so small a screen
    stage.spot = QPointF(545, 330)
    stage.wait(2.6)
    pil(stage.picture(sheet, 2)).save(OUT / "cards.webp", quality=88, method=6)
    print("cards", (OUT / "cards.webp").stat().st_size // 1000, "KB")
    if "-check" in sys.argv:
        print([(w.windowTitle(), w.geometry().getRect(), w.isVisible(), w.windowOpacity()) for w in stage.app.topLevelWidgets() if w.windowTitle()])


def banner() -> None:
    """The logo, its name and what it is for, once for light pages and once for dark ones."""
    QApplication.instance() or QApplication([])
    logo = QSvgRenderer(str(HERE.parent / "flugs" / "art" / "logo.svg"))
    for name, ink, soft, air in (("light", "#1d2140", "#565a70", "#f0892b"), ("dark", "#f3f7f8", "#a9b8c0", "#ffb765")):
        image = QImage(1800, 480, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(2)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        for y, begins, high, wide in ((70, 0, 26, 5), (100, 30, 16, 7), (134, 10, 0, 8), (166, 46, -18, 6)):  # the air closing in behind it
            fade = QLinearGradient(begins, 0, 190, 0)
            clear = QColor(air)
            clear.setAlpha(0)
            fade.setColorAt(0, clear)
            fade.setColorAt(1, QColor(air))
            path = QPainterPath(QPointF(begins, y))
            path.cubicTo(QPointF(90, y), QPointF(120, y + high * 0.4), QPointF(196, y + high))
            p.setPen(QPen(fade, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        logo.render(p, QRectF(166, 24, 184, 184))
        text(p, QRectF(378, 30, 520, 140), "Flugs", 88, ink, True)
        text(p, QRectF(383, 152, 520, 50), "Say it. Watch it happen. Stop it any time.", 25, soft)
        p.end()
        image.save(str(OUT / f"banner-{name}.png"))
        with Image.open(OUT / f"banner-{name}.png") as png:
            png.save(OUT / f"banner-{name}.png", optimize=True)
        print("banner", name, (OUT / f"banner-{name}.png").stat().st_size // 1000, "KB")


def pil(image: QImage) -> Image.Image:
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    return Image.frombuffer("RGB", (image.width(), image.height()), bytes(image.constBits()), "raw", "RGB", image.bytesPerLine(), 1).copy()


def demo() -> None:
    """Ten seconds: a spoken request, the reply being written, three seconds to say no, sent."""
    stage, scale, pace = Stage(), 1.5, 1 / 15
    bar = stage.bar
    said = "Tell Maya Friday at 7 works, and I’ll book the small Italian place".split()
    letter = "Hi Maya, Friday at 7 works for me.\nI’ll book the small Italian place for us and Omar. See you then!"
    now = {"written": "", "sent": False}
    start = QPointF(560, 380)
    button = SEND.translated(0, DOWN)
    into, onto = QPointF(470, 392), QPointF(button.center()) + QPointF(8, 6)
    frames, begun, did = [], time.monotonic(), set()

    def once(name, when, what):
        if clock >= when and name not in did:
            did.add(name)
            what()

    def listen():
        bar._on_voice("hearing", "")

    def work():
        bar._hearing, bar._words, bar._title, bar._wish = "", "", "Reply to Maya", " ".join(said)
        bar.agent.state = WORKING
        bar._on_event("state", (WORKING, None))
        bar._on_event("doing", "Writing in Reply")

    def review():
        bar.agent.state = REVIEW
        bar._on_event("state", (REVIEW, {"kind": "send", "reason": "Click “Send” in “Mail”", "rect": (button.left(), button.top(), button.right() + 1, button.bottom() + 1), "seconds": 3.1}))

    def send():
        bar.marks.tap(round(onto.x()), round(onto.y()))
        bar.marks.close_review()

    def finish():
        now["sent"] = True
        bar.agent.state = IDLE
        bar._on_event("state", (IDLE, None))
        bar._title = ""
        bar._on_event("done", "Sent to Maya.")

    def go(a, b, since, takes):
        k = min(1, max(0, (clock - since) / takes))
        k = k * k * (3 - 2 * k)
        stage.spot = a + (b - a) * k

    while (clock := time.monotonic() - begun) < 11.2:
        once("listen", 0.35, listen)
        words = min(len(said), int((clock - 0.6) / 0.17))
        if 0.6 < clock < 3.3 and words > 0 and words != now.get("n"):
            now["n"] = words
            bar._on_voice("words", " ".join(said[:words]))
        once("work", 3.3, work)
        go(start, into, 3.4, 0.35)
        if clock > 3.9:
            now["written"] = letter[:max(0, int((clock - 3.9) * 85))]
            go(into, onto, 5.3, 0.4)
        once("review", 5.8, review)
        once("send", 8.78, send)
        once("done", 9.0, finish)
        stage.app.processEvents()
        frames.append((clock, pil(stage.picture(lambda p: inbox(p, now["written"], now["sent"], clock), scale))))
        stage.wait(max(0.002, begun + clock + pace - time.monotonic()))
    kept, lengths = [], []
    for (at, frame), after in zip(frames, [t for t, _ in frames[1:]] + [frames[-1][0] + 0.6]):
        if kept and frame.tobytes() == kept[-1].tobytes():
            lengths[-1] += round((after - at) * 1000)
        else:
            kept.append(frame)
            lengths.append(round((after - at) * 1000))
    kept[0].save(OUT / "demo.webp", save_all=True, append_images=kept[1:], duration=lengths, loop=0, quality=62, method=4, minimize_size=False, kmax=60)
    if "-check" in sys.argv:
        for at in (2.6, 4.6, 6.4, 8.9, 10.5):
            min(frames, key=lambda f: abs(f[0] - at))[1].save(OUT / f"_demo_{at}.png")
    print("demo", len(kept), "pictures", (OUT / "demo.webp").stat().st_size // 1000, "KB")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    wanted = [a for a in sys.argv[1:] if not a.startswith("-")]
    for name in wanted or ["banner", "demo", "cards"]:
        globals()[name]()
    sys.stdout.flush()
    os.chdir(HERE)
    shutil.rmtree(SCREEN.parent, ignore_errors=True)
    os._exit(0)
