"""Faults of our own: where they are written down, and how a thread that is always needed gets over one."""
import contextlib
import time
import traceback
from pathlib import Path

TROUBLE = Path(__file__).resolve().parent.parent / "errors.txt"
AGAIN = 60.0  # seconds before the same fault is written down once more
_noted: dict[str, float] = {}
on = False  # only the running app writes, never a test


def note(kind, error, trace) -> None:
    """Without a console nobody would ever see what went wrong. Only the place in the code is kept, nothing that was typed."""
    where = "".join(traceback.format_tb(trace))
    now = time.monotonic()
    if not on or now - _noted.get(where, -AGAIN) < AGAIN:
        return
    _noted[where] = now
    try:
        old = TROUBLE.read_text("utf-8")[-20_000:] if TROUBLE.exists() else ""
        TROUBLE.write_text(f"{old}{time.strftime('%Y-%m-%d %H:%M:%S')}\n{where}{kind.__name__}\n\n", "utf-8")
    except OSError:
        pass  # a folder that can't be written to


@contextlib.contextmanager
def kept():
    """Whatever goes wrong in here is written down, and the thread goes on."""
    try:
        yield
    except Exception as exc:
        note(type(exc), exc, exc.__traceback__)
