"""Was that the person, or something this PC was playing? A call on loudspeaker, a video or a read-out message must not
be able to give orders. Nothing is recorded for it: Windows only tells how loud its sound is, many times a second. When
the microphone goes up and down together with that, it is hearing the speakers. With headphones it never does."""
from __future__ import annotations

import contextlib
import threading
import time
from collections import deque

import numpy as np

STEP = 0.032   # seconds between two looks
KEEP = 40.0    # seconds of loudness to look back on
QUIET = 0.002  # below this the PC is as good as silent
ALIKE = 0.82   # how well the two must go together
LAGS = range(-6, 19)  # the sound reaches the microphone a little later than Windows reports it
FAINT = 0.03  # of full volume; below this a voice can't be made out


def _shape(level: np.ndarray, floor: float) -> np.ndarray:
    return np.log(np.maximum(level, floor))


def alike(heard: np.ndarray, played: np.ndarray, before: int) -> float:
    """How well the loudness of what was heard follows what was played: 1 is exactly. `played` starts `before` steps earlier."""
    if len(heard) < 12:
        return 0.0
    top = np.percentile(heard, 95)
    if top <= 0:
        return 0.0
    a = _shape(heard, max(np.percentile(heard, 5), top / 30))
    a = a - a.mean()
    best = 0.0
    for lag in LAGS:
        at = before - lag
        part = played[at:at + len(heard)] if at >= 0 else played[:0]
        if len(part) < len(heard) or part.max() < QUIET:
            continue
        b = _shape(part, max(QUIET, part.max() / 30))
        b = b - b.mean()
        size = np.sqrt((a * a).sum() * (b * b).sum())
        if size > 1e-9:
            best = max(best, float((a * b).sum() / size))
    return best


def loudness(audio: np.ndarray, rate: int) -> np.ndarray:
    n = int(rate * STEP)
    whole = audio[:len(audio) // n * n].reshape(-1, n)
    return np.sqrt((whole.astype(np.float64) ** 2).mean(axis=1)) if len(whole) else np.zeros(0)


class Speakers:
    """How loud this PC's own sound has been in the last seconds."""

    def __init__(self) -> None:
        self.levels: deque[tuple[float, float]] = deque(maxlen=int(KEEP / STEP))
        self.microphone, self.silenced = "", False  # which one Windows uses now, and whether it is muted there
        self._ended = threading.Event()

    def start(self) -> None:
        self.stop()  # whoever still watches for the session before
        threading.Thread(target=self._watch, args=(self._ended,), daemon=True, name="speakers").start()

    def stop(self) -> None:
        self._ended.set()
        self._ended = threading.Event()

    def _watch(self, ended: threading.Event) -> None:
        try:
            import comtypes
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass
        read, asked, looked = None, 0.0, 0.0
        while not ended.wait(STEP / 2):  # Windows rounds it up
            now = time.monotonic()
            if now - looked > 0.7:  # earphones may have been plugged in or out
                looked = now
                try:
                    self.microphone, self.silenced = _usual_microphone()
                except Exception:
                    self.microphone, self.silenced = "", False  # none at all, or Windows is busy changing them
            if now - asked > 3:  # another device may have been plugged in or chosen
                asked = now
                try:
                    read = _meter()
                except Exception:
                    read = None  # no speakers, so nothing can be overheard
            if read:
                try:
                    self.levels.append((now, read()))
                except Exception:
                    read = None

    def said(self, audio: np.ndarray, rate: int, ended: float) -> bool:
        """Did this sound, whose last moment was at `ended`, come out of the PC?"""
        return (self.follows(audio, rate, ended) or 0.0) >= ALIKE

    def follows(self, audio: np.ndarray, rate: int, ended: float) -> float | None:
        """How well it goes together with what the PC played, up to 1. None if that can't be told."""
        levels = list(self.levels)
        heard = loudness(audio, rate)
        if not levels or len(heard) < 12:
            return None
        if max(v for _, v in levels) < QUIET:
            return 0.0
        margin = LAGS.stop + 1
        times = ended - STEP * (np.arange(len(heard) + 2 * margin, 0, -1) - margin)
        at, value = zip(*levels)
        played = np.interp(times, at, value, left=0.0, right=0.0)
        spoken = heard > np.percentile(heard, 95) / 5 if len(heard) else heard
        if not spoken.any() or (played[margin:margin + len(heard)] >= QUIET).mean() < 0.3:
            return 0.0
        return alike(heard, played, margin)


_kinds: tuple = ()


def _audio() -> tuple:
    """What Windows calls its sound devices, their loudness and their volume."""
    global _kinds
    if _kinds:
        return _kinds
    from ctypes import POINTER, c_float, c_int, c_uint32, c_void_p, wintypes

    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class Level(IUnknown):
        _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "peak"))]

    class Volume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [*(COMMETHOD([], HRESULT, name) for name in  # the ones before it, which are never called
                       ("RegisterControlChangeNotify", "UnregisterControlChangeNotify", "GetChannelCount", "SetMasterVolumeLevel",
                        "SetMasterVolumeLevelScalar", "GetMasterVolumeLevel")),
                     COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "level")),
                     *(COMMETHOD([], HRESULT, name) for name in
                       ("SetChannelVolumeLevel", "SetChannelVolumeLevelScalar", "GetChannelVolumeLevel", "GetChannelVolumeLevelScalar", "SetMute")),
                     COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(c_int), "muted"))]

    class Device(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], wintypes.DWORD, "context"),
                               (["in"], c_void_p, "params"), (["out"], POINTER(c_void_p), "found")),
                     COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], wintypes.DWORD, "access"), (["out"], POINTER(c_void_p), "store")),
                     COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(c_void_p), "id"))]

    class Devices(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_uint32, "flow"), (["in"], wintypes.DWORD, "state"),
                               (["out"], POINTER(c_void_p), "all")),
                     COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_uint32, "flow"), (["in"], c_uint32, "role"),
                               (["out"], POINTER(POINTER(Device)), "device"))]
    _kinds = Level, Volume, Devices
    return _kinds


def _devices():
    import comtypes
    return comtypes.CoCreateInstance(comtypes.GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=_audio()[2])


def silent() -> str:
    """Why nothing can be heard from this PC: its sound is muted or turned all the way down. Nothing if it can, or if Windows doesn't say."""
    import ctypes
    from ctypes import POINTER

    try:
        import comtypes
        with contextlib.suppress(OSError):  # this thread may have been set up in another way already
            comtypes.CoInitializeEx(0)
        volume = _audio()[1]
        now = ctypes.cast(_devices().GetDefaultAudioEndpoint(0, 0).Activate(volume._iid_, 23, None), POINTER(volume))
        return "muted" if now.GetMute() else "turned down" if now.GetMasterVolumeLevelScalar() < FAINT else ""
    except Exception:  # a PC without speakers answers with a COMError, which is no OSError
        return ""


def _own_name(device) -> str:
    """Windows' own name for a device, which stays the same."""
    import ctypes

    name = ctypes.c_void_p(device.GetId())
    try:
        return ctypes.wstring_at(name)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(name)


def loudspeakers() -> str:
    """Windows' own name for the loudspeakers or earphones that are chosen there, or nothing if it doesn't say."""
    try:
        import comtypes
        with contextlib.suppress(OSError):
            comtypes.CoInitializeEx(0)
        return _own_name(_devices().GetDefaultAudioEndpoint(0, 0))
    except Exception:  # a PC without speakers answers with a COMError, which is no OSError
        return ""


def _usual_microphone() -> tuple[str, bool]:
    """Windows' own name for the microphone that is chosen there, and whether it is muted."""
    import ctypes
    from ctypes import POINTER

    device = _devices().GetDefaultAudioEndpoint(1, 0)
    chosen = _own_name(device)
    try:
        volume = _audio()[1]
        muted = bool(ctypes.cast(device.Activate(volume._iid_, 23, None), POINTER(volume)).GetMute())
    except Exception:  # a PC without a microphone or speakers answers with a COMError, which is no OSError
        muted = False
    return chosen, muted


def microphone_name() -> str:
    """What the microphone chosen in Windows is called there, or nothing if there is none."""
    import ctypes
    from ctypes import POINTER, c_int, c_uint16, c_uint32, c_void_p, c_wchar_p

    from comtypes import GUID

    class Key(ctypes.Structure):
        _fields_ = [("group", GUID), ("number", c_uint32)]

    class Value(ctypes.Structure):
        _fields_ = [("kind", c_uint16), ("_", c_uint16 * 3), ("text", c_void_p), ("more", c_void_p)]

    try:
        store = _devices().GetDefaultAudioEndpoint(1, 0).OpenPropertyStore(0)
        table = ctypes.cast(ctypes.cast(store, POINTER(c_void_p))[0], POINTER(c_void_p))
        read = ctypes.WINFUNCTYPE(c_int, c_void_p, POINTER(Key), POINTER(Value))(table[5])
        release = ctypes.WINFUNCTYPE(c_uint32, c_void_p)(table[2])
        value = Value()
        try:
            key = Key(GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)
            return ctypes.cast(value.text, c_wchar_p).value or "" if read(store, key, value) == 0 and value.kind == 31 else ""
        finally:
            ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
            release(store)
    except Exception:  # a PC without a microphone or speakers answers with a COMError, which is no OSError
        return ""


def _meter():
    """A function that gives the loudness of what the default speakers play now, from 0 to 1."""
    import ctypes
    from ctypes import POINTER

    Level, devices = _audio()[0], _devices()  # noqa: N806
    found = []
    for role in (0, 2):  # calls may use other speakers than music
        try:
            found.append(ctypes.cast(devices.GetDefaultAudioEndpoint(0, role).Activate(Level._iid_, 23, None), POINTER(Level)))
        except Exception:  # a PC without a microphone or speakers answers with a COMError, which is no OSError
            pass
    if not found:
        raise OSError("no speakers")
    return lambda: max(m.GetPeakValue() for m in found)
