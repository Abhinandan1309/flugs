"""The whole app, from its text box to the last click, on a made-up PC with a made-up model server.

Real: the window, the agent and its threads, the executor, the inspector, the screen watcher, the settings, the network and
the reading of replies. Made up: only the edges. `Pc` stands for Windows with its programs, mouse, keyboard and screen,
`Server` for the model server (127.0.0.1), and the microphone for whatever a test says.
Nothing here can reach the real mouse, keyboard or windows: what isn't made up on purpose fails.
"""
import contextlib
import functools
import json
import os
import threading
import time
import zlib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import httpx
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from flugs import agent as agent_module
from flugs import apps, brain, eye, icons, second, uia, voice, win32
from flugs import screen as screen_module
from flugs import ui as ui_module
from flugs.agent import IDLE, REVIEW, Agent
from flugs.config import Settings
from flugs.takeover import Takeover
from flugs.uia import Element

QT = QApplication.instance() or QApplication([])  # kept here, because Qt ends with the last reference to it
DRAWN = icons.templates()  # drawing them takes a second, and once is enough
QUICK = {"nearest": False, "send_images": False, "review_seconds": 0.3}


# ------------------------------------------------------------ the PC

@dataclass(eq=False)
class Thing:
    kind: str
    name: str
    rect: tuple
    value: str = ""
    password: bool = False
    enabled: bool = True
    does: object = None  # called when it is clicked

    def element(self, focused: bool) -> Element:
        return Element(0, self.kind, self.name, self.rect, self.enabled, focused, self.password, "" if self.password else self.value)


@dataclass(eq=False)
class App:
    hwnd: int
    title: str
    process: str
    things: list = field(default_factory=list)
    rect: tuple = (0, 0, 1000, 760)
    cls: str = "Plain"

    def __getitem__(self, name: str) -> Thing:
        return next(t for t in self.things if t.name == name)


class Pc:
    """Windows, as far as the app looks at it. `log` has everything the app did to it: (kind, what, when)."""

    def __init__(self, *programs: App, screens=((0, 0, 1000, 800),)) -> None:
        self.windows = list(programs)  # the front one first
        self.installed: dict[str, App] = {}
        self.monitors = [win32.Monitor(tuple(b), (b[0], b[1], b[2], b[3] - 40), i == 0) for i, b in enumerate(screens)]
        self.focus: Thing | None = None
        self.at, self.touched = (500, 780), time.monotonic() - 60
        self.chosen = False  # all of the text in the box is selected, so what is typed next replaces it
        self.lock = False
        self.over = False  # the test has ended, so whatever still runs has to stop
        self.log: list[tuple[str, str, float]] = []
        self.reads = 0  # how often a window's controls were read
        self.guard = threading.RLock()
        self._drawn = None, None

    # what the tests do and look at

    def app(self, title: str) -> App:
        return next(w for w in self.windows if title in w.title)

    def did(self, *kinds: str) -> list[str]:
        return [what for kind, what, _ in self.log if not kinds or kind in kinds]

    def person_moves(self, by: int = 60) -> None:
        self.at, self.touched = ((self.at[0] + by) % 900, self.at[1]), time.monotonic()

    # what the app does

    def _note(self, kind: str, what: str) -> None:
        assert not self.over, "something was done after the test"
        if self.lock:
            raise win32.InputBlocked("Windows blocked the input")
        self.touched = time.monotonic()
        self.log.append((kind, what, time.monotonic()))

    def _alive(self) -> None:
        if self.over and threading.current_thread() is not threading.main_thread():
            raise SystemExit  # ends the thread that asked. In a Qt callback it would end the tests

    def front(self) -> App | None:
        self._alive()
        return self.windows[0] if self.windows else None

    def find(self, hwnd: int) -> App | None:
        return next((w for w in self.windows if w.hwnd == hwnd), None)

    def under(self, x: int, y: int) -> App | None:
        return next((w for w in self.windows if w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]), None)

    def things_at(self, x: int, y: int) -> list[Thing]:
        app = self.under(x, y)
        hit = [t for t in app.things if t.rect[0] <= x < t.rect[2] and t.rect[1] <= y < t.rect[3]] if app else []
        return sorted(hit, key=lambda t: (t.rect[2] - t.rect[0]) * (t.rect[3] - t.rect[1]))

    def activate(self, hwnd: int, *_) -> bool:
        with self.guard:
            if app := self.find(hwnd):
                if app is not self.windows[0]:
                    self.windows.remove(app)
                    self.windows.insert(0, app)
                    self.focus = None
            return bool(app)

    def click(self, name: str, up: bool = False, at=None) -> None:
        if up:
            return
        with self.guard:
            app, hit = self.under(*self.at), next(iter(self.things_at(*self.at)), None)
            self._note("click" if name == "left" else f"{name} click", hit.name if hit else "")
            if app:
                self.activate(app.hwnd)
            self.chosen = False
            if hit and hit.enabled:
                self.focus = hit if hit.kind in ("edit", "document", "combobox") else self.focus
                if hit.does:
                    hit.does()

    def type(self, text: str) -> None:
        with self.guard:
            self._note("type", text)
            if self.focus:
                self.focus.value = text if self.chosen else self.focus.value + text
            self.chosen = False

    def press(self, combo: str) -> None:
        with self.guard:
            self._note("key", combo)
            if self.focus and self.chosen and combo in ("delete", "backspace"):
                self.focus.value = ""
            self.chosen = combo == "ctrl+a"

    def open(self, name: str) -> None:
        self._note("open", name)
        if app := self.installed.get(name):
            self.windows = [app, *(w for w in self.windows if w is not app)]
            self.focus = None

    def close(self, hwnd: int, seconds: float = 3.0, check=lambda: None) -> str:
        app = self.find(hwnd)
        self._note("close", app.title if app else "")
        self.windows = [w for w in self.windows if w is not app]
        return "closed"

    def place(self, hwnd: int, where: str, screen=None) -> bool:
        self._note("place", where)
        return True

    # the picture of it

    def grab(self, box: dict):
        with self.guard:
            state = repr((box, [(w.hwnd, w.title, w.rect, [(t.name, t.value, t.rect, t.enabled) for t in w.things]) for w in self.windows], id(self.focus)))
            if self._drawn[0] != state:
                picture = np.full((box["height"], box["width"], 4), 200, np.uint8)
                for w in reversed(self.windows):
                    for rect, look in [(w.rect, (w.hwnd, w.title)), *((t.rect, (t.name, t.value, t.enabled, t is self.focus)) for t in w.things)]:
                        l, t, r, b = (v - box["left" if i % 2 == 0 else "top"] for i, v in enumerate(rect))
                        colour = zlib.crc32(repr(look).encode())
                        picture[max(0, t):max(0, b), max(0, l):max(0, r)] = [colour & 255, colour >> 8 & 255, colour >> 16 & 255, 255]
                raw = picture.tobytes()
                self._drawn = state, SimpleNamespace(raw=raw, bgra=raw, size=(box["width"], box["height"]))
            return self._drawn[1]

    def __enter__(self):
        return self

    def __exit__(self, *_) -> None: ...


class Session:
    """What Windows tells about the controls, in the form that the inspector's worker gets it."""

    def __init__(self, pc: Pc) -> None:
        self.pc = pc

    def elements(self, hwnd, tries=1, sheet=False):
        self.pc.reads += 1
        app = self.pc.find(hwnd)
        return [t.element(t is self.pc.focus) for t in app.things] if app else []

    def at(self, x, y):
        app = self.pc.under(x, y)
        return [t.element(t is self.pc.focus) for t in self.pc.things_at(x, y)] + ([Element(0, "other", app.title, app.rect)] if app else [])

    def focused(self):
        return [self.pc.focus.element(True)] if self.pc.focus else []

    def focus(self, hwnd, want):
        self.pc.focus = next((t for t in self.pc.find(hwnd).things if (t.kind, t.name) == (want.kind, want.name)), self.pc.focus)
        return True

    def presser(self, x, y, want): return None

    def scrolling(self, hwnd, percent=None): return percent

    def reveal(self, hwnd, text): return None

    def furthest(self, hwnd): return None


def until_over(work):
    """These threads never end by themselves, so the made-up PC ends them after the test."""
    def run(self):
        with contextlib.suppress(SystemExit):
            work(self)
    return run


def plug_in(monkeypatch, pc: Pc) -> None:
    """Put the made-up PC in the place of Windows."""
    def forbidden(*a, **k):
        raise AssertionError("a test tried to use the real mouse, keyboard or programs")
    window = lambda app: win32.Window(app.hwnd, app.title, app.cls, app.hwnd, app.process) if app else win32.Window(0, "", "", 0, "")
    box = lambda hwnd: app.rect if (app := pc.find(hwnd)) else (0, 0, 0, 0)

    def screen_of(hwnd):
        l, t, r, b = box(hwnd)
        return next((m for m in pc.monitors if m.box[0] <= (l + r) // 2 < m.box[2] and m.box[1] <= (t + b) // 2 < m.box[3]), pc.monitors[0])

    def move(x, y):
        pc._note("move", f"{x},{y}")
        win32.trail.append((time.monotonic(), x, y))
        pc.at = x, y

    def cursor():
        pc._alive()
        return pc.at
    stand_ins = {
        "_send": forbidden, "foreground": lambda: app.hwnd if (app := pc.front()) else 0, "describe": lambda hwnd: window(pc.find(hwnd)),
        "is_own": lambda hwnd: False, "pid_of": lambda hwnd: hwnd or 0, "process_name": lambda pid: getattr(pc.find(pid), "process", ""),
        "class_name": lambda hwnd: window(pc.find(hwnd)).cls, "list_windows": lambda titled_only=True: [window(w) for w in pc.windows],
        "every_window": lambda: {w.hwnd for w in pc.windows}, "own_windows": set, "window_rect": box, "notifications": list, "parts": lambda hwnd: [hwnd],
        "window_at": lambda x, y: app.hwnd if (app := pc.under(x, y)) else 0, "covers": lambda hwnd, x, y: False, "main_window": lambda hwnd: hwnd,
        "is_browser": lambda hwnd: window(pc.find(hwnd)).cls.startswith("Chrome_"), "is_browser_at": lambda x, y: (app := pc.under(x, y)) is not None and app.cls.startswith("Chrome_"),
        "activate": pc.activate, "place": pc.place, "close": pc.close, "responds": lambda hwnd, within=0.4: True, "repaint": lambda hwnd: None,
        "monitors": lambda: list(pc.monitors), "monitor_of": screen_of, "screen_size": lambda: pc.monitors[0].size,
        "cursor": cursor, "move": move, "button": pc.click, "wheel": lambda amount, horizontal=False: pc._note("scroll", str(-amount)),
        "press": lambda combo: (win32.parse_combo(combo), pc.press(combo)), "type_chunk": pc.type, "text_box": lambda: 0, "insert": forbidden,
        "held_keys": list, "let_go": lambda: None, "mouse_pressed": lambda: False, "idle_seconds": lambda: time.monotonic() - pc.touched,
        "locked": lambda: pc.lock, "stay_awake": lambda on: pc._alive(), "is_admin": lambda: False, "out_of_reach": lambda hwnd: False, "run_as_admin": forbidden,
        "hide_from_capture": lambda hwnd: True, "to_clipboard": lambda path, image=None: True, "to_front": None,
        "click_through": lambda hwnds: contextlib.nullcontext(), "out_of_the_way": lambda hwnds: contextlib.nullcontext()}
    for name, does in stand_ins.items():
        if hasattr(win32, name):
            monkeypatch.setattr(win32, name, does)
    monkeypatch.setattr(win32.user32, "GetAsyncKeyState", lambda key: 0)
    monkeypatch.setattr(uia, "_Session", lambda: Session(pc))
    monkeypatch.setattr(uia, "keep_windows_objects_valid", lambda: None)
    monkeypatch.setattr(eye, "camera", lambda: pc)
    monkeypatch.setattr(icons, "templates", lambda sets=(): DRAWN)
    monkeypatch.setattr(apps, "launch_app", pc.open)
    monkeypatch.setattr(apps, "open_url", pc.open)
    monkeypatch.setattr(apps, "launch_admin", forbidden)

    def load(index):
        index._apps = {name: name for name in pc.installed}
        index._ready.set()
    monkeypatch.setattr(apps.AppIndex, "load", load)

    def listen_to_keys(self):  # the real one would hear the keys of whoever is using this PC
        self.hook_ok = True
        self.ready.set()
    monkeypatch.setattr(Takeover, "_messages", listen_to_keys)
    for owner, name in ((Agent, "_worker"), (Agent, "_track_window"), (Takeover, "_poll")):
        monkeypatch.setattr(owner, name, until_over(getattr(owner, name)))
    monkeypatch.setattr(ui_module.QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))


# ------------------------------------------------------------ the model

class Server:
    """Answers like the model server. `model(messages)` gives a reply, a list of replies to give one by one, or a number for an error.
    `asked` has every real request; what is only read ahead, and second looks, are counted apart."""

    def __init__(self, model) -> None:
        self.model, self.judge = model, lambda messages: "OK"
        self.down = False
        self.size, self.pause = 40, 0.0  # letters that come at once, and seconds between them
        self.asked: list[dict] = []
        self.ahead = self.looks = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): ...

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if outer.down:
                    self.close_connection = True
                    return
                reply = outer.answer(body)
                if isinstance(reply, int):
                    self.send_error(reply)
                    return
                self.send_response(200)
                self.end_headers()
                if not body.get("stream"):
                    self.wfile.write(b'{"choices":[]}')
                    return
                with contextlib.suppress(OSError):  # stopped listening half way
                    for i in range(0, len(reply), outer.size):
                        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": reply[i:i + outer.size]}}]}).encode() + b"\n\n")
                        self.wfile.flush()
                        time.sleep(outer.pause)
                    self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.http.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def answer(self, body: dict):
        if not body.get("stream"):
            self.ahead += 1
            return ""
        if body["messages"][0]["content"] == second.SYSTEM:
            self.looks += 1
            return self.judge(body["messages"])
        self.asked.append(body)
        if callable(self.model):
            return self.model(body["messages"])
        return self.model.pop(0) if self.model else act({"do": "done", "text": "Done."})

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


def act(*actions: dict) -> str:
    return "\n".join(json.dumps(a) for a in actions) + "\n"


def words_of(messages: list[dict]) -> str:
    """All that the model gets to read, besides the rules at the start."""
    texts = [m["content"] for m in messages[1:]]
    return "\n".join(t if isinstance(t, str) else "\n".join(p.get("text", "") for p in t) for t in texts)


# ------------------------------------------------------------ the app

class Desk:
    """The running app, with a person in front of it. Use it through the fixture that a test file makes from `running`."""

    def __init__(self, monkeypatch, tmp_path, pc: Pc, model, loaded: Settings | None = None, **settings) -> None:
        self.qt = QT
        self.pc, self.server = pc, Server(model)
        plug_in(monkeypatch, pc)
        monkeypatch.setattr(Settings.save, "__defaults__", (tmp_path / "settings.json",))
        monkeypatch.setattr(voice, "model_ready", lambda: False)
        monkeypatch.setattr(agent_module, "get_key", lambda url="": "")
        monkeypatch.setattr(agent_module, "RESUME_AFTER", 0.2)
        monkeypatch.setattr(brain.httpx, "Client", functools.partial(httpx.Client, verify=False))  # reading the certificates takes half a second
        monkeypatch.setattr(brain, "PAUSES", (0.02, 0.02, 0.02))
        monkeypatch.setattr(screen_module, "REACT", 0.06)  # the made-up screen changes at once
        monkeypatch.setattr(screen_module, "QUIET", 0.04)
        chosen = loaded or Settings(**{**QUICK, **settings})
        chosen.server_url = self.server.url
        self.ui = ui_module.Overlay(chosen)
        self.agent = self.ui.agent
        self.events: list[tuple[str, object, float]] = []
        self.ui.event_in.connect(lambda kind, value: self.events.append((kind, value, time.monotonic())), Qt.ConnectionType.DirectConnection)
        self.ui.launch()
        self.until(lambda: any(t.name == "front" for t in threading.enumerate()))

    def until(self, there, seconds: float = 20) -> None:
        """Let the app run until something is so."""
        end = time.monotonic() + seconds
        while not there():
            self.qt.processEvents()
            assert time.monotonic() < end, f"still waiting after {seconds} s. State: {self.agent.state}, history:\n" + "\n".join(self.agent.history[-12:])
            time.sleep(0.005)
        self.qt.processEvents()

    def rest(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.qt.processEvents()
            time.sleep(0.005)

    def ready(self) -> bool:
        return self.agent.state == IDLE and not self.agent._inbox

    def finish(self, seconds: float = 25) -> None:
        self.until(self.ready, seconds)

    def type(self, text: str) -> None:
        """Write it in the text box and press Enter."""
        self.ui.input.setText(text)
        self.ui.input.returnPressed.emit()

    def say(self, text: str) -> None:
        """What comes out of the speech model once they have spoken."""
        for kind, words in (("words", text), ("thinking", ""), ("heard", text)):
            self.ui._on_voice(kind, words)

    def ask(self, text: str, aloud: bool = False) -> None:
        (self.say if aloud else self.type)(text)
        self.finish()

    def told(self, *kinds: str) -> list:
        return [value for kind, value, _ in self.events if kind in kinds]

    def reviews(self) -> list[dict]:
        return [value[1] for value in self.told("state") if value[0] == REVIEW]

    def quiet(self) -> None:
        """Every test opens a whole Flugs of its own. Its windows must not go on moving afterwards: with twenty of them
        there is always one more to draw, and the next test never gets its turn."""
        for window in self.qt.topLevelWidgets():
            for timer in window.findChildren(QTimer):
                timer.stop()
            window.hide()

    def close(self) -> None:
        if self.pc.over:
            return
        self.server.down = False
        self.pc.lock = False
        self.ui.voice.stop()  # closing the window would end Qt too, for the tests that follow
        self.agent.stop()
        self.ui.hide()
        with contextlib.suppress(AssertionError):
            self.until(self.ready, 5)
        self.agent._warm_until = -1e9
        self.agent.watcher.stop()
        self.pc.over = True
        self.agent.submit("(over)")  # wakes its thread, which then ends
        left = lambda: [t.name for t in threading.enumerate() if t.name in ("agent", "front", "mouse", "ahead", "read")]
        end = time.monotonic() + 5
        while left():
            self.qt.processEvents()
            assert time.monotonic() < end, f"still running after the app was closed: {left()}"
            time.sleep(0.01)
        self.agent.state = IDLE  # lets the thread that keeps things warm end too, within a second
        for timer in (self.ui.clear_way, self.ui.tuner, self.ui.cleaner, self.ui.slow, self.ui.call, self.ui.nudge):
            timer.stop()
        self.ui.marks.clear()
        self.qt.processEvents()
        self.server.close()
        self.quiet()


@contextlib.contextmanager
def running(monkeypatch, tmp_path):
    """Gives a function that starts the app: start(pc, model, setting=value). Everything ends with the test."""
    desks = []

    def start(pc: Pc, model=(), **settings) -> Desk:
        desks.append(Desk(monkeypatch, tmp_path, pc, model if callable(model) else list(model), **settings))
        return desks[-1]
    try:
        yield start
    finally:
        for desk in desks:
            desk.close()
