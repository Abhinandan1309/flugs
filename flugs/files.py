"""The files a person means when they say a name, and opening one."""
from __future__ import annotations

import os
import time
from pathlib import Path

show = os.startfile


def kept(kinds: tuple = (), folders: bool = False, seconds: float = 3.0) -> list[Path]:
    """What is in the places where people keep their files, the newest first. Without kinds, all there is."""
    home, end = Path.home(), time.monotonic() + seconds
    places = [home / "Documents" / "Flugs", home / "Pictures" / "Flugs", home / "Documents", home / "Desktop", home / "Downloads", *home.glob("OneDrive*"), home / "Pictures"]
    seen: dict[Path, float] = {p: p.stat().st_mtime for p in places if p.is_dir()} if folders else {}
    for place in places:
        for folder, inner, files in os.walk(place):
            depth = len(Path(folder).relative_to(place).parts)
            inner[:] = [] if depth >= 3 or time.monotonic() > end else [d for d in inner if not d.startswith((".", "~", "$")) and d not in ("node_modules", "venv")]
            for f in [*files, *(inner if folders else ())]:
                if (not kinds or f.lower().endswith(kinds)) and not f.startswith(("~", ".")) and f.lower() != "desktop.ini":
                    try:
                        seen[Path(folder, f)] = os.path.getmtime(os.path.join(folder, f))
                    except OSError:
                        continue
    return sorted(seen, key=seen.get, reverse=True)
