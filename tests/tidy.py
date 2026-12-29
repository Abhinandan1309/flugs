"""Closes the Notepad tabs that tests opened, and nothing else.

    .venv\\Scripts\\python -m tests.tidy        closes what an interrupted test left behind

Windows 11 hands every note to one shared Notepad, so a test's note can sit in the same window as the user's own.
Closing windows or ending the process could lose their unsaved notes, so this works tab by tab and leaves any tab
whose name could also be the user's. It uses neither the mouse nor the keyboard.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from flugs import win32

RECORDS = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages/Microsoft.WindowsNotepad_8wekyb3d8bbwe/LocalState/TabState"
TESTS = re.compile(r"\\Temp\\(flugs)-test-[^\\]+\\", re.I)
STATUS = re.compile(r"\. (Unmodified|Modified)\.$")
TAB, WINDOW, BUTTON, TEXT, ITEM = 50019, 50032, 50000, 50020, 50011
KIND, NAME, IDENT = 30003, 30005, 30011
INVOKE, SELECT, EXPAND = 10000, 10010, 10005


def split(label: str) -> tuple[str, bool]:
    """'plan.txt. Modified.' -> ('plan.txt', True)"""
    found = STATUS.search(label)
    return (label[:found.start()], found[1] == "Modified") if found else (label, True)  # unknown counts as edited


def record_path(data: bytes) -> str | None:
    """The file a saved tab points to. None for a note that was never saved, or anything unreadable."""
    if len(data) < 6 or data[:2] != b"NP" or data[3] != 1:
        return None
    size, at, shift = 0, 4, 0
    while at < len(data):
        size |= (data[at] & 127) << shift
        at, shift = at + 1, shift + 7
        if not data[at - 1] & 128:
            break
    raw = data[at:at + size * 2]
    return raw.decode("utf-16-le", "replace") if size and len(raw) == size * 2 else None


def left_behind(paths: list[str]) -> set[str]:
    """Names that only ever belonged to test files. A name the user has a file of as well is left alone."""
    tests = {Path(p).name for p in paths if TESTS.search(p)}
    return tests - {Path(p).name for p in paths if not TESTS.search(p)}


def records() -> list[str]:
    paths = []
    for f in RECORDS.glob("*.bin") if RECORDS.is_dir() else ():
        try:
            paths.append(record_path(f.read_bytes()))
        except OSError:
            pass
    return [p for p in paths if p]


def closable(labels: list[str], names: set[str], before: Counter) -> list[int]:
    """Which tabs to close: ours by name, and never a name that was already open before the test."""
    return [i for i, label in enumerate(labels) if split(label)[0] in names and not before[split(label)[0]]]


class _Notepad:
    def __init__(self) -> None:
        sys.coinit_flags = 0
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U

        self.U = U
        self.uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)

    def all(self, el, prop: int, value) -> list:
        found = el.FindAll(4, self.uia.CreatePropertyCondition(prop, value))
        return [found.GetElement(i) for i in range(found.Length)]

    def windows(self) -> list:
        return [x.hwnd for x in win32.list_windows() if x.process.lower() == "notepad.exe" and x.cls == "Notepad"]

    def tabs(self, hwnd: int) -> list:
        try:
            return self.all(self.uia.ElementFromHandle(hwnd), KIND, TAB)
        except Exception:
            return []  # the window has gone

    def labels(self) -> list[str]:
        return [t.CurrentName or "" for h in self.windows() for t in self.tabs(h)]

    def press(self, el) -> None:
        el.GetCurrentPattern(INVOKE).QueryInterface(self.U.IUIAutomationInvokePattern).Invoke()

    def answer(self, hwnd: int, ours: str = "") -> None:
        """Dismiss "file not found", and don't save the tab called `ours`. Any other question is the user's."""
        for box in self.all(self.uia.ElementFromHandle(hwnd), KIND, WINDOW):
            if box.CurrentName != "Notepad":
                continue
            words = " ".join(t.CurrentName or "" for t in self.all(box, KIND, TEXT))
            for b in self.all(box, KIND, BUTTON):
                name = (b.CurrentName or "").replace("’", "'")
                if "cannot find the" in words.lower() and name == "OK" or ours and ours in words and name == "Don't save":
                    self.press(b)
                    time.sleep(0.3)
                    return

    def close(self, hwnd: int, tab) -> bool:
        """Close one tab. Checked again right before pressing, as the user may be using Notepad meanwhile."""
        name, count = split(tab.CurrentName or "")[0], len(self.tabs(hwnd))
        choice = tab.GetCurrentPattern(SELECT).QueryInterface(self.U.IUIAutomationSelectionItemPattern)
        choice.Select()
        time.sleep(0.35)
        self.answer(hwnd)
        now, edited = split(tab.CurrentName or "")
        if not choice.CurrentIsSelected or now != name and (now != "Untitled" or edited):  # a missing file turns blank
            return False
        if buttons := self.all(tab, IDENT, "CloseButton"):
            self.press(buttons[0])
        elif not self.close_by_menu(hwnd, choice):  # an edited tab shows a dot instead of the button
            return False
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            time.sleep(0.15)
            if not win32.user32.IsWindow(hwnd) or len(self.tabs(hwnd)) < count:
                return True
            self.answer(hwnd, name)
        return False

    def close_by_menu(self, hwnd: int, choice) -> bool:
        for menu in self.all(self.uia.ElementFromHandle(hwnd), IDENT, "File"):
            menu = menu.GetCurrentPattern(EXPAND).QueryInterface(self.U.IUIAutomationExpandCollapsePattern)
            menu.Expand()
            time.sleep(0.4)
            entry = [e for e in self.all(self.uia.ElementFromHandle(hwnd), KIND, ITEM) if e.CurrentName == "Close tab"]
            if entry and choice.CurrentIsSelected:  # it closes whichever tab is in front
                self.press(entry[0])
                return True
            menu.Collapse()
        return False


def _on_thread(work, seconds: float):
    """UI Automation wants a thread of its own, and a stuck Notepad must not hang the tests."""
    out: list = []

    def run():
        try:
            out.append(work(_Notepad()))
        except Exception as exc:
            print(f"could not tidy Notepad: {type(exc).__name__}: {exc}", flush=True)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    return out[0] if out else None


def open_tabs() -> Counter:
    return Counter(split(x)[0] for x in _on_thread(lambda n: n.labels(), 15) or [])


def close_tabs(names: set[str], before: Counter | None = None, seconds: float = 60) -> tuple[int, int]:
    """Returns how many were closed, and how many of ours are still open."""
    before, end = before or Counter(), time.monotonic() + seconds - 5

    def work(n: _Notepad) -> tuple[int, int]:
        closed = 0
        for hwnd in n.windows():
            misses = 0
            while misses < 3 and time.monotonic() < end:
                tabs = n.tabs(hwnd)
                ours = closable([t.CurrentName or "" for t in tabs], names, before)
                if not ours:
                    break
                try:
                    done = n.close(hwnd, tabs[ours[-1]])
                except Exception:
                    done = False  # the user or Notepad changed something at that moment
                closed, misses = closed + done, 0 if done else misses + 1
        return closed, len(closable(n.labels(), names, before))

    return _on_thread(work, seconds) or (0, -1)


def cancel_saving(names: set[str], seconds: float = 20) -> int:
    """Cancel a test's Save as window and its “replace this file?” question, wherever they are. Nothing gets saved.
    Returns how many are left. One that mentions none of `names` may be the user's, so it stays."""
    def work(n: _Notepad) -> int:
        left = []
        for _ in range(4):  # the question first, then the window under it
            left = []
            for x in win32.list_windows():
                if x.process.lower() != "notepad.exe" or x.cls != "#32770":
                    continue
                box = n.uia.ElementFromHandle(x.hwnd)
                words = [e.CurrentName or "" for e in n.all(box, KIND, TEXT)]
                words += [str(e.GetCurrentPropertyValue(30045) or "") for e in n.all(box, KIND, 50004)]
                if any(name in w for name in names for w in words):
                    left.append(x.hwnd)
                    no = [b for b in n.all(box, KIND, BUTTON) if b.CurrentName in ("No", "Cancel")]
                    if no:
                        n.press(next((b for b in no if b.CurrentName == "No"), no[0]))
                        time.sleep(0.5)
                        break
            if not left:
                break
        return len(left)

    out = _on_thread(work, seconds)
    return -1 if out is None else out


def stop_programs() -> int:
    """Browsers and scripts that a stopped run left open. Only those that were given a test folder of ours, and never
    Notepad, Paint or another program: one of their processes can hold the user's own work as well."""
    look = ("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.Name -match '^(msedge|chrome|firefox|code|python|pythonw|powershell)\\.exe$' -and $_.CommandLine -match 'flugs-test-[a-z0-9_]{8}' "
            "-and $_.CommandLine -notmatch 'Get-CimInstance' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }")
    done = subprocess.run(["powershell", "-NoProfile", "-Command", look], capture_output=True, text=True, creationflags=0x08000000, timeout=40)
    for folder in Path(tempfile.gettempdir()).glob("flugs-test-*"):
        shutil.rmtree(folder, ignore_errors=True)
    return len(done.stdout.split())


def sweep() -> tuple[int, int]:
    """Tabs from a test that was stopped before it could clean up."""
    stop_programs()
    names = left_behind(records())
    return close_tabs(names) if names else (0, 0)


if __name__ == "__main__":
    win32.enable_dpi_awareness()
    closed, left = sweep()
    print(f"closed {closed} leftover test tabs" + (f", {left} still open" if left else ""))
