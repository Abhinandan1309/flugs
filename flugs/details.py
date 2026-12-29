"""A few lines about this PC and this run, for the top of the activity list, so that a copy of it explains a problem by itself.
Never names, addresses, keys, or anything from a file or a window."""
from __future__ import annotations

import ctypes
import sys

from . import models, win32



def _scale(box: tuple[int, int, int, int]) -> int:
    """The scaling chosen in Windows for a screen, in percent."""
    try:
        screen = win32.user32.MonitorFromPoint(win32.w.POINT((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), 2)
        x, y = ctypes.c_uint(96), ctypes.c_uint(96)
        ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(screen), 0, ctypes.byref(x), ctypes.byref(y))
        return round(x.value * 100 / 96)
    except OSError:
        return 100


def lines(agent) -> list[str]:
    s, screens, version = agent.settings, win32.monitors(), sys.getwindowsversion()
    size = lambda m: (m.box[2] - m.box[0], m.box[3] - m.box[1])  # noqa: E731
    out = [f"Flugs, on Windows build {version.build}, " + ("over a remote connection" if win32.at_a_distance() else "used at the PC itself"),
           "Screens: " + ", ".join(f"{size(m)[0]} x {size(m)[1]} at {_scale(m.box)}%" for m in screens),
           f"Model: {'Kimi' if models.KIMI.search(s.model.lower()) else 'DeepSeek' if 'deepseek' in s.model.lower() else 'another one'}, "
           f"{'short' if s.short_actions else 'JSON'} commands, {'pictures' if s.send_images else 'no pictures'}{', places in pixels' if s.pixel_points else ''}"]
    if s.send_images:
        for wide, high in dict.fromkeys(map(size, screens)):
            sent, found = agent._sent_size((wide, high)), s.aims.get(agent._aim_key((wide, high)))
            how = "not measured yet" if not isinstance(found, dict) or "proof" not in found else \
                f"off by {found['proof'][0]} of 1000, {found['proof'][1]} once put right; in use: x {found['x'][0]} {found['x'][1]:+}, y {found['y'][0]} {found['y'][1]:+}"
            out.append(f"Aim on {wide} x {high}: {how}; picture sent {sent[0]} x {sent[1]}")
    if agent._aim_dropped:
        out.append(f"Aim corrections dropped because real clicks missed: {sum(agent._aim_dropped.values())}")
    out += [f"Mouse {x}" for x in agent.takeover.seen]
    out += [f"Pointer put back just before {x}" for x in win32.astray]
    out += [f"Drag that left nothing {x}" for x in agent.executor.blanks]
    if agent.looked_again or not agent.settings.look_again:
        out.append(f"Clicks not done because their place had changed: {agent.looked_again}" if agent.settings.look_again else "Looking again before a click is switched off")
    return out
