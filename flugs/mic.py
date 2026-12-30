"""Opens whichever microphone works, and finds another when that one goes away.

The sound library lists the devices once, when it starts. After a headset, dock or monitor is plugged in or out its
numbers are out of date, and opening one fails with “a device ID has been used that is out of range”. So the list is
read afresh before every opening, and if the usual microphone won't open, the others are tried.
"""
from __future__ import annotations

import re
from typing import Callable

import numpy as np

from .hadley import silence

NOT_A_MIC = re.compile(r"stereo mix|what u hear|speaker|output|loopback|wave out", re.I)
SKIP_API = re.compile(r"WDM-KS", re.I)  # takes the device away from every other program

NONE_FOUND = "No microphone was found. Connect one, or switch it on in Windows Settings > System > Sound."
WONT_OPEN = ("Windows won't open the microphone. In Settings > Privacy & security > Microphone, check that desktop apps may use it, "
             "and that no other program is holding on to it.")


class NoMicrophone(RuntimeError):
    pass


lists = 0  # how often the devices were listed again


def renew(library) -> bool:
    """Has the sound library list the devices again. Whether it did. No microphone may be open meanwhile."""
    global lists
    with silence() as free:
        if not free:
            return False
        try:
            library._terminate()
            library._initialize()
        except Exception:
            return False  # then the old list has to do
        lists += 1
        return True


class Resampler:
    """Brings sound recorded at another rate to the one the speech model takes, block by block without seams."""

    def __init__(self, rate: float, to: int) -> None:
        self.step = rate / to
        taps = np.arange(-32, 33)
        low = np.sinc(taps * min(1.0, 0.9 / self.step)) * np.hamming(65)  # keep out what the lower rate can't hold
        self.filter = (low / low.sum()).astype(np.float32)
        self.before = np.zeros(64, np.float32)
        self.at, self.last = 0.0, 0.0  # where the next sample falls in the coming block, and the sample before it

    def __call__(self, block: np.ndarray) -> np.ndarray:
        joined = np.concatenate([self.before, block])
        self.before = joined[-64:]
        smooth = np.concatenate([[self.last], np.convolve(joined, self.filter, "valid")])
        spots = np.arange(self.at, len(block), self.step)
        self.at = (spots[-1] + self.step if len(spots) else self.at) - len(block)
        self.last = smooth[-1]
        return np.interp(spots, np.arange(len(smooth)), smooth).astype(np.float32)


class Microphone:
    """`hear` gets blocks of `size` samples at `rate`, from the sound library's own thread."""

    def __init__(self, hear: Callable[[np.ndarray], None], rate: int, size: int) -> None:
        import sounddevice

        self.sd, self.hear, self.rate, self.size = sounddevice, hear, rate, size
        self.stream = None
        self.name = ""  # what Windows calls the one in use
        self.used: list = []  # devices that opened but then gave no sound

    def _refresh(self) -> None:
        renew(self.sd)

    def _choices(self) -> list[tuple[int | None, float, int]]:
        """Device number, its own rate and its channels. The one chosen in Windows comes first."""
        out: list[tuple[int | None, float, int]] = [(None, self.rate, 1)]
        try:
            devices, apis = list(self.sd.query_devices()), list(self.sd.query_hostapis())
        except Exception:
            return out
        real = [i for i, d in enumerate(devices) if d["max_input_channels"] > 0 and not NOT_A_MIC.search(d["name"])
                and not SKIP_API.search(apis[d["hostapi"]]["name"])]
        if not real:
            raise NoMicrophone(NONE_FOUND)
        usual = [a["default_input_device"] for a in apis if a["default_input_device"] in real]
        for i in dict.fromkeys([*usual, *real]):
            out.append((i, float(devices[i]["default_samplerate"]), min(2, devices[i]["max_input_channels"])))
        return out

    def _try(self, device: int | None, own_rate: float, channels: int) -> bool:
        ways = [(self.rate, 1), (own_rate, channels)] if device is not None else [(self.rate, 1)]
        for rate, count in ways:
            change = Resampler(rate, self.rate) if rate != self.rate else None
            held = [np.zeros(0, np.float32)]

            def callback(data, *_, change=change, held=held):
                sound = data[:, 0].copy() if data.shape[1] == 1 else data.mean(axis=1)
                if change is None:
                    self.hear(sound)
                    return
                held[0] = np.concatenate([held[0], change(sound)])
                while len(held[0]) >= self.size:
                    self.hear(held[0][:self.size])
                    held[0] = held[0][self.size:]
            extra = {} if device is None else {"device": device}
            stream = None
            try:
                stream = self.sd.InputStream(samplerate=rate, channels=count, dtype="float32",
                                             blocksize=round(self.size * rate / self.rate), callback=callback, **extra)
                stream.__enter__()
            except Exception:
                self._shut(stream)
                continue
            self.stream = stream
            return True
        return False

    def open(self) -> None:
        """Raises NoMicrophone, with what to do about it."""
        self.close()
        self._refresh()
        choices = self._choices()
        fresh = [c for c in choices if c[0] not in self.used]
        if not fresh:
            self.used.clear()
            fresh = choices
        for choice in fresh:
            if self._try(*choice):
                self.used.append(choice[0])  # so that if it stays silent, the next one is tried
                self.name = self._called(choice[0])
                return
        self.used.clear()
        raise NoMicrophone(WONT_OPEN)

    def _called(self, device: int | None) -> str:
        try:
            devices, apis = list(self.sd.query_devices()), list(self.sd.query_hostapis())
            if device is None:  # the older ways into Windows cut a name off after 31 letters
                device = next((a["default_input_device"] for a in reversed(apis) if a["default_input_device"] >= 0 and not SKIP_API.search(a["name"])), 0)
            short = str(devices[device]["name"])
            return max((d["name"] for d in devices if d["max_input_channels"] > 0 and (d["name"] == short or len(short) >= 25 and d["name"].startswith(short))), key=len).strip()
        except Exception:
            return ""

    def works(self) -> None:
        """Sound is coming in, so this one may be used again after an interruption."""
        self.used.clear()

    def rest(self) -> None:
        try:
            self.stream.stop()
        except Exception:
            self.close()  # it's gone already, so it isn't listening either

    def wake(self) -> None:
        try:
            self.stream.start()
        except Exception:
            self.open()  # it was unplugged meanwhile

    def close(self) -> None:
        stream, self.stream = self.stream, None
        self._shut(stream)

    @staticmethod
    def _shut(stream) -> None:
        if stream:
            try:
                stream.__exit__(None, None, None)
            except Exception:
                pass
