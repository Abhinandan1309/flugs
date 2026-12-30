"""Keeps a long job on this PC while it runs, so that “continue” still works after Flugs was closed, the PC restarted
or the power went. The file goes away as soon as the job is finished, and is ignored after three days."""
import json
import os
import threading
import time
from pathlib import Path

FILE: Path | None = Path(__file__).resolve().parent.parent / "unfinished.json"  # None keeps nothing
GOOD_FOR = 3 * 24 * 3600  # seconds
LINES = 400  # of its history
_writing = threading.Lock()


def _patiently(what, *args):
    """A virus scanner or a backup can hold a file for a moment. The job mustn't be lost over that."""
    for wait in (0.01, 0.02, 0.05, 0.1, 0.2):
        try:
            return what(*args)
        except PermissionError:
            time.sleep(wait)
    return what(*args)


def _write(data: dict) -> None:
    if not FILE:
        return
    new = FILE.with_suffix(".new")
    with _writing:
        try:
            new.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            _patiently(os.replace, new, FILE)  # so a power cut leaves the old one or the new one, never half of one
        except (OSError, ValueError):
            try:
                new.unlink(missing_ok=True)
            except OSError:
                pass


def save(request: str, plan, history: list[str], dropped: tuple[int, list[str]], waiting: list[str] = (), stopped: bool = False,
         failed: list[str] = ()) -> None:
    """`waiting` is what the user has said since the model last looked. `stopped` means that they ended it themselves."""
    _write({"at": time.time(), "request": request, "steps": plan.steps, "facts": plan.facts, "asked": plan.requests.items, "later": plan.requests.aside(), "history": history[-LINES:],
            "dropped": dropped, "waiting": list(waiting), "stopped": stopped, "failed": list(failed)})


def load(plan) -> tuple[str, list[str], tuple[int, list[str]], bool, list[str]] | None:
    """Fills the plan. Gives the request, the history, what was left out of it, whether the user should be told about it,
    which is so once, and never if they stopped it themselves, and what failed and hasn't worked since."""
    if not FILE:
        return None
    try:
        data = json.loads(_patiently(FILE.read_text, "utf-8"))
        if not 0 <= time.time() - data["at"] < GOOD_FOR:
            clear()
            return None
        pairs = lambda what: [[str(t), bool(done)] for t, done in data[what]]  # noqa: E731
        steps, asked, facts, history, waiting = pairs("steps"), pairs("asked"), *([str(x) for x in data[k]] for k in ("facts", "history", "waiting"))
        dropped = int(data["dropped"][0]), [str(x) for x in data["dropped"][1]]
        request, news = str(data["request"]), not data["stopped"]
        failed = [str(x) for x in data.get("failed", [])]  # older files don't have it
        later = [n for n in data.get("later", []) if type(n) is int and 0 < n <= len(asked)]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    plan.steps, plan.facts, plan.requests.items = steps, facts, asked
    plan.requests.put_aside(later)
    for text in waiting:
        history.append(f"USER: {text}")
        plan.requests.hear(text)
        request = f"{request} {text}"[-4000:]
    if news:
        _write({**data, "stopped": True})
    return request, history, dropped, news, failed


def clear() -> None:
    if not FILE:
        return
    with _writing:
        try:
            FILE.unlink(missing_ok=True)
        except OSError:
            pass
