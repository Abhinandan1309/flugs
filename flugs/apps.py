"""Finds installed apps by the name shown in the Start menu."""
from __future__ import annotations

import ctypes
import functools
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import winreg

from . import win32


# Windows itself calls this one “Windows Explorer” in the file, and “File Explorer” everywhere else
OTHER_NAMES = {"file explorer": "explorer"}


def has_window(path: str) -> bool:
    """Whether a program has a window of its own, unlike the many small commands Windows comes with, such as help or sort."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        at = int.from_bytes(head[60:64], "little")
        return head[at:at + 4] == b"PE\0\0" and int.from_bytes(head[at + 92:at + 94], "little") == 2
    except (OSError, IndexError):
        return False


def by_file(name: str) -> str | None:
    """A program by the name of its file, such as mstsc or calc, wherever Windows would find it."""
    exe = OTHER_NAMES.get(name, name).replace(" ", "").removesuffix(".exe")
    if not re.fullmatch(r"[\w.+-]{2,40}", exe):
        return None
    if path := shutil.which(exe + ".exe"):
        return path
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}.exe").strip('" ')
        except OSError:
            continue
        if os.path.isfile(path):
            return path
    return None


@functools.lru_cache(1)
def own_tools() -> dict[str, str]:
    """The programs that come with Windows, by what each calls itself. Some PCs leave them out of the Start menu."""
    home, out = os.environ.get("SystemRoot", r"C:\Windows"), {}
    for folder in (os.path.join(home, "System32"), home):
        try:
            files = sorted(e.path for e in os.scandir(folder) if e.name.lower().endswith(".exe"))
        except OSError:
            continue
        for path in files:
            if has_window(path) and (says := win32._description(path).strip()):
                out.setdefault(re.sub(r"^(?:microsoft|windows)(?: \(r\))? ", "", says.casefold()), path)
    return out


class AppIndex:
    def __init__(self) -> None:
        self._apps: dict[str, str] = {}
        self._ready = threading.Event()

    def load(self) -> None:
        threading.Thread(target=self._load, daemon=True, name="apps").start()

    def _load(self) -> None:
        cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
        for wait in (1, 3, 0):  # Windows now and then refuses to start a program, and is fine a moment later
            try:
                out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                                     capture_output=True, timeout=30, creationflags=0x08000000).stdout
                data = json.loads(out.decode("utf-8", "replace"))
                self._apps = {a["Name"]: a["AppID"] for a in (data if isinstance(data, list) else [data])}
                break
            except Exception:
                time.sleep(wait)
        self._ready.set()

    def find(self, name: str) -> tuple[str, str] | None:
        self._ready.wait(25)
        want = name.casefold().strip()
        if not want:
            return None
        tests = (lambda n: n == want, lambda n: n.startswith(want), lambda n: want in n)
        for test in tests:
            hits = sorted((n for n in self._apps if test(n.casefold())), key=len)
            if hits:
                return hits[0], self._apps[hits[0]]
        if path := by_file(want):
            return name.strip().title() if name.islower() else name.strip(), path
        tools = own_tools()
        hits = sorted((n for n in tools if n == want or n.startswith(want + " ") or n.endswith(" " + want)), key=len)
        return (hits[0].title(), tools[hits[0]]) if hits else None

    def names(self) -> list[str]:
        """The programs people name, without help pages, websites and removers. Never waits."""
        return [n for n in self._apps if len(n) <= 30 and not re.search(r"uninstall|help|readme|website|manual|documentation|release notes", n, re.I)]

    def sure(self, name: str) -> str | None:
        """The app's full name, only when there is no doubt which one is meant. Never waits."""
        want = name.casefold().strip()
        if not want or not self._ready.is_set():
            return None
        names = [n for n in self._apps if n.casefold() == want] or \
                [n for n in self._apps if n.casefold().endswith(" " + want)]  # “chrome” for “Google Chrome”
        if names:
            return names[0] if len(names) == 1 else None
        path = by_file(want)
        return want if path and has_window(path) else None


def launch_app(app_id: str) -> None:
    if os.path.isabs(app_id) and app_id.lower().endswith(".exe") and os.path.isfile(app_id):
        os.startfile(app_id)  # also those that Windows asks permission for
        return
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])


def exe_of(app_id: str) -> str | None:
    """The program behind an id such as {1AC14E77-…}\\WindowsPowerShell\\v1.0\\powershell.exe"""
    if m := re.fullmatch(r"(\{[0-9A-Fa-f-]{36}\})\\(.+\.exe)", app_id):
        folder = ctypes.c_wchar_p()
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(m[1]).bytes_le)
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(folder)):
            return None
        app_id = os.path.join(folder.value or "", m[2])
        ctypes.windll.ole32.CoTaskMemFree(folder)
    return app_id if os.path.isabs(app_id) and app_id.lower().endswith(".exe") and os.path.isfile(app_id) else None


def launch_admin(app_id: str) -> bool:
    return win32.run_as_admin(exe_of(app_id) or f"shell:AppsFolder\\{app_id}", "", os.path.expanduser("~"))


def open_url(url: str) -> None:
    os.startfile(url)
