import ctypes
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from . import win32

win32.enable_dpi_awareness()

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QIcon, QPalette
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError as missing:  # started without a console, so without this nothing at all would be seen
    ctypes.windll.user32.MessageBoxW(None, f"Flugs isn't completely set up: {missing}\n\nOpen run.bat again. It installs what is missing.", "Flugs", 0x10)
    os._exit(1)

ICON = str(Path(__file__).parent / "art" / "flugs.ico")


def sign_of_life() -> QLabel:
    """The logo, where the button will be. Loading the rest takes a second, or several right after Windows has started,
    and without a sign people start it again."""
    sign = QLabel()
    sign.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                        | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
    sign.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    sign.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    sign.setWindowTitle("Flugs is starting")
    sign.setPixmap(QIcon(ICON).pixmap(40, 40))
    sign.setFixedSize(52, 52)
    sign.setAlignment(Qt.AlignmentFlag.AlignCenter)
    area = QApplication.primaryScreen().availableGeometry()
    sign.move(area.center().x() - 26, area.top() + 10)
    sign.show()
    QApplication.processEvents()
    return sign


def already_running(patience: float = 0.0) -> bool:
    """Two copies would fight over the mouse, so a second start only brings the first one up."""
    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.windll.user32
    kernel32.CreateMutexW.restype, kernel32.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    until = time.monotonic() + patience  # the copy that started this one is still closing
    while True:
        ctypes.set_last_error(0)
        main.lock = kernel32.CreateMutexW(None, False, "Flugs.OneCopy")
        if ctypes.get_last_error() not in (183, 5):  # 5: the other copy runs as administrator
            return False
        if main.lock:
            kernel32.CloseHandle(main.lock)
        if time.monotonic() >= until:
            break
        time.sleep(0.1)
    hwnd = user32.FindWindowW(None, "Flugs")
    while hwnd and not win32.process_name(win32.pid_of(hwnd)).startswith("python"):  # the folder of that name, open in File Explorer
        hwnd = user32.FindWindowExW(None, ctypes.c_void_p(hwnd), None, "Flugs")
    if hwnd:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    return True


TROUBLE = Path(__file__).resolve().parent.parent / "errors.txt"


def note(kind, error, trace) -> None:
    """Without a console nobody would ever see what went wrong. Only the place in the code is kept, nothing that was typed."""
    try:
        where = "".join(traceback.format_tb(trace))
        old = TROUBLE.read_text("utf-8")[-20_000:] if TROUBLE.exists() else ""
        TROUBLE.write_text(f"{old}{time.strftime('%Y-%m-%d %H:%M:%S')}\n{where}{kind.__name__}\n\n", "utf-8")
    except OSError:
        pass  # a folder that can't be written to


def main() -> int:
    if "--admin" in sys.argv and not win32.is_admin():
        from .ui import own_program
        win32.run_as_admin(own_program(), "-m flugs --again", str(Path(__file__).resolve().parent.parent))
        return 0
    if already_running(10 if "--again" in sys.argv else 0):
        return 0
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Flugs")  # our own icon, not Python's
    app = QApplication(sys.argv)
    app.setApplicationName("Flugs")
    app.setWindowIcon(QIcon(ICON))
    look = app.palette()
    look.setColor(QPalette.ColorRole.Accent, QColor("#3f4fb8"))  # tick boxes and the like, instead of the colour chosen in Windows
    app.setPalette(look)
    sign = sign_of_life()
    from . import cursor
    from .config import Settings, adopt_key
    from .ui import Overlay
    settings = Settings.load()
    adopt_key(settings.server_url)
    window = Overlay(settings)

    def tell(kind, error, trace) -> None:
        note(kind, error, trace)
        window._tell(f"That didn't open or finish because of a fault in Flugs. {TROUBLE.name}, in its folder, says where.")
    sys.excepthook = tell  # also for whatever a click starts
    threading.excepthook = lambda x: note(x.exc_type, x.exc_value, x.exc_traceback)
    window.agent.auto_aim = window.agent.executor.in_view = True
    window.launch()
    sign.close()
    window.tuner.start()
    threading.Thread(target=cursor.yours, daemon=True).start()  # in case the last run was cut off while it had the mouse
    code = app.exec()
    window.agent.finish()
    cursor.yours()
    return code


if __name__ == "__main__":
    try:
        code = main()
    except Exception as exc:
        note(type(exc), exc, exc.__traceback__)
        ctypes.windll.user32.MessageBoxW(None, f"Flugs couldn't start: {type(exc).__name__}: {exc}\n\nMore is in {TROUBLE}", "Flugs", 0x10)
        code = 1
    os._exit(code)  # a question to another program that never answers would otherwise keep this one alive
