"""Gets the two speech models from their makers: the one that listens (Parakeet) and the one that speaks (Hadley).

Every file is one exact version and is checked before it counts. What has arrived is kept, so a broken connection only costs the rest.
Nothing about the person or this PC is sent."""
from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import httpx

ITSELF = True  # whether it gets what is missing without being asked. Not where the models come with the program and the PC may have no internet
MODELS = Path(__file__).resolve().parent.parent / "models"
TRIES, REST = 5, 2.0  # how often in a row it goes on after a break that brought nothing, and the seconds between
HF = "https://huggingface.co/"


class Part(NamedTuple):
    url: str
    path: str  # below the models folder. A folder, if it's a package to unpack
    size: int
    sha: str
    inside: str = ""  # what is wanted from a package


_EARS = HF + "istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/14bad591109f9512ad41f964d38c55b3c5d4a67e/"
_HER = HF + "gradium/phonon-31m-en/resolve/92741c5b07d085ff840e26fea8ce43110b87852f/"
LISTENS = [
    Part(_EARS + "config.json", "parakeet-v3/config.json", 221, "eaab520009b972fb278a2ecdadb80661031aac7d14cda8b23b6a89eefe1ddd1c"),
    Part(_EARS + "vocab.txt", "parakeet-v3/vocab.txt", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
    Part(_EARS + "nemo128.onnx", "parakeet-v3/nemo128.onnx", 138778, "52a876971ab68a567d3654ae5790234601146ca2808381204e00fdc5b99a3c07"),
    Part(_EARS + "decoder_joint-model.int8.onnx", "parakeet-v3/decoder_joint-model.int8.onnx", 23543873, "4a4a463225c6fb65618ce2d26b4a38e825a372a170b7dcbc1cd23a3e6d6dc5b0"),
    Part(_EARS + "encoder-model.int8.onnx", "parakeet-v3/encoder-model.int8.onnx", 636386400, "9aae7296cc0207f48dab8f983a8a359ec21cf7bdc224d0e70af1a817681cc441"),
]
SPEAKS = [
    Part("https://files.pythonhosted.org/packages/6f/f9/c20c25ecf201634ef757e17e387a972ec4375f72ace3029771d43565e790/ptts-0.10.2-cp39-abi3-win_amd64.whl",
         "hadley-0.10.2/ptts", 8608525, "ae7f26903b5486317483c5647694b48aa8fccbbd3d46638812cefc86ae23c2c4", "ptts/"),
    Part(HF + "gradium/phonon-voices/resolve/48cc4f312168a83651a71485b58640f09ad4bc36/voices/bXwrkHhURL1VFJdG.safetensors",
         "hadley-0.10.2/hadley.safetensors", 256136, "a879938aa9a2df0a8220bdadef88137929f71e887bd91e7db205bd5fa11661d2"),
    Part(_HER + "config.json", "hadley-0.10.2/model/config.json", 4634, "b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85"),
    Part(_HER + "tokenizer.json", "hadley-0.10.2/model/tokenizer.json", 277967, "691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936"),
    Part(_HER + "tokenizer.model", "hadley-0.10.2/model/tokenizer.model", 65045, "82e4572006d64d483317074c22c368e87779640b6f3a9dcd07b7caae32b030ce"),
    # Last, because she counts as there once this is
    Part(_HER + "model.q8.gguf", "hadley-0.10.2/model/model.q8.gguf", 64512352, "a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae"),
]


class Trouble(Exception):
    """Said to the person as it is."""


def missing(parts: list[Part]) -> list[Part]:
    return [p for p in parts if not (MODELS / p.path).exists()]


def get(parts: list[Part], told: Callable[[int, int], None] = lambda done, whole: None, over: threading.Event | None = None) -> None:
    """Gets what isn't there yet. `told` hears how many bytes of how many have arrived."""
    wanted = missing(parts)
    if not wanted:
        return
    MODELS.mkdir(parents=True, exist_ok=True)
    whole, done = sum(p.size for p in wanted), 0
    here = sum(_part(p).stat().st_size for p in wanted if _part(p).exists())
    if shutil.disk_usage(MODELS).free < (whole - here) * 1.3 + 2e8:
        raise Trouble(f"There isn't enough room on the disk: {whole / 1e6 + 200:.0f} MB are needed.")
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, connect=15)) as web:
        for p in wanted:
            _get(web, p, lambda n, before=done: told(before + n, whole), over)
            done += p.size


def _part(p: Part) -> Path:
    return MODELS / (p.path + ".part")


def _get(web: httpx.Client, p: Part, told: Callable[[int], None], over: threading.Event | None) -> None:
    half = _part(p)
    half.parent.mkdir(parents=True, exist_ok=True)
    idle = again = 0
    while True:
        have = half.stat().st_size if half.exists() else 0
        if have < p.size:
            try:
                _more(web, p, half, have, told, over)
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                now = half.stat().st_size if half.exists() else 0
                idle = 0 if now > have else idle + 1
                if idle >= TRIES or isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403, 404, 407, 410, 451):
                    raise Trouble(_why(e)) from e
                time.sleep(REST * idle)
                continue
        if half.stat().st_size == p.size and _sha(half) == p.sha:
            break
        half.unlink()  # not what was asked for, such as the sign-in page of a hotel's network
        again += 1
        if again > 1:
            raise Trouble("What arrived wasn't the right file. The network may be changing downloads.")
    target = MODELS / p.path
    if not p.inside:
        os.replace(half, target)
        return
    fresh = target.with_name(target.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    with zipfile.ZipFile(half) as z:
        for name in z.namelist():
            if name.startswith(p.inside) and not name.endswith("/") and ".." not in name:
                to = fresh / name[len(p.inside):]
                to.parent.mkdir(parents=True, exist_ok=True)
                to.write_bytes(z.read(name))
    os.replace(fresh, target)
    half.unlink()


def _more(web: httpx.Client, p: Part, half: Path, have: int, told: Callable[[int], None], over: threading.Event | None) -> None:
    # Unpacked on the way, a file would have another length than the one it continues at
    with web.stream("GET", p.url, headers={"Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})}) as r:
        r.raise_for_status()
        if have and r.status_code != 206:
            have = 0  # it starts from the beginning whatever is asked
        with open(half, "ab" if have else "wb") as f:
            for block in r.iter_bytes(1 << 18):
                if over and over.is_set():
                    raise Trouble("Stopped.")
                f.write(block)
                have += len(block)
                told(min(have, p.size))
                if have > p.size:
                    return


def _sha(file: Path) -> str:
    with open(file, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _why(e: Exception) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        return f"The download was refused ({e.response.status_code})."
    return "The connection to the download broke off." if isinstance(e, (httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError)) else "The download can't be reached. Is there internet?"
