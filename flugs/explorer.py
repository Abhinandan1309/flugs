"""Which file a name in File Explorer stands for. Explorer often leaves out the ending, and only that says whether it is a program."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import win32

DESKTOP = ("Progman", "WorkerW")
WAIT = 1.5  # seconds: Explorer can be busy, for example with a drive that isn't there any more


def _ask(question) -> None:
    """Lets `question` put something to Explorer, and goes on without the answer if that takes too long."""
    def ask() -> None:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        try:
            question(comtypes.client.CreateObject("Shell.Application", dynamic=True))
        except Exception:
            pass
        finally:
            comtypes.CoUninitialize()
    asked = threading.Thread(target=ask, daemon=True, name="explorer")
    asked.start()
    asked.join(WAIT)


def _open(shell, hwnd: int) -> list:
    """What is open in this window, one for each tab, or the desktop."""
    if win32.class_name(hwnd) in DESKTOP:
        return [shell.NameSpace(0)]
    out = []
    for w in shell.Windows():
        try:
            if int(w.HWND) == hwnd:
                out.append(w.Document.Folder)
        except Exception:
            continue  # another kind of window, or one that is just closing
    return out


def folders(hwnd: int) -> list[Path]:
    """The folders open in this window. None at all if Explorer doesn't say, or shows something else, such as search results."""
    if win32.class_name(hwnd) in DESKTOP:
        home = Path(os.environ.get("USERPROFILE", str(Path.home())))
        return [home / "Desktop", home / "OneDrive" / "Desktop", Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"]
    out: list[Path] = []
    _ask(lambda shell: out.extend(Path(f.Self.Path) for f in _open(shell, hwnd)))
    return list(out)


def listed(hwnd: int, name: str) -> list[Path]:
    """What Explorer itself has under this name there. That also works in Home, in search results and inside a zip, but takes longer."""
    out, end = [], time.monotonic() + WAIT

    def look(shell) -> None:
        for folder in _open(shell, hwnd):
            for item in folder.Items():
                if time.monotonic() > end:
                    return
                if item.Name == name:
                    out.append(Path(item.Path))
    _ask(look)
    return list(out)


def shows_endings() -> bool:
    """Does Windows show the whole names of files? If not, “plan.xlsx” may be plan.xlsx.exe."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as key:
            return winreg.QueryValueEx(key, "HideFileExt")[0] == 0
    except OSError:
        return False


def files(hwnd: int, name: str) -> list[Path] | None:
    """Everything there that is shown under this name, a folder too. None if that can't be told."""
    out, there = [], folders(hwnd)
    for folder in there:
        try:
            if (folder / name).exists():
                out.append(folder / name)
            if not (folder / name).is_file():
                out += [Path(e.path) for e in os.scandir(folder) if Path(e.name).stem == name and e.is_file()]
        except (OSError, ValueError):
            continue
    if not out or not all(f.is_absolute() for f in there):  # one of the tabs shows something else, and it may be the one in front
        out += listed(hwnd, name)
    return out or None
