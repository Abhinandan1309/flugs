"""Which file a name in File Explorer stands for. Explorer often leaves out the ending, and only that says whether it is a program."""
from __future__ import annotations

import os
import threading
from pathlib import Path

WAIT = 1.5  # seconds: Explorer can be busy, for example with a drive that isn't there any more


def folders(hwnd: int) -> list[Path]:
    """The folders open in this window, one for each tab. The desktop if it isn't one of Explorer's own windows."""
    out: list[Path] = []

    def ask() -> None:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        try:
            for w in comtypes.client.CreateObject("Shell.Application", dynamic=True).Windows():
                try:
                    if int(w.HWND) == hwnd:
                        out.append(Path(w.Document.Folder.Self.Path))
                except Exception:
                    continue  # another kind of window, or one that is just closing
        except Exception:
            pass
        finally:
            comtypes.CoUninitialize()
    asked = threading.Thread(target=ask, daemon=True, name="explorer")
    asked.start()
    asked.join(WAIT)
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    return list(out) or [home / "Desktop", home / "OneDrive" / "Desktop", Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"]


def files(hwnd: int, name: str) -> list[Path]:
    """All files there that are shown under this name."""
    out = []
    for folder in folders(hwnd):
        try:
            if (folder / name).is_file():
                out.append(folder / name)
            else:
                out += [Path(e.path) for e in os.scandir(folder) if Path(e.name).stem == name and e.is_file()]
        except (OSError, ValueError):
            continue
    return out
