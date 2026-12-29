"""Whose voice is it? A small model (WeSpeaker CAM++, CC BY 4.0) turns a piece of speech into a direction, which is nearly
the same for one person whatever they say. It runs on the processor in 10 to 30 ms, and nothing about a voice is saved
unless “Only listen to my voice” is switched on. Then those 512 numbers, from which no speech can be made, stay on this PC."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

FILE = Path(__file__).resolve().parent.parent / "models" / "voice" / "voice.onnx"
MINE = FILE.parent.parent.parent / "my-voice.json"
RATE, SHORTEST = 16000, 0.6  # seconds below which it can't tell

# How alike two pieces must be to be the same person, by their length. Measured on five people from India reading English:
# all but 1 in 100 of a person's own pieces are above the first line, and other people are mostly far below the second.
LENGTHS = (0.6, 0.9, 1.4, 2.2)
WHEN_QUIETER = (0.24, 0.32, 0.46, 0.55)
OTHERWISE = (0.17, 0.24, 0.35, 0.43)


def _bands(count: int = 80, size: int = 512) -> np.ndarray:
    def mel(f):
        return 1127 * np.log(1 + f / 700)
    edges, m = np.linspace(mel(20.0), mel(8000.0), count + 2), mel(np.arange(size // 2) * RATE / size)
    up, down = (m - edges[:-2, None]) / np.diff(edges)[:-1, None], (edges[2:, None] - m) / np.diff(edges)[1:, None]
    return np.pad(np.maximum(0, np.minimum(up, down)), ((0, 0), (0, 1))).astype(np.float32)


BANDS, WINDOW = _bands(), np.hamming(400).astype(np.float32)


def picture(audio: np.ndarray) -> np.ndarray:
    """The sound as the model wants to see it: 80 bands, a hundred times a second."""
    f = np.lib.stride_tricks.sliding_window_view(audio * 32768, 400)[::160].astype(np.float32)
    f = f - f.mean(axis=1, keepdims=True)
    f = np.concatenate([f[:, :1] * 0.03, f[:, 1:] - 0.97 * f[:, :-1]], axis=1) * WINDOW
    x = np.log(np.maximum((np.abs(np.fft.rfft(f, 512)) ** 2) @ BANDS.T, 1.1920929e-07))
    return (x - x.mean(axis=0)).astype(np.float32)


class Who:
    def __init__(self, file: Path = FILE) -> None:
        import onnxruntime as rt

        options = rt.SessionOptions()
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # idle threads that keep spinning slow the words down by 60 ms
        self._session = rt.InferenceSession(str(file), options, providers=["CPUExecutionProvider"])
        self._input = self._session.get_inputs()[0].name

    def __call__(self, audio: np.ndarray) -> np.ndarray | None:
        if len(audio) < SHORTEST * RATE:
            return None
        v = self._session.run(None, {self._input: picture(audio[:3 * RATE])[None]})[0].ravel()
        size = float(np.linalg.norm(v))
        return v / size if size > 0 else None


def remember(voice: np.ndarray, clear: float, file: Path | None = None) -> None:
    try:
        (file or MINE).write_text(json.dumps({"voice": [round(float(x), 5) for x in voice], "clear": round(float(clear), 3)}), "utf-8")
    except OSError:
        pass  # then it is learnt again next time


def remembered(file: Path | None = None) -> tuple[np.ndarray, float] | None:
    try:
        raw = json.loads((file or MINE).read_text("utf-8"))
        voice = np.array(raw["voice"], dtype=np.float32)
        size = float(np.linalg.norm(voice))
        return (voice / size, min(1.0, max(0.62, float(raw["clear"])))) if voice.ndim == 1 and voice.size > 100 and 0.5 < size < 2 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def forget(file: Path | None = None) -> None:
    (file or MINE).unlink(missing_ok=True)


def load(file: Path = FILE) -> Who | None:
    """The model, or nothing if it isn't there. Loudness, pitch and tone then have to do."""
    try:
        return Who(file) if file.is_file() else None
    except Exception:
        return None


def limit(seconds: float, quieter: bool) -> float:
    return float(np.interp(seconds, LENGTHS, WHEN_QUIETER if quieter else OTHERWISE))
