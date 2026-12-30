"""Settings, kept in settings.json beside the app. The server key goes in Windows Credential Manager."""
from __future__ import annotations

import ipaddress
import json
import socket
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from urllib.parse import urlparse

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "settings.json"
KEYRING_SERVICE = "Flugs"
KEYRING_USER = "model-server"
OLD_SERVICE = KEYRING_SERVICE
PER_SERVER = ("server_url", "model", "send_images", "extra_body", "click_shift", "aims", "pixel_points", "short_actions", "window_only", "think_when_stuck", "strict_form", "show_miss")


@dataclass
class Settings:
    server_url: str = ""  # e.g. http://10.0.0.5:8000/v1
    model: str = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
    send_images: bool = True
    # Sent as-is in each request. Turning thinking off keeps reactions quick.
    extra_body: dict = field(default_factory=lambda: {"chat_template_kwargs": {"thinking": False}})
    temperature: float = 0.3
    max_tokens: int = 4096
    max_steps: int = 400  # going round in circles is noticed long before; this only ends a task that never does
    frame_width: int = 1680  # at most; the picture is cut to a size the models read without resizing it
    click_shift: list = field(default_factory=lambda: [0.0, 0.0])  # aim correction, measured by check.py
    aims: dict = field(default_factory=dict)  # for each screen size, how to put its places right; measured by the app itself, see aim.py
    pixel_points: bool = False  # it aims better in pixels of the picture than in thousandths; measured by check.py
    listen: bool = False  # opening it with the shortcut also switches the microphone on
    shortcut: str = ""  # empty means the first free one
    pointer_speed: str = "fast"  # the others are for following it more easily: a quarter of a second more for each action, or most of a second
    made_for: int = 4  # goes up when saved choices have to be made afresh
    strict_form: str = ""  # how the server is told to keep to the form of actions: vllm, sglang or no. Empty until check.py has tried
    short_actions: bool = False  # "click 12" instead of JSON; check.py turns it on if the model gets it right
    read_ahead: bool = True  # let the server see the screen while the person is still talking
    review_seconds: float = 3.0  # time to cancel before something is sent, deleted for good or paid; 0 goes straight ahead
    speak: str = "voice"  # say short answers aloud: voice (when the request was spoken), always or never
    voice_name: str = "hadley"  # who says them: hadley, or windows for the voice that comes with it
    second_look: bool = True  # meanwhile, ask the model separately whether it is what the user wants
    nearest: bool = True  # hear only the voice closest to the microphone
    only_me: bool = False  # hear only the voice it has learnt, which is then kept in my-voice.json
    pause_more: bool = True  # the same pause before terminal commands that do more than look, the Recycle Bin and other steps that are risky but not final
    ask_first: bool = False  # wait for “Allow once” before sending, deleting, paying or running something
    instant: bool = True  # everyday commands such as “scroll down” skip the model
    direct_press: bool = False  # press buttons without the mouse; measured no faster, but the pointer stays put
    window_only: bool = False  # send a picture of the front window instead of the whole screen; check.py measures which is aimed at better
    look_again: bool = True  # drop a click by picture when its place has changed since the model looked, and say so when several steps in a row changed nothing
    show_miss: bool = False  # after a click by eye that did nothing, mark on the picture where it landed; check.py measures whether that helps
    learn: bool = True  # remember what each button opens
    think_when_stuck: bool = True  # a moment of thought when the quick way fails; about a second or two
    check_work: bool = True  # look once more before believing “done”, unless the result has been seen
    in_recordings: bool = False  # for demos: screen recorders see Flugs, and the model still does not
    notify: bool = True  # a quiet Windows notification when it is done or needs an answer and nobody is looking
    model_speed: str = "default"  # "fastest" sends a smaller picture
    instructions: str = ""  # the person's standing rules, sent with every request
    servers: list = field(default_factory=list)  # every server used so far, with what suits it
    memory: list = field(default_factory=list)  # only things the person asked it to remember
    card_background: str = "#ffffff"
    card_text: str = "#16191d"

    @classmethod
    def load(cls, path: Path = SETTINGS_PATH) -> "Settings":
        raw = _read(path)
        if raw is None:  # it is there, but can't be read
            UNREAD.add(path)
            return cls()
        usual, good = cls(), {}
        for f in fields(cls):  # a value of the wrong kind falls back to the usual one
            value, own = raw.get(f.name), getattr(usual, f.name)
            if type(value) is type(own) or type(own) is float and type(value) is int:
                good[f.name] = value
        if good.get("card_background") == "#fbfbfc":
            del good["card_background"]  # the usual white of earlier versions
        if good.get("max_steps") == 60:
            del good["max_steps"]  # the limit in early versions, which stopped long tasks half way
        if good.get("pointer_speed") == "medium" and raw.get("made_for") != usual.made_for:
            del good["pointer_speed"]  # an update had set it, and made every action slower without asking
        if raw.get("made_for") == 3:
            good["made_for"] = usual.made_for
        elif raw.get("made_for") != usual.made_for:  # earlier versions chose these for speed alone
            good["short_actions"], good["made_for"] = False, usual.made_for
            good["click_shift"], good["window_only"] = [0.0, 0.0], False  # measured on a screen of another size, which did harm
            for p in good.get("servers", []):
                if isinstance(p, dict):
                    p.update(short_actions=False, click_shift=[0.0, 0.0], window_only=False)
        # and what is inside a list may have been damaged too
        good["servers"] = [p for p in good.get("servers", []) if isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("server_url", "model"))]
        good["memory"] = [m for m in good.get("memory", []) if isinstance(m, str)]
        shift = good.get("click_shift", [])
        if len(shift) != 2 or not all(type(v) in (int, float) for v in shift):
            good.pop("click_shift", None)
        for name in ("max_steps", "max_tokens", "frame_width"):
            if good.get(name, 1) < 1:
                del good[name]
        return cls(**good)

    def profile(self) -> dict | None:
        return next((p for p in self.servers if isinstance(p, dict)
                     and (p.get("server_url"), p.get("model")) == (self.server_url, self.model)), None)

    def note_server(self, tuned: bool | None = None) -> None:
        """Keep what suits the current server, so that going back to it takes only its name."""
        old = self.profile()
        new = {k: getattr(self, k) for k in PER_SERVER}
        new["tuned"] = bool(old and old.get("tuned")) if tuned is None else tuned
        self.servers = [p for p in self.servers if p is not old][-7:] + [new]

    def use(self, profile: dict) -> None:
        usual = Settings()
        for k in PER_SERVER:
            value = profile.get(k, getattr(usual, k))
            if type(value) is type(getattr(usual, k)):
                setattr(self, k, value)

    def save(self, path: Path = SETTINGS_PATH) -> None:
        if path in UNREAD and path.exists():  # what couldn't be read at the start mustn't be lost now
            if _read(path) is not None:
                UNREAD.discard(path)
                usual, old = Settings(), Settings.load(path)
                for f in fields(self):  # what was changed since then counts, and everything else is as it was
                    if getattr(self, f.name) == getattr(usual, f.name):
                        setattr(self, f.name, getattr(old, f.name))
            else:
                path.replace(path.with_name(f"{path.stem}-unreadable-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"))
            UNREAD.discard(path)
        new = path.with_suffix(".new")  # so a crash or full disk half way can't damage the old file
        new.write_text(json.dumps(asdict(self), indent=2), "utf-8")
        new.replace(path)


UNREAD: set[Path] = set()  # files that were there at the start but couldn't be read


def _read(path: Path) -> dict | None:
    """What the file says, {} if there is none, or None if it can't be read. A virus scanner or a backup may hold it for a moment."""
    for pause in (0.1, 0.3, 0.6, 0):
        try:
            raw = json.loads(path.read_text("utf-8"))
            return raw if isinstance(raw, dict) else None
        except FileNotFoundError:
            return {}
        except ValueError:
            return None
        except OSError:
            time.sleep(pause)
    return None


def _user(url: str) -> str:
    return f"{KEYRING_USER} {url}" if url else KEYRING_USER


def get_key(url: str = "") -> str:
    """The access key for one server. Each has its own, so that none is sent to another."""
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, _user(url)) or ""
    except Exception:
        return ""


def set_key(value: str, url: str = "") -> None:
    import keyring

    if value:
        keyring.set_password(KEYRING_SERVICE, _user(url), value)
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, _user(url))
    except keyring.errors.PasswordDeleteError:
        pass  # there was none


def adopt_key(url: str) -> None:
    """Early versions kept one key for everything. It belongs to the server that was in use then."""
    try:
        import keyring

        for service in (KEYRING_SERVICE, OLD_SERVICE):
            if url and (old := keyring.get_password(service, KEYRING_USER)):
                if not get_key(url):
                    set_key(old, url)
                keyring.delete_password(service, KEYRING_USER)
    except Exception:
        pass  # it will be asked for again


def is_private_host(url: str) -> bool:
    """True when the server is on this PC or a private network address."""
    host = urlparse(url).hostname
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return all(ipaddress.ip_address(i[4][0].split("%")[0]).is_private for i in infos)
