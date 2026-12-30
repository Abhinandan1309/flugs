"""The indicator at the top of the screen: type or talk, see what is happening, approve or stop."""
from __future__ import annotations

import copy
import gc
import html
import json
import os
import re
import sys
import textwrap
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QFont, QFontMetrics, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit,
                               QPushButton, QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from . import arrange, check, connect, cursor, details, eye, fetch, instant, marks, notify, overheard, shortcuts, speak, telling, theme, voice, win32
from .agent import AS_ADMIN, CONFIRM, IDLE, PAUSED, REVIEW, WORKING, Agent
from .config import PER_SERVER, Settings, get_key, is_private_host, set_key
from .icons import Icons
from .learned import Learned
from .marks import Marks, screen_at
from .takeover import HOTKEYS, TYPING_HOLD
from .theme import IconButton, Orb, Switch, Words

ICON = str(Path(__file__).parent / "art" / "flugs.ico")

STATUS = {IDLE: "Ready", WORKING: "Working", PAUSED: "Paused while you're in control", CONFIRM: "Needs your OK", REVIEW: "Check this before it goes"}
GO_ON = re.compile(r"(?=.)(?:(?:yes|yeah|yep|yup|ok|okay|alright|all right|sure|perfect|great|good|fine|correct|(?:that |it )?(?:looks|sounds) (?:good|right|fine|great)|that's (?:right|fine|good|correct|it|the one)|all good) ?)*"
                   r"(?:please )?(?:send it|go ahead|do it|go on|go for it|carry on|continue|keep going|confirm)?(?: now| please)*", re.I)


ALLOWS = re.compile(r"(?:(?:yes|yeah|ok|okay|please|just) )*(?:allow|approve|accept)(?: (?:it|this|that|once))*(?: please| now)*", re.I)


def names_it(text: str, reason: str, label: str = "") -> bool:
    """“Click Send” while the card for clicking Send is up means yes, and so does what is on the card's own button. Any other button is a new request."""
    verb = re.escape(re.sub(r" now$", "", label.lower().strip()))
    if verb and re.fullmatch(rf"(?:(?:yes|yeah|yep|ok|okay|sure|please|go ahead and) )*{verb}(?: (?:it|this|that|them))?(?: now| please)*", voice.bare(text).lower()):
        return True
    button = re.match(r"Click “([^”]+)”", reason)
    return bool(button) and bool(re.fullmatch(r"(?:yes[ ,]*)?(?:please )?(?:click|press|hit|tap)(?: on)?(?: the)? " + re.escape(button[1].lower().strip())
                                              + r"(?: button)?(?: now| please)?", text.lower().strip(" .,!")))


REMEMBER = re.compile(r"(?:please\s+)?remember\s+(?!(?:me\s+)?to\b)(?:that\s+)?(.{3,300}?)[.!]?", re.I | re.S)  # “remember to call Priya” is something to do
FROM_NOW_ON = re.compile(r"\bfrom now on\b|\b(?:every time|each time|whenever) (?:i|we|someone|somebody|a|an|the)\b", re.I)
CLAP = re.compile(r"\bclap", re.I)
OTHER_SCREEN = re.compile(r"(?:please )?(?:move|put) (?:yourself|your (?:button|icon|bar)) (?:over )?(?:to|on|onto) (?:the |my )?(?:other|second|next) (?:screen|monitor|display)[.!]?", re.I)
MOVE_SELF = re.compile(r"(?:please )?(?:move|put) (?:yourself|flugs|the indicator|your button)(?: over)?(?: to| in| on)?"
                       r"(?: the)?(?: top)? (left|right|middle|centre|center)(?: corner| side)?(?: of the screen)?[.!]?", re.I)
NO_MORE = re.compile(r"(?:please )?(?:forget|cancel|drop|clear|stop using) (?:that|the|those|these|this|my|all)(?: the| my)? rules?[.!]?", re.I)
BOX = 344  # pixels
PLAN_SHOWN, PLAN_LINES = 6000, 9  # milliseconds a new plan is shown, and how many of its steps at once
SLOW = 3.0  # seconds without a word from the model before saying what it is waiting for
LISTENING_REMINDER = 600  # seconds with the microphone on and nothing said


def title(text: str) -> str:
    """A request in a few words, for the indicator."""
    text = " ".join(text.split("\n")[0].split()).rstrip(".!?, ")
    while (shorter := re.sub(instant.FILLER.pattern, "", text, flags=re.I).strip()) != text:
        text = shorter
    words = text.split()
    short = " ".join(words[:5])
    while len(short) > 34 and " " in short:
        short = short.rsplit(" ", 1)[0]
    short = re.sub(r"(?: (?:a|an|the|to|and|of|in|on|for|with|my))+$", "", short)
    return short[:1].upper() + short[1:34]


def button(text: str, name: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setAutoDefault(False)
    return b


def plain_menu(menu: QMenu) -> QMenu:
    """Round corners, without the square frame and shadow Windows would add."""
    menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    menu.setStyleSheet(theme.fill(theme.FACE + theme.MENU))
    return menu


def own_program() -> str:
    """Python without a console window, from wherever this copy runs."""
    quiet = Path(sys.executable).with_name("pythonw.exe")
    return str(quiet if quiet.exists() else sys.executable)


RESUME = Path(__file__).resolve().parent.parent / "resume.json"  # a request carried over a restart as administrator
RESUME_WITHIN = 180  # seconds


PILL, NAME = 350, 240  # the widest the words in the bar get, inside a window of 400, and the name of a job


def fitting(text: str, metrics, room: int) -> str:
    """As many whole words as there is room for."""
    if metrics.horizontalAdvance(text) <= room:
        return text
    words = text.split()
    while len(words) > 1 and metrics.horizontalAdvance(" ".join(words) + "…") > room:
        words.pop()
    return metrics.elidedText(" ".join(words).rstrip(",;:. ") + "…", Qt.TextElideMode.ElideRight, room)


class Cleaner(QTimer):
    """Python clears away unused objects in whichever thread happens to be running. Windows and timers may only be
    removed by the thread that made them, or the app can crash, so this does all the clearing there."""

    def __init__(self, parent) -> None:
        super().__init__(parent, interval=1000, timeout=self._clean)
        gc.disable()
        self._full, self._loaded = time.monotonic(), False
        self.speaking: Callable[[], bool] = lambda: False  # whether anyone is, the person or Flugs
        self.start()

    def _clean(self) -> None:
        now = time.monotonic()
        if now - self._full > 120 and not self.speaking():  # everything stands still meanwhile, also the sound
            self._full = now
            gc.collect()
            if not self._loaded:
                self._loaded = True
                gc.freeze()  # what has been loaded by now stays for good, and looking through it each time took a sixth of a second
        elif gc.get_count()[0] > 2000:
            gc.collect(1)


class ModelBox(QComboBox):
    """The models the server has, or any name typed in."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setEditable(True)
        self.setText(name)

    def text(self) -> str:
        return self.currentText()

    def setText(self, name: str) -> None:
        self.setEditText(name)
        self.lineEdit().setCursorPosition(0)  # the beginning of a long name says more than its end

    def offer(self, names: list[str], chosen: str) -> None:
        self.clear()
        self.addItems(names)
        self.setText(chosen)


class Rows(QWidget):
    """One page of settings: what it is on the left, with a short explanation under it, and what to set on the right."""

    def __init__(self) -> None:
        super().__init__(objectName="page")
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(0)
        self.rows: dict[int, QWidget] = {}

    def add(self, name: str, part, note: str = "", below: bool = False) -> None:
        row = QWidget()
        lines = QVBoxLayout(row)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(0)
        if self.rows:
            rule = QFrame(objectName="rule")
            rule.setFixedHeight(1)
            lines.addWidget(rule)
        line = QHBoxLayout()
        line.setContentsMargins(0, 9, 0, 9 if not below else 4)
        line.setSpacing(18)
        words = QVBoxLayout()
        words.setSpacing(1)
        label = QLabel(name, objectName="title")
        words.addWidget(label)
        if note:
            words.addWidget(QLabel(note, objectName="help", wordWrap=True))
        line.addLayout(words, 1)
        lines.addLayout(line)
        if isinstance(part, QWidget):
            part.setAccessibleName(name)
            part.setAccessibleDescription(note)
            label.setBuddy(part)
        add = lines if below else line
        (add.addWidget if isinstance(part, QWidget) else add.addLayout)(part)
        if below:
            lines.addSpacing(10)
        row.setMinimumHeight(48)
        self.rows[id(part)] = row
        self.col.addWidget(row)

    def setRowVisible(self, part, on: bool) -> None:
        self.rows[id(part)].setVisible(on)

    def isRowVisible(self, part) -> bool:
        return not self.rows[id(part)].isHidden()


class SettingsDialog(QDialog):
    connected = Signal(str, object, str)
    WIDE = 560

    def __init__(self, settings: Settings, parent=None, shortcut: str = "", instead: str = "") -> None:
        super().__init__(parent)
        self.settings, self.opens_with, self.instead = settings, shortcut, instead  # why the voice of Windows answers, if it does
        self.setWindowTitle("Flugs settings" if settings.server_url else "Welcome to Flugs")
        self.setFixedWidth(self.WIDE if settings.server_url else 440)
        self.setStyleSheet(theme.fill(theme.DIALOG))
        self._parts()
        self._opened = self._chosen()
        self.result = QLabel("", objectName="status", wordWrap=True)
        self.save, self.cancel = button("Save" if settings.server_url else "Connect", "primary"), button("Cancel")
        self.anyway = button("Save anyway")
        self.anyway.hide()
        self.save.clicked.connect(self._done)
        self.anyway.clicked.connect(self._save)
        self.cancel.clicked.connect(self.reject)
        self.connected.connect(self._show_result)
        self.pages = QStackedWidget()
        self.rest = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        self.rest.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rest.hide()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 20)
        outer.setSpacing(12)
        if settings.server_url:
            outer.addWidget(QLabel("Settings", objectName="heading"))
            outer.addLayout(self._tabs())
            self._fill()
        else:
            self._welcome()
        outer.addWidget(self.pages)
        outer.addWidget(self.result)
        self.result.hide()
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.buttons.addStretch()
        for b in (self.cancel, self.anyway, self.save):
            self.buttons.addWidget(b)
        outer.addLayout(self.buttons)

    def _parts(self) -> None:
        """Everything that can be set."""
        settings = self.settings
        self.source = self._choice([*((f"{s.name}, with an API key", s.url) for s in connect.SERVICES), ("My own server", "")],
                                   known.url if (known := connect.service(settings.server_url)) else "" if settings.server_url else connect.SERVICES[0].url)
        self.source.currentIndexChanged.connect(self._from)
        self.privacy, self.key_page = QLabel("", objectName="help", wordWrap=True), button("Get a key", "flat")
        self.key_page.clicked.connect(lambda: os.startfile(connect.service(self.source.currentData()).keys))
        self.url = QLineEdit(settings.server_url, placeholderText="Such as 10.0.0.5:8000")
        self.url.returnPressed.connect(self._done)
        self.model = ModelBox(settings.model)
        self.model.setMinimumWidth(300)
        self.key = QLineEdit(placeholderText="Saved. Type to replace it" if get_key(settings.server_url) else "Leave empty if the server has none")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.returnPressed.connect(self._done)
        for part in (self.url, self.key):
            part.setMinimumWidth(270)
        self.extra = QPlainTextEdit(json.dumps(settings.extra_body))
        self.extra.setFixedHeight(40)
        self.at, change = QLabel(re.sub(r"^https?://|/v1/?$", "", settings.server_url), objectName="help"), button("Change", "flat")
        change.clicked.connect(self._change_server)
        self.server_row = QHBoxLayout()
        self.server_row.addWidget(self.at)
        self.server_row.addWidget(change)
        self.shortcut = self._choice([("First one free", ""), *((h[0], h[0]) for h in HOTKEYS)], settings.shortcut)
        self.pointer = self._choice([("Fast", "fast"), ("Balanced", "medium"), ("Deliberate, easy to follow", "slow")], settings.pointer_speed)
        self.model_speed = self._choice([("Default", "default"), ("Fastest, with a less detailed picture", "fastest")], settings.model_speed)
        self.speak = self._choice([("When I speak to it", "voice"), ("Always", "always"), ("Never", "never")], settings.speak)
        self.voice_name = self._choice([("Hadley", "hadley"), ("The voice of Windows", "windows")], settings.voice_name)
        self.before = self._choice([("Give me 3 seconds to cancel", "review"), ("Go straight ahead", "go"), ("Wait for my click each time", "ask")],
                                   "ask" if settings.ask_first else "review" if settings.review_seconds > 0 else "go")
        self.instructions = QPlainTextEdit(settings.instructions, placeholderText="Rules to follow every time, such as “always save as PDF”")
        self.instructions.setFixedHeight(62)  # two lines, so that the hint fits
        name = overheard.microphone_name() or "None found"
        self.heard_by = button(name if len(name) < 34 else name[:32].rstrip(" (") + "…", "flat", f"{name}\nClick to choose another in Windows")
        self.heard_by.clicked.connect(lambda: os.startfile("ms-settings:sound"))
        for part, on in (("images", settings.send_images), ("listen", settings.listen), ("nearest", settings.nearest), ("only_me", settings.only_me),
                         ("with_windows", shortcuts.starts_with_windows()), ("notify", settings.notify), ("in_recordings", settings.in_recordings),
                         ("ahead", settings.read_ahead), ("check_work", settings.check_work), ("second", settings.second_look), ("think", settings.think_when_stuck), ("look_again", settings.look_again),
                         ("learn", settings.learn), ("instant", settings.instant), ("direct", settings.direct_press), ("forget", False)):
            switch = Switch()
            switch.setChecked(on)
            setattr(self, part, switch)
        self.forget.setEnabled(bool(settings.memory))
        self.forget.setToolTip("\n".join(settings.memory[-20:]))

    def _tabs(self) -> QHBoxLayout:
        row, group = QHBoxLayout(), QButtonGroup(self)
        row.setSpacing(20)
        for i, name in enumerate(("General", "Voice", "How it works", "Model")):
            tab = button(name, "tab")
            tab.setCheckable(True)
            strong = QFont(["Segoe UI Variable Text", "Segoe UI"])
            strong.setPixelSize(13)
            strong.setWeight(QFont.Weight.DemiBold)
            tab.setFixedWidth(QFontMetrics(strong).horizontalAdvance(name) + 8)  # so that nothing shifts when it is chosen
            tab.setChecked(i == 0)
            tab.clicked.connect(lambda _=False, i=i: self._turn_to(i))
            group.addButton(tab, i)
            row.addWidget(tab)
        self.tabs = group
        row.addStretch()
        return row

    def _turn_to(self, page: int) -> None:
        self.tabs.button(page).setChecked(True)
        self.pages.setCurrentIndex(page)

    def _fill(self) -> None:
        general, talk, work, model, more = (Rows() for _ in range(5))
        general.add("Open with", self.shortcut, "Takes effect the next time Flugs starts")
        general.add("Start with Windows", self.with_windows)
        general.add("Tell me through Windows when it's done or needs me", self.notify, "Quietly, and only when you would miss it otherwise")
        general.add("Show Flugs in screen recordings", self.in_recordings, "For demos. Record the whole screen, not one window. The model still doesn't see Flugs")
        talk.add("Microphone", self.heard_by, "The one chosen in Windows, also when you plug earphones in or out")
        talk.add("Listen when I open it with the shortcut", self.listen)
        talk.add("Hear only the voice closest to the microphone", self.nearest)
        talk.add("Only listen to my voice", self.only_me, "Best with other people around. It learns from the next few things you say, so nobody else should speak then. "
                 "What it learns stays on this PC, and is deleted when you turn this off")
        talk.add("Answer out loud", self.speak, "Short answers and questions. Nothing leaves this PC")
        talk.add("Voice", self.voice_name, f"Right now the voice of Windows answers, because {self.instead}" if self.instead else
                 "Hadley sounds natural. The voice of Windows takes over if this PC is short of memory")
        work.add("Before it sends, pays or deletes", self.before, "Also for forms, terms and installing. Waiting for your click also covers running commands")
        work.add("Action speed", self.pointer)
        work.add("Custom instructions", self.instructions, below=True)
        count = len(self.settings.memory)
        work.add("Forget what I asked it to remember", self.forget, f"{count} thing{'s' * (count != 1)} remembered" if count else "Nothing remembered yet")
        model.add("Connected to", self.server_row)
        if connect.ONLINE:
            model.add("Use a model from", self.source)
        model.add("Server address", self.url)
        model.add("API key" if connect.ONLINE else "Access key", self.key)
        model.add("Model", self.model)
        model.add("Model speed", self.model_speed)
        for part, on in ((self.server_row, True), (self.url, False), (self.key, False), *(((self.source, False),) if connect.ONLINE else ())):
            model.setRowVisible(part, on)
        if connect.ONLINE:
            self._about_service(model.col)
            self.privacy.hide()
            self.key_page.hide()
        self.form = model
        for name, part, note in (
                ("Look at the screen as soon as I start talking", self.ahead, "Quicker, but the model server gets a picture of the screen even if you then ask for nothing"),
                ("Check the result before saying it's done", self.check_work, "Costs one more reply from the model when it hasn't seen the result yet"),
                ("Take a second look before it sends, pays or deletes", self.second, "The model is asked separately whether this is what you wanted"),
                ("Think for a moment when it's stuck", self.think, "Slower, but only after a step has failed twice or changed nothing, or after several steps in one go"),
                ("Look again if the screen changes before a click", self.look_again, "Adds about a quarter of a second between clicks it picks by eye"),
                ("Learn what each button opens", self.learn, "Keeps only names of buttons, menus and boxes, on this PC. Turning it off forgets them"),
                ("Do simple commands at once, without the model", self.instant, "Such as “scroll down”, “copy”, “open Excel” and “click Save”"),
                ("Press buttons without moving my mouse", self.direct, "Works in most apps except web pages. The button is outlined instead"),
                ("This model can read images", self.images, "Set for you when it connects")):
            more.add(name, part, note)
        more.add("Extra options (JSON)", self.extra, "Set for you when it connects", below=True)
        more.col.setContentsMargins(0, 0, 12, 0)
        self.rest.setWidget(more)
        self.advanced = button("Advanced", "flat")
        self.advanced.clicked.connect(self._more)
        model.col.addWidget(self.advanced, 0, Qt.AlignmentFlag.AlignLeft)
        model.col.addWidget(self.rest)
        for page in (general, talk, work, model):
            page.col.addStretch()
            self.pages.addWidget(page)

    def _welcome(self) -> None:
        """The first time: hello, the one thing that can't be worked out, and how to call it."""
        page, col = self._greeting("Hello, I'm Flugs", "Tell me what to do on this PC, in your own words. First, " + ("which model should I use?" if connect.ONLINE else "where is your model server?"))
        self.form = Rows()
        if connect.ONLINE:
            self.form.add("Use a model from", self.source)
        self.form.add("Server address", self.url)
        self.form.add("API key" if connect.ONLINE else "Access key", self.key)
        self.at.hide()
        col.addWidget(self.form)
        if connect.ONLINE:
            self._about_service(col)
            self._from()
        self.pages.addWidget(page)
        self.last, col = self._greeting(f"Press {self.opens_with or 'the shortcut'}", "Then say or type what you need. Press Esc at any time to stop me.")
        keys = QHBoxLayout()
        keys.addStretch()
        for name in (self.opens_with.split("+") if self.opens_with else ()):
            keys.addWidget(QLabel(name, objectName="key"))
        keys.addStretch()
        col.addLayout(keys)
        example = QLabel("Try “open Notepad and write a shopping list”", objectName="status")
        example.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(6)
        col.addWidget(example)
        self.pages.addWidget(self.last)

    def _about_service(self, col: QVBoxLayout) -> None:
        col.addWidget(self.privacy)
        col.addWidget(self.key_page, 0, Qt.AlignmentFlag.AlignLeft)

    def _from(self) -> None:
        """Shows only what is needed for a service, or for their own server, and says where the pictures go before anything is sent."""
        known = connect.service(self.source.currentData())
        self.form.setRowVisible(self.url, not known)
        self.privacy.setVisible(bool(known))
        self.key_page.setVisible(bool(known))
        if known:
            self.privacy.setText(f"While Flugs works, pictures of your screen and your requests go to {known.name}. They charge your account there for what you use.")
            self.url.setText(known.url)
        elif connect.service(self.url.text()):
            self.url.clear()
        saved = get_key(self.url.text().strip())
        self.key.setPlaceholderText("Saved. Type to replace it" if saved else "Paste it here" if known else "Leave empty if the server has none")
        self._tell("")
        self.privacy.ensurePolished()
        self.privacy.setMinimumHeight(self.privacy.heightForWidth(self.width() - 52) if known else 0)
        self._fit()

    def _fit(self) -> None:
        """As tall as what it shows: a window that is already open doesn't follow by itself, and would squeeze the rows."""
        self.layout().activate()
        self.resize(self.width(), max(self.sizeHint().height(), self.minimumSizeHint().height(), self.layout().totalHeightForWidth(self.width())))

    @staticmethod
    def _greeting(title_: str, text: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(objectName="page")
        col, ball = QVBoxLayout(page), Orb(56)
        col.setContentsMargins(0, 8, 0, 8)
        col.setSpacing(10)
        ball.set_mood("working", False)
        ball.setToolTip("")
        col.addWidget(ball, 0, Qt.AlignmentFlag.AlignHCenter)
        for words, name in ((title_, "heading"), (text, "help")):
            label = QLabel(words, objectName=name, wordWrap=True)
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(label)
        col.addSpacing(4)
        return page, col

    def _more(self) -> None:
        on = self.rest.isHidden()
        if on:  # as tall as the screen allows, and the rest scrolls
            room = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry().height() - self.height() - 60
            self.rest.setFixedHeight(max(140, min(room, self.rest.widget().sizeHint().height() + 4)))
        self.rest.setVisible(on)
        self.advanced.setText("Advanced" if self.rest.isHidden() else "Hide advanced")
        QTimer.singleShot(0, lambda: self.resize(self.sizeHint()))  # adjustSize stops at two thirds of the screen

    def _change_server(self) -> None:
        if self.settings.server_url:
            self._turn_to(3)
            self.form.setRowVisible(self.server_row, False)
        for part in (self.url, self.key, *((self.source,) if connect.ONLINE else ())):
            self.form.setRowVisible(part, True)
        if connect.ONLINE:
            self._from()
        (self.key if self.url.isHidden() or not self.form.isRowVisible(self.url) else self.url).setFocus()
        self.url.selectAll()

    def _tell(self, text: str) -> None:
        self.result.setText(text)
        self.result.setVisible(bool(text))
        self.result.ensurePolished()
        self.result.setMinimumHeight(self.result.heightForWidth(max(200, self.width() - 52)) if text else 0)
        self.layout().activate()
        if self.isVisible() and self.sizeHint().height() > self.height():  # make room, instead of squeezing the boxes above it
            self.resize(self.width(), self.sizeHint().height())

    @staticmethod
    def _choice(items: list[tuple[str, str]], current: str) -> QComboBox:
        box = QComboBox()
        for label, value in items:
            box.addItem(label, value)
        box.setCurrentIndex(max(0, box.findData(current)))
        return box

    def _read(self) -> Settings | None:
        """The settings with what was changed here. The rest stays as it is by now: tuning, or a word to the bar, may have changed it meanwhile."""
        try:
            now = self._chosen()
        except ValueError:
            self._tell("Extra options must be valid JSON, such as {}.")
            return None
        new = {k: v for k, v in now.items() if v != self._opened[k]}
        if "server_url" in new or "model" in new:  # its options were chosen along with it
            new |= {k: now[k] for k in ("server_url", "model", "extra_body", "send_images")}
        if self.forget.isChecked():
            new["memory"] = []
        return Settings(**{**self.settings.__dict__, **new})

    def _chosen(self) -> dict:
        """What the boxes and switches say."""
        extra = json.loads(self.extra.toPlainText().strip() or "{}")
        if not isinstance(extra, dict):
            raise ValueError
        return {"server_url": self.url.text().strip(),
                           "model": self.model.text().strip(), "send_images": self.images.isChecked(),
                           "extra_body": extra,
                           "listen": self.listen.isChecked(), "nearest": self.nearest.isChecked() or self.only_me.isChecked(), "only_me": self.only_me.isChecked(),
                           "shortcut": self.shortcut.currentData(), "pointer_speed": self.pointer.currentData(),
                           "model_speed": self.model_speed.currentData(),
                           "read_ahead": self.ahead.isChecked(),
                           "instant": self.instant.isChecked(),
                           "check_work": self.check_work.isChecked(), "second_look": self.second.isChecked(),
                           "think_when_stuck": self.think.isChecked(), "look_again": self.look_again.isChecked(),
                           "learn": self.learn.isChecked(),
                           "notify": self.notify.isChecked(),
                           "in_recordings": self.in_recordings.isChecked(),
                           "direct_press": self.direct.isChecked(),
                           "ask_first": self.before.currentData() == "ask", "speak": self.speak.currentData(), "voice_name": self.voice_name.currentData(),
                           "review_seconds": 0.0 if self.before.currentData() == "go" else self.settings.review_seconds or 3.0,
                           "instructions": self.instructions.toPlainText().strip()[:4000]}

    def _typed_key(self) -> str:
        return re.sub(r"^bearer\s+", "", self.key.text().strip(), flags=re.I)  # some pages show it with that word in front

    def _done(self) -> None:
        """Save. If the server has changed, find it first and fill in what the person needn't know."""
        s = self._read()
        if not s or not self.save.isEnabled():
            return
        key = self._typed_key()
        if (s.server_url, s.model) == (self.settings.server_url, self.settings.model) and not key and s.server_url:
            self._save()
            return
        same = s.server_url == self.settings.server_url
        key = key or get_key(s.server_url)
        service = connect.service(s.server_url)
        if service and not key:
            self._tell(f"{service.name} needs an API key. “Get a key” opens the page where you make one.")
            self.key.setFocus()
            return
        wanted = service.model if service and not same else s.model
        self.anyway.hide()
        self.save.setEnabled(False)
        self._tell("Connecting…")

        def work():
            try:
                url, names = connect.find(s.server_url, key)
                model = connect.choose(names, wanted)
                if service and not (same and s.model not in names):
                    connect.try_key(url, key, model)
                if same and s.model not in names:
                    out = (f"This server has no model called {s.model}{' that can read pictures' if service else ''}. It has: {', '.join(names[:8])}.", names, "")
                else:
                    out = (f"{url}\n{model}", names, "service" if service else "ok" if is_private_host(url) else "outside")
            except connect.NotFound as exc:
                out = (str(exc), [], "")
            except Exception as exc:
                out = (f"Couldn't connect ({type(exc).__name__}).", [], "")
            try:
                self.connected.emit(*out)
            except RuntimeError:
                pass  # the dialog was closed first

        threading.Thread(target=work, daemon=True).start()

    def _show_result(self, text: str, names: list, how: str) -> None:
        self.save.setEnabled(True)
        if not how:
            self._tell(text)
            if names:
                self.model.offer(names, self.model.text())
            self.anyway.show()
            return
        url, model = text.split("\n")
        self.url.setText(url)
        self.model.offer(names, model)
        known = next((p for p in self.settings.servers if (p.get("server_url"), p.get("model")) == (url, model)), None)
        try:
            extra = json.loads(self.extra.toPlainText().strip() or "{}")
        except ValueError:
            extra = {}
        extra = known["extra_body"] if known else connect.options_for(extra, model, url)
        self.extra.setPlainText(json.dumps(extra))
        if how == "service" and not known:
            self.ahead.setChecked(False)  # it's paid for and outside, so no picture goes out before they have asked for something
        if how == "outside":
            self._tell(f"Connected to {connect.short_name(model)}. But this address is outside your own network, "
                                "so pictures of your screen would leave it.")
            self.anyway.show()
            return
        self._save()

    def _save(self) -> None:
        s = self._read()
        if not s:
            return
        try:
            if key := self._typed_key():
                set_key(key, s.server_url)
            if (known := s.profile()) and (s.server_url, s.model) != (self.settings.server_url, self.settings.model):
                s.use(known)
            elif s.server_url != self.settings.server_url or s.model != self.settings.model:
                s.click_shift, s.aims, s.pixel_points = [0.0, 0.0], {}, False  # measured for the other model
            if s.server_url:
                s.note_server()
            s.save()
        except Exception as exc:
            self._tell(f"Couldn't save the settings: {exc}")
            return
        first = not self.settings.server_url
        self.settings.__dict__.update(s.__dict__)
        if first or self.with_windows.isChecked() != shortcuts.starts_with_windows():
            try:
                shortcuts.set_up(own_program(), self.with_windows.isChecked())
            except Exception as exc:  # some PCs don't allow it, and nothing else depends on it
                self._tell(f"Saved, but the shortcut couldn't be made: {exc}")
                return
        if first and self.opens_with:
            self._tell("")
            self.pages.setCurrentWidget(self.last)
            self.cancel.hide()
            self.anyway.hide()
            self.save.setText("Try it")
            self.save.clicked.disconnect()
            self.save.clicked.connect(self.accept)
            self.save.setFocus()
            return
        self.accept()


class Box(QLineEdit):
    """The text box. It says when the person is writing, so the agent leaves the keyboard alone."""

    writing = Signal(bool)
    around = Signal(bool)  # the cursor is in it, or has left

    def __init__(self) -> None:
        super().__init__()
        self.textEdited.connect(lambda text: self.writing.emit(bool(text)))

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        self.around.emit(True)

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self.around.emit(False)
        self.writing.emit(False)


class Overlay(QWidget):
    event_in = Signal(str, object)
    voice_in = Signal(str, str)
    hotkey = Signal()
    tuned = Signal(object)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.cleaner = Cleaner(self)
        self._windows: dict[type, QDialog] = {}  # Settings and Activity, while they are open
        self._wish = ""  # what the person asked for, to carry over a restart
        self._tuning, self._tries, self._quiet = False, 0, time.monotonic()
        self._untuned = settings  # as they were when the tuning began
        self.tuned.connect(self._keep_tuning)
        self.tuner = QTimer(self, interval=3000, timeout=self._tune)  # started with the app itself, not in tests
        self.agent = Agent(settings, self.event_in.emit, self.hotkey.emit, Learned(), Icons())
        self.voice = voice.Voice(self.voice_in.emit)
        self.voice.nearest, self.voice.only_me = settings.nearest, settings.only_me
        self.voice.names = lambda: self.agent.names()
        self.marks = Marks(self._submit)
        self.marks.home = lambda: screen_at(*self.agent.watcher.origin)  # on the screen it is working on
        self.marks.work = self._work_area
        self.marks.behind = self._brightness
        self.marks.decide = self.agent.answer
        self.marks.gone = lambda name: self.agent.shown.pop(name, None)
        self.marks.hovering = lambda on: setattr(self.agent, "hovering", on)
        self.agent.executor.moving = lambda: cursor.show(True)  # from its first move on, not while it only looks or explains
        self.lines: list[tuple[str, str]] = []  # what happened, for the Activity window
        self._download = ""  # "", "offered" or "running"
        self._arrived, self._her = "", False  # what was last said about a download, and whether Hadley was asked for
        self._hearing = ""  # what the microphone is doing
        self._words = ""  # what the person is saying, while they say it
        self._title = ""  # what it is working on
        self._finished = False  # the latest news is the result, so it outlives the task
        self._news = ""  # the latest thing to say in the pill
        self._spoken = self._understood = ""  # the last thing they said, for good and for as long as it is shown
        self._shown_at = 0.0  # when the message under the bar appeared
        self._wrong = False  # and whether it is that something failed
        self._announced = False
        self._doing = ""  # the step it is on, for whoever points at the bar
        self._ended = 0.0  # when the last work ended
        self._part = (0, 0)  # how far it is in a long job
        self._steps: list[tuple[str, bool]] = []  # and its steps, with whether they are done
        self._asked_for = (0, 0)  # requests finished, and all of them
        self._parts: list[str] = []  # the answers to those that are finished
        self.talker = speak.Talker()
        self._other_voice = -600.0  # when they were told that another voice is left out
        self._choices, self._left_out = [], -60.0  # the answers offered, and when words were last left out as somebody else's
        self.agent.also = self.voice.also
        self.voice.answering = self.agent.making
        self.voice.ours = lambda text, began, follows: self.talker.mine(text, began, follows) and not self._chosen(text)
        self.talker.waits = lambda: self.agent.talking
        self.talker.tell = self.event_in.emit
        self.talker.renew = self.voice.look_again
        self.talker.open = lambda: self.voice.on and not self.voice.muted
        self.cleaner.speaking = lambda: self.talker.saying or self.agent.talking or self.talker.open() and self.voice.loudness > 0
        self._by_voice = False  # how the last request came
        self._told = True  # nobody needs to be called over
        self._unread: tuple[str, str, float] | None = None  # a result that is on the screen, in case it leaves it before anybody is back
        self._drag: QPoint | None = None
        self._side = "centre"
        self._on = ""  # the name of the screen it was moved to, if not the main one
        app = QGuiApplication.instance()
        for change in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            change.connect(lambda *_: QTimer.singleShot(300, self._screens_changed))
        self.setWindowTitle("Flugs")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(400)
        self._build()
        self._dress()
        app.styleHints().colorSchemeChanged.connect(lambda *_: QTimer.singleShot(200, self._dress))
        self.event_in.connect(self._on_event)
        self.voice_in.connect(self._on_voice)
        self.hotkey.connect(self._toggle_window)
        self._about: tuple[int, str] | None = None  # the window and page a message below the bar is about
        self.fade = QTimer(self, singleShot=True, timeout=lambda: (self._say(""), self._gone_unread()))
        self.glance = QTimer(self, singleShot=True, interval=PLAN_SHOWN, timeout=self._show_todo)
        self.read = QTimer(self, singleShot=True, timeout=self._put_message_away)
        self.seen = QTimer(self, singleShot=True, timeout=self._seen)
        self.call = QTimer(self, interval=5000, timeout=self._still_waiting)
        self.nudge = QTimer(self, interval=LISTENING_REMINDER * 1000, timeout=self._remind)
        self.clear_way = QTimer(self, interval=700, timeout=self._keep_tidy)
        self.clear_way.start()
        self.slow = QTimer(self, interval=500, timeout=self._watch_connection)
        self.settle = QTimer(self, singleShot=True, interval=4000, timeout=self._make_small)
        self._opening = None  # the box while it grows
        self.tray = self._tray()
        self._show_state(IDLE)

    def _tray(self) -> QSystemTrayIcon | None:
        """The icon next to the clock, for when the indicator is put away."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(QIcon(ICON), self)
        tray.setToolTip("Flugs")
        self._tray_menu = self._menu()
        self._tray_menu.insertAction(self._tray_menu.actions()[0], self._tray_menu.addAction("Open", self._bring_up))
        self._tray_menu.insertAction(self._tray_menu.actions()[1], self._tray_menu.addAction("Stop", self._halt))
        self._tray_menu.insertAction(self._tray_menu.actions()[2], self._tray_menu.addAction("Microphone on or off", self._toggle_mic))
        tray.setContextMenu(self._tray_menu)
        tray.activated.connect(lambda why: self._bring_up() if why == QSystemTrayIcon.ActivationReason.Trigger else None)
        tray.messageClicked.connect(self._bring_up)
        tray.show()
        return tray

    def _bring_up(self) -> None:
        self.showNormal()
        self.raise_()
        self._open_box(True)
        win32.activate(int(self.winId()), 0.1)
        self.input.setFocus()

    def _watch_connection(self) -> None:
        since = self.agent.waiting
        self.lag.setText("Thinking" if self.agent.thinking else "Waiting for the model")
        self.lag.setVisible(bool(since) and time.monotonic() - since > SLOW and self.message.isHidden() and self.ask.isHidden())  # one thing at a time
        QTimer.singleShot(0, self._refit)

    def _build(self) -> None:
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        centre = Qt.AlignmentFlag.AlignHCenter
        self.orb = Orb(behind=12)
        self.orb.level = lambda: self.voice.loudness
        self.orb.clicked.connect(self._toggle_box)
        col.addWidget(self.orb, 0, centre)

        self.box = QFrame(objectName="box")
        self.box.setFixedSize(BOX, 40)
        entry = QHBoxLayout(self.box)
        entry.setContentsMargins(7, 0, 7, 0)
        entry.setSpacing(4)
        self.dot = Orb(24, 2)  # the same thing, small, while the box is open
        self.dot.level = self.orb.level
        self.input = Box()
        self.input.returnPressed.connect(self._send)
        self.input.writing.connect(self._writing)
        self.input.around.connect(self._light_up)
        self.mic = IconButton("Mic", "mic", "Talk instead of typing (Ctrl+D)")
        self.mic.clicked.connect(self._toggle_mic)
        self.mute = IconButton("Mute", "muted", "Stop hearing you for now (Ctrl+M)")
        self.mute.clicked.connect(self._toggle_mute)
        self.mute.hide()
        more = IconButton("More", "more", "Settings and more")
        more.clicked.connect(lambda: self._menu().exec(more.mapToGlobal(QPoint(0, more.height() + 8))))
        self.more = more  # always last and always there: nothing may appear under the mouse on the way to it
        for w in (self.dot, self.input, self.mic, self.mute, more):
            entry.addWidget(w)
        col.addWidget(self.box, 0, centre)
        self.gap = QWidget()
        self.gap.setFixedHeight(6)
        col.addWidget(self.gap)

        self.pill = QFrame(objectName="pill")
        row = QHBoxLayout(self.pill)
        self.pill.setFixedHeight(30)
        row.setContentsMargins(13, 0, 5, 0)
        row.setSpacing(6)
        self.job, self.status = Words("job"), Words("status")
        self.stop_btn = IconButton("Stop", "stop", "Stop", "halt", 20)
        self.stop_btn.clicked.connect(self._halt)
        for w in (self.job, self.status, self.stop_btn):
            row.addWidget(w)
        col.addWidget(self.pill, 0, centre)
        col.addSpacing(6)

        self.todo = QLabel(objectName="todo")  # the steps of a long job: for a moment when they are made, and whenever the box is open
        self.todo.setTextFormat(Qt.TextFormat.RichText)
        self.todo.setWordWrap(True)
        self.todo.hide()
        col.addWidget(self.todo, 0, centre)

        self.lag = QLabel("Waiting for the model", objectName="lag")
        self.lag.hide()
        col.addWidget(self.lag, 0, centre)

        self.ask = QFrame(objectName="ask")
        ask_col = QVBoxLayout(self.ask)
        ask_col.setContentsMargins(16, 12, 12, 12)
        self.ask_text = QLabel()
        self.ask_text.setTextFormat(Qt.TextFormat.PlainText)
        self.ask_text.setWordWrap(True)
        ask_col.addWidget(self.ask_text)
        answers = QHBoxLayout()
        allow, deny = button("Allow once", "primary"), button("Don't allow")
        allow.clicked.connect(lambda: self.agent.answer(True))
        deny.clicked.connect(lambda: self.agent.answer(False))
        answers.addStretch()
        answers.addWidget(deny)
        answers.addWidget(allow)
        ask_col.addLayout(answers)
        col.addWidget(self.ask)

        self.message = QLabel(objectName="message")
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.message.setCursor(Qt.CursorShape.PointingHandCursor)  # a click puts it away
        self.message.hide()
        col.addWidget(self.message, 0, centre)
        col.addStretch()  # when something below goes, the bar itself stays where it is
        self.orb.hide()

        QShortcut(QKeySequence("Ctrl+D"), self, activated=self._toggle_mic)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._toggle_mute)

    def _dress(self) -> None:
        """Put on the colours, light or dark as Windows is."""
        self.setStyleSheet(theme.fill(theme.BAR))
        self.marks.dark = theme.dark()

    def _light_up(self, on: bool) -> None:
        self.box.setProperty("busy", on)
        QTimer.singleShot(0, self._show_pill)
        self.box.style().unpolish(self.box)
        self.box.style().polish(self.box)

    def _make_small(self) -> None:
        """Work has begun, so the box makes room, unless someone is about to write in it."""
        if self.agent.state == IDLE or self.box.isHidden():
            return
        if self.input.text() or self.isActiveWindow() or self.geometry().contains(QCursor.pos()):
            self.settle.start()
            return
        self._open_box(False)

    def _menu(self) -> QMenu:
        menu = plain_menu(QMenu(self))
        for name, fill in (("Examples", self._list_examples), ("Model", self._list_models)):
            part = plain_menu(QMenu(name, menu))
            part.aboutToShow.connect(lambda fill=fill, part=part: fill(part))
            menu.addMenu(part)
        menu.addSeparator()
        for name, act in (("Settings", self._settings), ("Activity", self._activity), ("Clear the screen", self._clear_marks),
                          (AS_ADMIN, None if win32.is_admin() else self._as_admin),
                          ("", None), ("Hide", self.showMinimized), ("Quit", self.close)):
            if act:
                menu.addAction(name, act)
            elif not name:
                menu.addSeparator()
        return menu

    def _list_models(self, menu: QMenu) -> None:
        menu.clear()
        for p in self.settings.servers:
            a = menu.addAction(connect.short_name(p["model"]), lambda p=p: self._use(p))
            a.setCheckable(True)
            a.setChecked((p["server_url"], p["model"]) == (self.settings.server_url, self.settings.model))
        menu.addAction("Add another…", lambda: self._settings(another=True))

    def _use(self, profile: dict) -> None:
        self.settings.use(profile)
        self._store()
        self._tell(f"Now using {connect.short_name(profile['model'])}.")

    def _tune(self) -> None:
        """Once per server, while nobody needs it, find its quickest settings and correct its aim. Made-up pictures only."""
        busy = self.agent.state != IDLE or self.agent.talking or time.monotonic() < self.agent.typing_until
        self._quiet = time.monotonic() if busy else self._quiet
        profile = self.settings.profile()
        if busy or self._tuning or self._tries >= 2 or not self.settings.server_url or profile and profile.get("tuned") and profile.get("strict_form") \
                or time.monotonic() - self._quiet < 8:
            return
        self._tuning = True
        s, lines = copy.deepcopy(self.settings), []
        self._untuned = copy.deepcopy(self.settings)

        def work():
            out = None
            try:
                halt = lambda: self.agent.state != IDLE or self.agent.talking  # noqa: E731
                out = (check.run_form if profile and profile.get("tuned") else check.run)(s, get_key(s.server_url), lines.append, halt)
            except check.Halted:
                pass
            except Exception as exc:
                lines.append(f"{type(exc).__name__}: {exc}")
                out = False
            self.tuned.emit((s, out, lines))

        threading.Thread(target=work, daemon=True, name="tune").start()

    def _keep_tuning(self, result: tuple) -> None:
        s, worked, lines = result
        self._tuning, self._quiet = False, time.monotonic()
        if worked is None:
            return  # they wanted something meanwhile, so it starts again later
        self._tries += 1
        for line in lines:
            self._log("info", line)
        if worked and (s.server_url, s.model) == (self.settings.server_url, self.settings.model):
            for k in PER_SERVER:
                if getattr(self.settings, k) == getattr(self._untuned, k):  # or it was changed meanwhile, and that counts
                    setattr(self.settings, k, getattr(s, k))
            self.settings.note_server(tuned=True)
            self._store()

    def _as_admin(self, carry_on: bool = False) -> None:
        """Start again with administrator rights, which Windows asks the person about."""
        if carry_on and self._wish:
            try:
                RESUME.write_text(json.dumps({"text": self._wish, "at": time.time()}), "utf-8")
            except OSError:
                pass  # then they'll have to ask again
        if win32.run_as_admin(own_program(), "-m flugs --again", str(Path(__file__).resolve().parent.parent)):
            self.close()
        else:
            RESUME.unlink(missing_ok=True)
            self._tell("Not restarted, because Windows didn't get your permission.")

    def _carry_on(self) -> None:
        """Go on with what was asked just before a restart as administrator."""
        try:
            saved = json.loads(RESUME.read_text("utf-8"))
            text, age = saved["text"], time.time() - saved["at"]
        except (OSError, ValueError, KeyError, TypeError):
            text, age = "", 1e9
        RESUME.unlink(missing_ok=True)
        if isinstance(text, str) and text and 0 <= age < RESUME_WITHIN and win32.is_admin():
            self._submit(f"{text}\n(Flugs has just been restarted as administrator. Part of this may be done already, so look at the open windows first.)")

    # ------------------------------------------------------ behaviour

    def launch(self) -> None:
        self.show()
        self._refit()
        self._update_overlays()
        self._on_show()
        if not win32.hide_from_capture(int(self.winId())):
            self._tell("This window can't be hidden from the model's view, so keep it clear of your work.")
        self.agent.start()
        self.agent.takeover.ready.wait(2)
        if not self.agent.takeover.hook_ok:
            self._tell("The Esc shortcut isn't available. Use the mouse or the Stop button instead.")
        if not self.settings.server_url:
            QTimer.singleShot(200, self._settings)  # nothing works without a server, so ask for it straight away
        self.input.setFocus()
        if voice.model_ready():
            self.voice.warm_up()
        QTimer.singleShot(1500, self.marks.prepare)
        self.agent.shows_cards = True
        self._carry_on()
        if not self._wish and (left := self.agent.bring_back()):
            left = left if len(left) < 90 else left[:88].rsplit(" ", 1)[0] + "…"
            self._tell(f"“{left}” wasn't finished when Flugs closed. Say “continue” to go on with it.")

    def _send(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        if not self.settings.server_url:
            self._settings()
            return
        self.input.clear()
        self._writing(False)
        self._take(text)

    def _take(self, text: str, spoken: bool = False) -> None:
        """What the person says or types, by what is on the screen at that moment. Both ways mean the same."""
        state, asked = self.agent.state, bool(self.marks.question)
        if self._chosen(text):  # one of the answers offered, even if it sounds like something else: “One minute”, “Cancel”
            self._submit(text, spoken)
            return
        if voice.is_stop(text) and (self.talker.saying or self.talker.echoing and not asked):
            self.talker.hush()
            if state == IDLE:
                return  # it only had to be quiet
        if state in (REVIEW, CONFIRM):
            yes = GO_ON.fullmatch(voice.bare(text)) or names_it(text, self.agent.reviewing, self.marks.go) or ALLOWS.fullmatch(voice.bare(text))
            if voice.declines(text):
                self.talker.hush()
                self.agent.answer(False)
                return
            if yes and state == REVIEW:
                self.agent.answer(True)
                return
            if yes:  # anyone in the room can say yes, and a program can type it, so this approval always takes a click
                self._tell("To allow this, press the button on the card.")
                return
        elif state == IDLE and asked and voice.asks_for_time(text):
            self.talker.hush()  # they're still thinking, so the question stays
            return
        elif not asked and (self.agent.just_stopped and voice.settles(text) or state == IDLE and voice.broken_off(text)):
            self.talker.hush()
            self._tell("Stopped. Say “continue” to go on with it." if self.agent.just_stopped else "All right, I'm leaving that.")
            return
        self._submit(text, spoken)

    def _chosen(self, text: str) -> bool:
        """Whether this is one of the choices of the question on the screen: "Priya", after "Priya or Rahul?"."""
        return bool(self.marks.question) and voice.bare(text).casefold() in {voice.bare(x).casefold() for x in self._choices}

    def _answers_aloud(self) -> bool:
        return self.settings.speak == "always" or self.settings.speak == "voice" and self._by_voice

    def _aloud(self, text: str) -> None:
        if self._answers_aloud():
            self.talker.by = self.settings.voice_name
            self.talker.say(text)

    def _submit(self, text: str, spoken: bool = False) -> None:
        self._by_voice, chosen = spoken, self._chosen(text)
        self._unread = None  # they are here
        self.talker.hush()
        if self._answers_aloud():
            self.talker.by = self.settings.voice_name
            self.talker.warm()
        self.marks.close_question()
        if text == AS_ADMIN and not win32.is_admin():
            self._as_admin(carry_on=True)
            return
        if not chosen and (profile := connect.named(text, self.settings.servers)):
            self._use(profile)
            return
        self._update_overlays()
        self.message.hide()
        self._log("user", f"🎙 {text}" if spoken else text)
        if not self.agent.busy:
            self._asked_for, self._part, self._parts = (0, 1), (0, 0), []  # what was counted belongs to the last job
            self._steps = []
        if voice.holds(text) and self.agent.busy and not chosen:  # typed or spoken: at once, without asking the model what it might mean
            self.agent.stop()
            return
        if chosen:
            pass  # the words of a button are an answer, whatever else they could mean
        elif fact := REMEMBER.fullmatch(text.strip()):
            self._remember(fact[1].strip())
        elif self.agent.rules and NO_MORE.fullmatch(text.strip()):  # without any, “clear the rules” is about something else, as in Excel
            self.agent.rules = []
            self.voice.claps = False
            self._tell("Forgotten. No standing rules are left.")
            return
        elif FROM_NOW_ON.search(text):
            self.agent.rules = [r for r in self.agent.rules if r != text][-9:] + [text]
            self.voice.claps = any(CLAP.search(r) for r in self.agent.rules)
        elif OTHER_SCREEN.fullmatch(text.strip()):
            screens = QGuiApplication.screens()
            self._on = screens[(screens.index(self._screen()) + 1) % len(screens)].name()
            self._refit()
            return
        elif m := MOVE_SELF.fullmatch(text.strip()):
            self._side = {"left": "left", "right": "right"}.get(m[1].lower(), "centre")
            self._refit()
            return
        self._title = title(text)
        if self._title and not text.rstrip(".!?, \n").lower().endswith(self._title.split()[-1].lower()):
            self._title += "…"  # until the model has given it a name
        answering = self.agent.state != IDLE or self.agent._asked
        self._wish = f"{self._wish}\n{text}"[-2000:] if answering and self._wish else text
        self.agent.spoken = spoken
        self.agent.submit(text)

    def _remember(self, fact: str) -> None:
        self.settings.memory = [m for m in self.settings.memory if m != fact][-49:] + [fact]
        self._store()
        self._tell(f"I'll remember: {fact}")

    def _store(self) -> None:
        try:
            self.settings.save()
        except OSError as exc:
            self._tell(f"Couldn't save the settings: {exc}")

    def _writing(self, on: bool) -> None:
        self.agent.typing_until = time.monotonic() + TYPING_HOLD if on else 0.0
        if on:
            self.agent.warm()

    def _halt(self) -> None:
        """Stop the task; with no task running, stop listening."""
        if self.agent.busy:
            self._ended = time.monotonic()
            self.talker.hush()
            self.agent.stop()
        elif time.monotonic() < self._ended + 1.5:
            self.talker.hush()  # meant for the work, which ended in that moment or had been stopped by the click before
        elif self.voice.on:
            self.voice.stop()
            self._tell("The microphone is off. Press Mic to talk to me again.")

    def _update_overlays(self) -> None:
        self.agent.executor.overlays = [int(self.winId()), *self.marks.handles()]

    def _brightness(self, place_: QRect) -> float | None:
        """How light the screen is there. Our own windows are never in the picture."""
        screen = QGuiApplication.screenAt(place_.center())
        if not screen:
            return None
        (x, y), k = (screen.geometry().x(), screen.geometry().y()), screen.devicePixelRatio()
        return self.agent.watcher.light((round(x + (place_.left() - x) * k), round(y + (place_.top() - y) * k),
                                         round(x + (place_.right() - x) * k), round(y + (place_.bottom() - y) * k)))

    def _work_area(self) -> tuple | None:
        hwnd = win32.foreground()
        if win32.is_own(hwnd):
            hwnd = self.agent._last_window
        return win32.window_rect(hwnd) if hwnd and win32.user32.IsWindow(hwnd) else None

    def _clear_marks(self) -> None:
        self.marks.clear()
        self._update_overlays()

    # ------------------------------------------------------ voice

    def _toggle_mute(self) -> None:
        if self.voice.on:
            self.voice.muted = not self.voice.muted

    def _toggle_mic(self) -> None:
        if self._download == "running":
            return
        if self.voice.on:
            self.voice.stop()
        elif voice.model_ready():
            self.voice.start()
            self._open_box(False)
        elif not self._download and not fetch.ITSELF:
            self._download = "offered"
            self._tell("Voice needs a one-time download of about 660 MB. Press Mic again to start it.")
        else:
            self._download = "running"
            self._arriving("Getting the speech model, once. You can type meanwhile.")

            def work():
                try:
                    voice.download_model(self._counted("Getting the speech model, once. You can type meanwhile"))
                    self.voice_in.emit("downloaded", "")
                except Exception as exc:
                    self.voice_in.emit("download failed", f"I couldn't get the speech model. {exc if isinstance(exc, fetch.Trouble) else repr(exc)} "
                                                          "What has arrived is kept. Press Mic to go on.")

            threading.Thread(target=work, daemon=True, name="fetch").start()

    def _counted(self, what: str) -> Callable[[int, int], None]:
        """Says how far a download is, about once a second."""
        last = 0.0

        def told(done: int, whole: int) -> None:
            nonlocal last
            if time.monotonic() - last > 1:
                last = time.monotonic()
                self.voice_in.emit("downloading", f"{what}: {done / 1e6:.0f} of {whole / 1e6:.0f} MB")
        return told

    def _arriving(self, text: str) -> None:
        """How far a download is. It never takes the place of anything else that is being said."""
        if self.message.isHidden() or self.message.text() == self._arrived:
            self._arrived = text
            self._tell(text, log=False, stays=True)

    def _get_hadley(self) -> None:
        """The voice of Windows answers until she is there."""
        if not fetch.ITSELF or self._her or self.settings.speak == "never" or self.settings.voice_name != "hadley" or not fetch.missing(fetch.SPEAKS):
            return
        self._her = True  # once in a run is enough

        def work():
            try:
                fetch.get(fetch.SPEAKS, self._counted("Getting Hadley's voice, once. Until then the voice of Windows answers"))
                self.voice_in.emit("she came", "")
            except Exception as exc:
                print(f"Hadley couldn't be downloaded: {exc!r}", file=sys.stderr)
                self.voice_in.emit("she came", "Hadley's voice couldn't be downloaded, so the voice of Windows answers. I'll try again at the next start.")

        threading.Thread(target=work, daemon=True, name="fetch").start()

    def _on_voice(self, kind: str, text: str) -> None:
        if kind == "clap":
            if self.voice.claps:
                self._log("user", "👏")
                self.agent.submit("(The user clapped.)")
            return
        if kind == "likely":
            self._likely(text)
            return
        if self.voice.muted and self.voice.on and kind in ("listening", "hearing", "words", "thinking"):
            kind, text = "muted", ""  # it was on its way when they muted it
        if kind == "hearing":
            self._understood = ""  # something new is being said
            self.talker.sound()
        elif kind in ("listening", "played", "overheard", "muted", "off"):
            self.talker.nothing(own=kind in ("played", "overheard") and self.talker.echoing)
        if kind == "listening" and self.settings.speak != "never":
            self.talker.by = self.settings.voice_name
            self.talker.warm()  # so that the first answer is as quick as the others
            self._get_hadley()
        if kind in ("hearing", "thinking") and self.talker.quiet_for < speak.LATE:
            # It may well be our own voice; the words will tell. But if it's them, what is about to happen has to wait
            self.agent.talking = self.voice.on and self.agent.state == REVIEW
            return
        if kind == "words" and self.talker.echoing:
            self.talker.hush()  # these are theirs, or they wouldn't have come this far
        if kind in ("words", "muted", "off"):
            self.agent.forget_guess()  # there was more to come, or nothing will
        if kind in ("words", "heard"):
            self.agent.spoke = time.monotonic()  # before it hears that they have finished
        self.agent.talking = kind in ("hearing", "words", "thinking") and self.voice.on
        if kind != "thinking":  # the words stay up until the whole phrase takes their place
            self._words = text if kind == "words" else ""
        if kind in ("hearing", "words") and self.agent.talking:
            self.agent.read_ahead(self._words)
        if kind == "downloading":
            self._arriving(text)
        elif kind == "she came":
            if self.message.text() == self._arrived:
                self.message.hide()
            if text:
                self._log("info", text)
            else:
                self.talker.warm()
        elif kind in ("downloaded", "download failed"):
            self._download = ""
            self.message.hide()
            if kind == "downloaded":
                self.voice.start()
            else:
                self._tell(text)
        elif kind == "heard":
            self.nudge.start()
            self._spoken = text
            self._understood = text  # stays for a glance, also when the work has begun: whoever was misheard sees it at once
            self.seen.start(min(3000, 1000 + 100 * len(text.split())))
            self._show_pill()
            self._heard(text)
        elif kind == "recognised":
            self._tell("I know your voice now, and only listen to you.")
        elif kind == "stranger" and text:
            if time.monotonic() > self._other_voice + 600:  # it may be a colleague who talks all day
                self._other_voice = time.monotonic()
                self._tell("I hear somebody, but further away or in another voice than before, so I left that out. If it's you, say it again a little closer." if text == "further" else
                           "I'm following the voice I heard before, so I left that out. If it was meant for me, say it again a little louder.")
        elif kind == "stranger":
            self._tell("That isn't the voice I know, so I'm not acting on it. If it's you, turn off “Only listen to my voice” in Settings.")
        elif kind == "microphone":
            self._tell(f"Listening through “{text}” now.")
        elif kind == "silenced":
            self._hearing = "silenced"  # until it can be heard again
            self._tell(f"{f'“{text}”' if text else 'The microphone'} is muted in Windows or by its own switch, so I can't hear you.")
            self._show_pill()
        elif kind == "unclear":
            self._tell("I can hear you, but I can't make out the words. Try a little closer to the microphone.")
        elif kind == "lost":
            self._tell("The microphone stopped while you were speaking, so I didn't get that. Please say it again.")
        elif kind == "away":
            self._hearing = "away"  # until one is there again
            self._tell(f"{text} I'll go on listening as soon as one is there.")
        elif kind == "overheard":  # the words themselves are nobody's business
            self._log("info", "Ignored something this PC's own speakers said.")
        elif kind == "left out":
            if time.monotonic() > self._left_out + 30:  # not once for every sentence of a talk nearby
                self._log("info", "Left out words that sounded like somebody else, or came from further away.")
            self._left_out = time.monotonic()
        elif kind == "played":
            pass
        elif kind == "error":
            self._tell(text)
        elif kind == "off":
            self._hearing = ""
            self.nudge.stop()
            self._show_pill()
        elif self.voice.on:
            if not self._hearing:
                self.nudge.start()
            self._hearing = "hearing" if kind == "words" else kind
            self._show_pill()

    def _likely(self, text: str) -> None:
        """They seem to have finished. Ask the model already; nothing is done until it's certain."""
        if self.settings.server_url and not any(p.fullmatch(text.strip()) for p in (REMEMBER, NO_MORE, OTHER_SCREEN, MOVE_SELF)) \
                and not FROM_NOW_ON.search(text):
            self.agent.guess(text)
        else:
            self.agent.no_guess(text)

    def _heard(self, text: str) -> None:
        if not self._chosen(text) and voice.bare(text).lower() in ("", "please", "so", "and", "the", "a"):
            return  # only a sound of thinking, or the end of what was said before
        text = arrange.numbered(text)
        if not self.settings.server_url and self.agent.state == IDLE:
            self._tell(f"Heard “{text}”. Add your model server in Settings to act on it.")
        else:
            self._take(text, spoken=True)

    def _remind(self) -> None:
        if self.agent.state == IDLE and self._hearing not in ("muted", "silenced", "away"):
            self._tell("Still listening. Press ■ to switch the microphone off.")

    # ------------------------------------------------------ window

    def _put_up(self, dialog: QDialog, closed: Callable[[], None] = lambda: None) -> None:
        """Beside the bar and the cards, never instead of them: Stop and Cancel have to work whatever is open."""
        kind = type(dialog)

        def over(*_) -> None:
            if self._windows.get(kind) is dialog:
                del self._windows[kind]
            dialog.deleteLater()
            closed()
        self._windows[kind] = dialog
        dialog.finished.connect(over)
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _settings(self, another: bool = False) -> None:
        if dialog := self._windows.get(SettingsDialog):
            dialog.raise_()
            dialog.activateWindow()
        else:
            dialog = SettingsDialog(self.settings, shortcut=self.agent.takeover.hotkey,
                                    instead=self.talker.hadley.why_not if self.settings.voice_name == "hadley" else "")
            self._put_up(dialog, self._settings_closed)
        if another:
            dialog._change_server()

    def _settings_closed(self) -> None:
        if not self.settings.learn:
            self.agent.learned.forget()
            self.agent.icons.forget()
        self._apply_colours()
        self._on_show()

    def _on_show(self) -> None:
        """Let screen recorders see our windows, or hide them again. The model's own pictures never have them."""
        on = self.settings.in_recordings
        if on == win32.on_show():
            return
        if on and not eye.works():
            self.settings.in_recordings = False
            self.settings.save()
            self._tell("This PC can't show Flugs in recordings without the model seeing it too, so it stays hidden.")
            return
        win32.show_to_recorders(on)

        def tell_windows():
            for hwnd in win32.own_windows():
                win32.hide_from_capture(hwnd)
        QTimer.singleShot(400 if on else 0, tell_windows)  # by then the model's pictures are taken the other way

    def _activity(self) -> None:
        if before := self._windows.get(QDialog):
            before.close()  # what it says is old by now
        dialog = QDialog()
        dialog.setStyleSheet(theme.fill(theme.DIALOG))
        dialog.setWindowTitle("Flugs activity")
        dialog.resize(520, 420)
        try:
            about = [*details.lines(self.agent), ""]
        except Exception as exc:  # the list itself matters more
            about = [f"(no details: {type(exc).__name__})", ""]
        text = QPlainTextEdit("\n".join([*about, *(f"{'You: ' if kind == 'user' else ''}{line}" for kind, line in self.lines)]))
        text.setReadOnly(True)
        QVBoxLayout(dialog).addWidget(text)
        self._put_up(dialog)

    def _apply_colours(self) -> None:
        self.marks.colours = (self.settings.card_background, self.settings.card_text)
        self._whose_voice()

    def _whose_voice(self) -> None:
        was, now = self.voice.only_me, self.settings.only_me
        self.voice.nearest, self.voice.only_me = self.settings.nearest, now
        if was and not now:
            voice.whose.forget()
        if was != now:
            self.voice.know(voice.whose.remembered() if now else None)

    def _toggle_window(self) -> None:
        """The keyboard shortcut: bring it up ready to type, or put it away."""
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            self.showMinimized()
            return
        self._bring_up()
        if self.settings.listen and not self.voice.on and (voice.model_ready() or fetch.ITSELF):
            self._toggle_mic()

    def _toggle_box(self) -> None:
        self._open_box(self.box.isHidden())

    def _open_box(self, on: bool) -> None:
        """One thing with two forms: a ball with a few words under it, or a box to write in."""
        grows = on and self.box.isHidden() and self.isVisible()
        self.box.setVisible(on)
        self.orb.setVisible(not on)
        if self._opening:
            self._opening.stop()
            self._opening = None
        if grows:
            self._opening = theme.glide(self, 60, BOX, 200, lambda w: self.box.setFixedWidth(round(w)), self._opened)
        else:
            self.box.setFixedWidth(BOX)
        if on:
            self.input.setFocus()
            self.agent.warm()
        self._show_pill()
        self._refit()

    def _opened(self) -> None:
        self._opening = None

    # ------------------------------------------------------ examples, steps and notifications

    def _list_examples(self, menu: QMenu) -> None:
        """A few things to ask in the app the person was in."""
        menu.clear()
        hwnd = win32.foreground()
        hwnd = self.agent._last_window if win32.is_own(hwnd) else hwnd
        for text in telling.examples(win32.describe(hwnd) if hwnd else None):
            menu.addAction(text, lambda text=text: self._take_example(text))

    def _take_example(self, text: str) -> None:
        """Put it in the text box to be sent or changed. What has to be filled in is selected."""
        self._open_box(True)
        self.input.setText(text)
        self.input.setFocus()
        if (at := text.find("…")) >= 0:
            self.input.setSelection(at, 1)

    def _step(self, text: str) -> None:
        """What is being done now, for whoever points at the bar."""
        self._doing = text or self._doing
        self._show_tips()

    def _show_tips(self, said: str = "") -> None:
        """How far it is and what it is doing, in full. The bar itself only says what it is about."""
        at = []
        if self.agent.state == WORKING:
            at = [f"{min(self._part[0] + 1, self._part[1])} of {self._part[1]}" if self._part[1] > 1 else "",
                  f"{self._asked_for[0]} of {self._asked_for[1]} done" if self._asked_for[1] > 1 else "", "" if said else self._doing]
        tip = " · ".join(x for x in [*at, said] if x)
        self.status.setToolTip(tip)
        self.job.setToolTip("\n".join(x for x in (self._wish, tip) if x))

    def _keep_tidy(self) -> None:
        self.marks.make_way()
        if self.agent.state != IDLE:
            return
        if not self.marks.question:  # what is shown beside a question may be needed to answer it
            self.marks.tidy(self._ended, self.agent.takeover.last_touch)
        front = win32.foreground()
        front = self.agent._last_window if win32.is_own(front) else front
        if self._about and not self.message.isHidden() and not self.message.underMouse() and self._read_by_now():  # “please have a look there”: they have, or it's gone
            hwnd, page = self._about
            if not win32.user32.IsWindow(hwnd) or marks.page_name(hwnd) != page:
                self._put_message_away()
        if self.marks.question_over(front, self.agent.takeover.last_touch):
            self._news = " ".join(self.marks.question.text.split())  # still there to be answered, but out of the way
            self.marks.close_question()
            self._ended = time.monotonic()
            self._show_pill()

    def _read_by_now(self) -> bool:
        """Whether the message has been there long enough to be read once. Its page may change in the very moment it appears."""
        return time.monotonic() - self._shown_at > 2 + 0.3 * len(self.message.text().split())

    def _put_message_away(self) -> None:
        self.message.hide()
        self._show_pill()
        self._refit()
        self._gone_unread()

    def _call_over(self, kind: str, title: str, text: str) -> None:
        """Tell the person through Windows, but never while it can be seen here: the same thing twice is one too many."""
        self._unread = None
        if self._in_sight():
            if kind == "done":
                self._unread = title, text, time.monotonic() - self.agent._began
        elif self.settings.notify:
            self._told = True
            notify.show(self.tray, title, text)

    def _in_sight(self) -> bool:
        """Is what Flugs itself shows on the screen? A question has its own card, also while the bar is put away."""
        card = self.marks.question
        return not win32.locked() and (self.isVisible() and not self.isMinimized() or bool(card and card.isVisible()))

    def _gone_unread(self) -> None:
        """The result has left the screen. If they were away all the time, and it wasn't said aloud either, Windows keeps it for them."""
        if not self._unread or self._news or not self.message.isHidden():
            return
        (title, text, took), self._unread = self._unread, None
        if self.settings.notify and not self._answers_aloud() and notify.missed(took, time.monotonic() - self.agent.takeover.last_touch):
            notify.show(self.tray, title, text)

    def _needs_them(self, title: str, text: str) -> None:
        self._told, self._need = False, (title, text)
        self._still_waiting()
        self.call.start()

    def _still_waiting(self) -> None:
        if self._told or not (self.marks.question or self.agent.state == CONFIRM):
            self.call.stop()
            return
        self._call_over("needs", *self._need)

    def _on_event(self, kind: str, value: object) -> None:
        if kind in ("doing", "did", "step"):
            self.marks.outgrown(self.agent.fresh)
        if kind == "state":
            self._show_state(*value)
        elif kind == "job":  # the model says in a few words what their long sentence comes down to
            if name := " ".join(str(value).split()[:6])[:40].strip(" .,;:"):
                self._title = name[:1].upper() + name[1:]
                self._show_pill()
        elif kind == "plan":
            self._part, before = value, {s for s, _ in self._steps}
            self._steps = [(s, done) for s, done in list(self.agent.plan.steps)]
            if len(self._steps) > 1 and not before & {s for s, _ in self._steps}:  # a new plan, not a tick or a change to it
                self.glance.start()
            self._show_pill()
        elif kind == "rules":
            self.voice.claps = any(CLAP.search(r) for r in self.agent.rules)
        elif kind == "requests":
            self._asked_for = value
            if not value[0]:
                self._parts = []
            self._show_pill()
        elif kind == "part":
            self._log("done", str(value))
            self._say(str(value))
            self._aloud(str(value))
            self._parts.append(str(value))
            self._call_over("done", f"{self._asked_for[0]} of {self._asked_for[1]} done", str(value))
        elif kind == "doing":
            self._announced = bool(value)
            self._step(str(value))
        elif kind == "did":  # said already while it was being done; twice would only make the bar fall behind
            self._log("step", str(value))
            if not self._announced:
                self._step(str(value))
            self._announced = False
        elif kind == "saying":  # an answer that is still being written. It is shown once it is whole
            if self._answers_aloud():
                self.talker.by = self.settings.voice_name
                self.talker.going(str(value))
        elif kind == "unsaid":
            self.talker.hush()
        elif kind == "beside":  # about how it answers, so it never takes the place of the answer
            self._log("info", str(value))
            if self.message.isHidden() or self.message.text() == self._arrived:
                self._tell(str(value), log=False)
            else:
                wrong, about = self._wrong, self._about
                self._tell(f"{self.message.text()}\n{value}", log=False, stays=not self.read.isActive())
                self._wrong, self._about = wrong, about
                self._show_pill()
        elif kind == "trace":  # only for the Activity window: why something wasn't carried out
            self._log(kind, str(value))
        elif kind == "step":
            self._log(kind, str(value))
            self._step(str(value))
        elif kind == "review":
            if self.marks.reviewed:
                self.marks.countdown.run(value)
        elif kind == "question":
            self._choices = value["options"]
            self.marks.ask(value["text"], value["options"], value["rect"])
            self._aloud(value["text"])
            self._update_overlays()
            self._needs_them("Flugs has a question", value["text"])
        elif kind == "typed":
            self.marks.close_question()
        elif kind == "tapped":
            self.marks.tap(*value)
        elif kind == "pressed":
            self.marks.flash(value)
        elif kind == "mark":
            self._mark(value)
        else:
            since = next((i for i in range(len(self.lines) - 1, -1, -1) if self.lines[i][0] == "user"), 0)
            again = kind == "done" and any(k in ("note", "done") and telling.same_answer(str(value), t) for k, t in self.lines[since:])
            if not again:  # one answer is enough. A model may write it on a card and then finish with the same words
                self._log(kind, str(value))
            if kind in ("error", "info"):
                self._tell(str(value), log=False, stays=kind == "error")
                here = self.agent._last_window
                self._about = (here, marks.page_name(here)) if kind == "info" and here else None
                if kind == "error":
                    self._wrong, self._news = True, "That didn't work"
                    self._show_pill()
                    self._aloud(str(value))
                    self._call_over("needs", "Flugs has stopped", str(value))
            elif kind != "ask":
                self._finished = kind == "done"
                self._doing = ""
                if not self._finished:
                    self._say(str(value))
                if self._finished:
                    self._aloud(str(value))
                    everything, self._parts = [*self._parts, str(value)], []
                    self._came_of_it(everything, shown=again)
                    self._call_over("done", f"All {self._asked_for[1]} done" if len(everything) > 1 else "Done", "\n".join(x for x in everything if x))

    def _mark(self, value: dict) -> None:
        self._apply_colours()
        name = value.get("name", "")
        if value.get("text") and not value.get("clear"):
            self._log("note", value["text"])  # it can be read again under Activity once its card has gone
        if value.get("clear"):
            self.marks.remove(name) if name else self.marks.clear()
        elif "draw" in value:
            self.marks.draw(value["draw"], value["closed"], value["color"], value.get("fill", ""), name)
        elif "style" in value:
            back, text = value["style"]
            back, text = back or self.settings.card_background, text or self.settings.card_text
            if back != text:
                self.settings.card_background, self.settings.card_text = back, text
                self._store()
                self._apply_colours()
        else:
            self.marks.note(value["text"], value["rect"], value["shape"], value.get("size", ""), value.get("plain", False),
                            name, value.get("moving", False), value.get("anchor"))
        self._update_overlays()

    def _show_state(self, state: str, reason: object = None) -> None:
        self.ask.setVisible(state == CONFIRM)
        self.ask_text.setText(f"{reason}?" if reason and state == CONFIRM else "")
        if state == REVIEW:
            self.marks.review(**reason)
            QTimer.singleShot(0, lambda: self.agent.card_is_up(reason))  # once it has been drawn
        else:
            self.marks.close_review()
        self._update_overlays()
        if state != WORKING:
            cursor.show(False)
        self._doing = ""
        if state == IDLE:
            self._ended = time.monotonic()
            self.settle.stop()
        elif state == WORKING and not self.settle.isActive():
            self.settle.start()
        elif state == CONFIRM:
            if self.isMinimized():  # first of all, or Windows is asked to call them as well
                self.showNormal()
            self._needs_them("Flugs needs your OK", f"{reason}?" if reason else "")
        if state == WORKING and not self.agent.plan.requests.waits:
            self.marks.close_question()  # whichever way the next request came, it has been answered or left
        if state == WORKING:
            self.slow.start()
        else:
            self.slow.stop()
            self.lag.hide()
        self.input.setPlaceholderText("What should I do?" if state == IDLE else "Add or change something…")
        if state == WORKING or not self._finished:
            self._news = ""
        self._finished = False
        self._show_pill()

    def _say(self, text: str) -> None:
        """A few words in the pill. They give way to the plain status after a while."""
        self._news, self._understood = text, ""
        if text:
            self.fade.start(8000)
        self._show_pill()

    def _seen(self) -> None:
        self._understood = ""
        self._show_pill()

    def _came_of_it(self, results: list[str], shown: bool) -> None:
        """The result, in the bar if it fits there, or else in full under it for as long as it takes to read."""
        results = [x for x in results if x.strip()]
        many = f"All {self._asked_for[1]} done" if len(results) > 1 else ""
        whole = results[0] if len(results) == 1 else "\n".join(f"• {x}" for x in results)
        if not many and "\n" not in whole and self.status.fontMetrics().horizontalAdvance(whole) <= PILL:
            self._say(whole)
            return
        self._say(many or "Done")
        if many or not shown:  # what is on a card already isn't said twice
            self._tell(whole, log=False)

    def _show_pill(self) -> None:
        state = self.agent.state
        step = next((s for s, done in self._steps if not done), "") if state == WORKING and self._part[1] > 1 else ""
        title = step or self._title  # in a long job, the part it is on says more than the name of the whole
        voice_text = {"loading": "Starting the mic…", "listening": "Listening", "hearing": "Hearing you…",
                      "thinking": "Got it…", "muted": "Muted", "silenced": "The microphone is muted in Windows", "away": "No microphone"}.get(self._hearing, "")
        if state in (CONFIRM, REVIEW) or state == PAUSED and self._hearing not in ("hearing", "thinking"):
            text = STATUS[state]
        elif self._hearing in ("hearing", "thinking"):
            text = self._words or self._understood or voice_text
        else:
            text = self._understood or self._news or (title or STATUS[state] if state == WORKING else voice_text or STATUS[state])
        # While it works there is only the name of the job. Every click beside it would keep pulling the eyes there, and the pointer shows them anyway
        job = title if state == WORKING and title and text == title and not self._words and self._hearing not in ("hearing", "thinking") else ""
        self.job.setText(fitting(job, self.job.fontMetrics(), NAME))
        self.job.setVisible(bool(job))
        self.status.setText("" if job else self.status.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideLeft if self._words or text == self._spoken else Qt.TextElideMode.ElideRight, PILL))  # the end of what they said, before and after
        self.status.setVisible(not job)
        self._show_tips("" if job else text)
        self._show_todo()
        (self.job if job else self.status).set_busy(state == WORKING and not self._words)
        self.status.set_busy(state == WORKING and not self._words and not job)
        can_stop = state != IDLE or bool(self._hearing)
        self.stop_btn.setVisible(can_stop)
        self.pill.layout().setContentsMargins(13, 0, 5 if can_stop else 13, 0)
        nothing = text == STATUS[IDLE] and not can_stop
        self.pill.setVisible(not nothing or self.box.isHidden() and self.message.isHidden())  # the box, or a message, says enough while nothing is going on
        self.gap.setVisible(not self.box.isHidden())
        self.stop_btn.setToolTip("Stop" if state != IDLE else "Stop listening")
        self.mute.setVisible(bool(self._hearing))
        self.mute.setText("Unmute" if self._hearing == "muted" else "Mute")
        for part, live in ((self.mic, bool(self._hearing) and self._hearing != "muted"), (self.mute, self._hearing == "muted")):
            if part.property("live") != live:
                part.setProperty("live", live)
                part.style().unpolish(part)
                part.style().polish(part)
        mood = {WORKING: "working", PAUSED: "paused", CONFIRM: "confirm", REVIEW: "confirm"}.get(
            state, "error" if self._wrong and not self.message.isHidden() else "done" if self._finished and text == self._news else
            "listening" if self._hearing not in ("", "muted", "away") else "idle")
        if self._hearing == "hearing" and state in (IDLE, WORKING, PAUSED):
            mood = "hearing"
        for ball in (self.orb, self.dot):
            ball.set_mood("working" if ball is self.dot and mood == "idle" and self.input.hasFocus() else mood, state == WORKING or mood == "hearing")
        self._refit()  # at once, or it would be drawn once with the new words in the old size

    def _show_todo(self) -> None:
        """The steps under the bar. Only to look at: the model makes and changes them, and clicks go through to what is below."""
        shown = (len(self._steps) > 1 and self.agent.state != IDLE and self.message.isHidden() and self.ask.isHidden()
                 and (self.glance.isActive() or not self.box.isHidden()))
        if shown:
            at = next((i for i, (_, done) in enumerate(self._steps) if not done), len(self._steps))
            first = max(0, min(at - 2, len(self._steps) - PLAN_LINES))  # of a very long plan, the part it is on
            some = list(enumerate(self._steps))[first:first + PLAN_LINES]
            grey = theme.fill('<span style="color:%text2%">')
            row = lambda i, s, done: f"{grey}✓&nbsp; {s}</span>" if done else f"<b>→&nbsp; {s}</b>" if i == at else f"•&nbsp;&nbsp; {s}"  # noqa: E731
            rows = [row(i, html.escape(textwrap.shorten(s, 90, placeholder="…")), done) for i, (s, done) in some]
            more = [f"{grey}{n} {word}</span>" for n, word in
                    ((first, "finished before"), (len(self._steps) - first - len(some), "more after that"))]
            text = "<br>".join(([more[0]] if first else []) + rows + ([more[1]] if first + len(some) < len(self._steps) else []))
            if text != self.todo.text() or self.todo.isHidden():
                self.todo.setText(text)
                self.todo.ensurePolished()
                wide = min(self.width() - 8, max(self.todo.fontMetrics().horizontalAdvance("→   " + textwrap.shorten(s, 90, placeholder="…"))
                                                 for _, (s, _) in some) * 11 // 10 + 34)
                self.todo.setFixedSize(wide, self.todo.heightForWidth(wide))
        if shown == self.todo.isHidden():
            self.todo.setVisible(shown)
            QTimer.singleShot(0, self._refit)

    def _tell(self, text: str, log: bool = True, stays: bool = False) -> None:
        """Something the person needs to know about the app itself."""
        if log:
            self._log("info", text)
        self._wrong, self._about, self._shown_at = False, None, time.monotonic()
        self.message.setText(text)
        self.message.ensurePolished()
        wide = min(self.width() - 8, self.message.fontMetrics().horizontalAdvance(text) + 34)
        self.message.setFixedSize(wide, self.message.heightForWidth(wide))
        self.message.show()
        self.lag.hide()
        self._show_pill()
        self.read.stop() if stays else self.read.start(8000 + 400 * len(text.split()))
        self._refit()

    def _log(self, kind: str, text: str) -> None:
        self.lines = [*self.lines[-299:], (kind, text)]

    def _screen(self):
        return next((s for s in QGuiApplication.screens() if s.name() == self._on), QGuiApplication.primaryScreen())

    def _screens_changed(self) -> None:
        """A screen was plugged in or out: don't leave anything where it can't be seen."""
        self._refit()
        self.marks.refit()

    def _refit(self) -> None:
        for part in (self.pill, self):
            part.layout().invalidate()
            part.layout().activate()
        self.adjustSize()
        if self._drag is None:
            area = self._screen().availableGeometry()
            x = {"left": area.left() + 12, "right": area.right() - self.width() - 12}.get(
                self._side, area.center().x() - self.width() // 2)
            self.move(x, area.top() + 8)

    def mousePressEvent(self, e) -> None:
        self._drag = e.globalPosition().toPoint() - self.pos()
        self._pressed = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e) -> None:
        """A click on the orb or pill opens the box. A drag snaps to the nearest top position."""
        if self._drag is None:
            return
        moved = (e.globalPosition().toPoint() - self._pressed).manhattanLength() > 8
        self._drag = None
        if e.button() != Qt.MouseButton.LeftButton:
            return  # that is for the menu
        if moved:
            screen = QGuiApplication.screenAt(self.geometry().center()) or self._screen()
            self._on, area = screen.name(), screen.availableGeometry()
            share = (self.geometry().center().x() - area.left()) / max(1, area.width())
            self._side = "left" if share < 1 / 3 else "right" if share > 2 / 3 else "centre"
            self._refit()
            return
        at = lambda part: not part.isHidden() and part.rect().contains(part.mapFrom(self, e.position().toPoint()))  # noqa: E731
        if at(self.message):
            self._put_message_away()
        elif at(self.orb) or at(self.pill) or not self.box.isHidden() and at(self.dot):
            self._toggle_box()

    def contextMenuEvent(self, e) -> None:
        self._menu().exec(e.globalPos())

    def closeEvent(self, e) -> None:
        self.voice.stop()
        self.marks.clear()
        cursor.show(False)
        if self.tray:
            self.tray.hide()
        self.talker.hush()
        self.agent.closing = True
        self.agent.stop()
        QGuiApplication.quit()
