"""Tests never write to what the app itself has learnt."""
import pytest

from flugs import icons, learned, unfinished


@pytest.fixture(autouse=True)
def own_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(learned, "FILE", tmp_path / "learned.json")
    monkeypatch.setattr(icons, "FILE", tmp_path / "icons.json")
    monkeypatch.setattr(unfinished, "FILE", tmp_path / "unfinished.json")


@pytest.fixture(autouse=True)
def said_aloud(monkeypatch):
    """Tests never make a sound."""
    from flugs import speak
    said = []
    monkeypatch.setattr(speak.Talker, "say", lambda self, text, voice="": said.append(speak.aloud(text)))
    monkeypatch.setattr(speak.Talker, "warm", lambda self: None)  # nor load a voice
    return said


@pytest.fixture(autouse=True)
def pointer(monkeypatch):
    """Nor do they change how the mouse pointer looks."""
    from flugs import cursor
    shown = []
    monkeypatch.setattr(cursor, "show", shown.append)
    return shown


@pytest.fixture(autouse=True)
def own_clipboard(monkeypatch):
    """Nor do they read what somebody has copied."""
    from flugs import win32
    monkeypatch.setattr(win32, "clipboard_text", lambda: "")


@pytest.fixture(autouse=True)
def stays_on(monkeypatch):
    """Nor do they ever shut down, restart or lock this PC."""
    from flugs import win32
    asked = []
    monkeypatch.setattr(win32, "power", asked.append)
    return asked


@pytest.fixture(autouse=True)
def downloads_nothing(monkeypatch):
    """Nor do they get anything from the internet, only from a server of their own."""
    from flugs import fetch
    get = fetch.get

    def only_here(parts, *a, **k):
        if any(not p.url.startswith("http://127.0.0.1") for p in parts):
            raise fetch.Trouble("Tests download nothing.")
        return get(parts, *a, **k)
    monkeypatch.setattr(fetch, "get", only_here)


@pytest.fixture(autouse=True)
def own_setup(tmp_path, monkeypatch):
    """Nor to the saved access keys, the Start menu or the request kept for a restart."""
    import gc

    from flugs import config, shortcuts, ui
    keys = {}
    monkeypatch.setattr(config, "get_key", lambda url="": keys.get(url, ""))
    monkeypatch.setattr(ui, "get_key", lambda url="": keys.get(url, ""))
    monkeypatch.setattr(ui, "set_key", lambda value, url="": keys.__setitem__(url, value))
    monkeypatch.setattr(ui, "RESUME", tmp_path / "resume.json")
    monkeypatch.setattr(shortcuts.set_up, "__defaults__", (tmp_path / "Programs",))
    monkeypatch.setattr(shortcuts.starts_with_windows, "__defaults__", (tmp_path / "Programs",))
    yield keys
    if gc.get_count()[0] > 5000:  # the app does this on a timer, which tests don't run
        gc.collect()


# ------------------------------------------------------------ what goes wrong out of sight

import platform  # noqa: E402

ON_PURPOSE = {"test_the_names_reach_the_speech_model_in_the_running_app",  # these make something fail on the side, to see that it is dealt with
              "test_failed_reads_and_a_closed_reader_leave_windows_objects_usable"}


class Unseen:
    """Failures that no test would notice, because they happen on another thread or in a Qt callback, or are swallowed.

    A misspelt name inside “try … except” is among them: the app then goes on without a feature, and all its parts pass
    their own tests. So a name that the app's own code doesn't have counts wherever it is asked for."""

    def __init__(self) -> None:
        self.found: list[tuple[str, BaseException]] = []

    def add(self, where: str, wrong: BaseException | None) -> None:
        if wrong is not None and not isinstance(wrong, SystemExit) and not any(e is wrong for _, e in self.found):
            self.found.append((where, wrong))

    def tell(self) -> str:
        import traceback
        return "\n".join(f"{where}:\n{''.join(traceback.format_exception(e)[-6:])}" for where, e in self.found)


unseen = Unseen()


def _no_wmi(*_):
    raise OSError("not asked")


platform._wmi_query = _no_wmi  # Python 3.12 can crash when Windows is slow to answer it, and a busy PC running tests is slow


def _watch_futures() -> None:
    """Whatever fails on a pool is kept until somebody asks for the result. Printing it is not asking."""
    from concurrent.futures import Future
    set_exception, result = Future.set_exception, Future.result

    def failed(self, wrong):
        if not getattr(self, "asked", False):
            unseen.add("a task on the side failed and nobody asked for its result", wrong)
        set_exception(self, wrong)

    def asked(self, timeout=None):
        self.asked = True
        unseen.found[:] = [x for x in unseen.found if x[1] is not self._exception]
        return result(self, timeout)
    Future.set_exception, Future.result = failed, asked


def _watch_names() -> None:
    """A name that isn't there, in our own code. What only asks whether something is there, such as hasattr, doesn't count."""
    import sys
    from pathlib import Path
    ours, m = str(Path(__file__).resolve().parent.parent / "flugs").lower(), sys.monitoring

    def raised(code, _, wrong):
        if type(wrong) not in (AttributeError, NameError, UnboundLocalError) or not code.co_filename.lower().startswith(ours):
            return
        if type(wrong) is AttributeError:
            what = wrong.obj.__name__ if type(wrong.obj) is type(sys) else type(wrong.obj).__module__
            if not str(what).startswith("flugs"):
                return
        unseen.add(f"{Path(code.co_filename).name}, {code.co_name}: a name that isn't there", wrong)
    m.use_tool_id(m.DEBUGGER_ID + 3, "flugs-names")
    m.register_callback(m.DEBUGGER_ID + 3, m.events.RAISE, raised)
    m.set_events(m.DEBUGGER_ID + 3, m.events.RAISE)


_watch_futures()
_watch_names()


@pytest.fixture(autouse=True)
def nothing_goes_wrong_unseen(request):
    """No failure on a side thread, on a pool, in a Qt callback or in one from Windows may go unnoticed."""
    import sys
    import threading
    before = threading.excepthook, sys.excepthook, sys.unraisablehook

    def on_thread(args):
        unseen.add(f"the thread “{args.thread.name if args.thread else '?'}” ended with an error", args.exc_value)
        before[0](args)

    def in_callback(kind, wrong, trace):
        unseen.add("a Qt callback failed", wrong)
        before[1](kind, wrong, trace)

    def ignored(args):
        if args.exc_traceback:
            unseen.add("a callback from Windows failed", args.exc_value)
        before[2](args)
    threading.excepthook, sys.excepthook, sys.unraisablehook = on_thread, in_callback, ignored
    unseen.found.clear()
    yield unseen
    threading.excepthook, sys.excepthook, sys.unraisablehook = before
    found, unseen.found[:] = unseen.tell(), []
    if found and request.node.originalname not in ON_PURPOSE:
        pytest.fail(f"Something went wrong out of sight.\n{found}", pytrace=False)
