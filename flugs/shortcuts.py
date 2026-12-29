"""Flugs in the Start menu, and starting it with Windows."""
from __future__ import annotations

import os
from pathlib import Path

PROGRAMS = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"
ROOT = Path(__file__).resolve().parent.parent


def link(folder: Path) -> Path:
    return folder / "Flugs.lnk"


def make(folder: Path, program: str) -> None:
    from comtypes.client import CreateObject

    folder.mkdir(parents=True, exist_ok=True)
    s = CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(link(folder)))
    s.TargetPath, s.Arguments, s.WorkingDirectory = program, "-m flugs", str(ROOT)
    s.IconLocation, s.Description = str(ROOT / "flugs/art/flugs.ico"), "Flugs"
    s.Save()


def starts_with_windows(programs: Path = PROGRAMS) -> bool:
    return link(programs / "Startup").exists()


def set_up(program: str, with_windows: bool, programs: Path = PROGRAMS) -> None:
    """Always in the Start menu, so that it can be found by name; in Startup only if asked."""
    make(programs, program)
    if with_windows:
        make(programs / "Startup", program)
    else:
        link(programs / "Startup").unlink(missing_ok=True)
