"""The speech models are fetched whole, exact, and without starting again after a break."""
import hashlib
import http.server
import io
import threading
import time
import zipfile

import pytest

from flugs import fetch, voice
from tests.test_window import ui  # noqa: F401

BIG = bytes(range(256)) * 8000  # 2 MB


@pytest.fixture
def shop(monkeypatch, tmp_path):
    """A server that does as it's told: `ways` holds what goes wrong, one for each request."""
    class Shop(http.server.BaseHTTPRequestHandler):
        files, ways, asked = {}, [], []

        def do_GET(self):
            at = int(self.headers.get("Range", "bytes=0-")[6:-1])
            Shop.asked.append((self.path, at))
            way, data = Shop.ways.pop(0) if Shop.ways else "", Shop.files.get(self.path)
            if way.isdigit() or data is None:
                self.send_response(int(way or 404))
                self.end_headers()
                return
            if way == "sign in first":
                data, at = b"<html>Welcome to the hotel</html>", 0
            at = 0 if way == "from the beginning" else at
            self.send_response(206 if at else 200)
            self.send_header("Content-Length", str(len(data) - at))
            self.end_headers()
            rest = data[at:]
            self.wfile.write(rest[:len(rest) // 2] if way == "breaks" else b"" if way == "nothing" else rest)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(fetch, "MODELS", tmp_path / "models")
    monkeypatch.setattr(fetch, "REST", 0.0)
    Shop.put = lambda name, data, path="", inside="": (Shop.files.update({f"/{name}": data}), fetch.Part(
        f"http://127.0.0.1:{server.server_port}/{name}", path or f"m/{name}", len(data), hashlib.sha256(data).hexdigest(), inside))[1]
    yield Shop
    server.shutdown()


def test_it_arrives_whole_and_is_not_fetched_twice(shop):
    parts, heard = [shop.put("a", BIG), shop.put("b", b"small")], []
    fetch.get(parts, lambda done, whole: heard.append((done, whole)))
    assert (fetch.MODELS / "m/a").read_bytes() == BIG and not fetch.missing(parts) and not list(fetch.MODELS.rglob("*.part"))
    assert heard == sorted(heard) and heard[-1] == (len(BIG) + 5, len(BIG) + 5)
    fetch.get(parts)
    assert len(shop.asked) == 2


def test_after_a_break_it_goes_on_where_it_was(shop):
    shop.ways[:] = ["breaks", "breaks", "nothing", "503"]
    fetch.get([shop.put("a", BIG)])
    assert (fetch.MODELS / "m/a").read_bytes() == BIG
    assert [at > 0 for _, at in shop.asked] == [False, True, True, True, True]


def test_what_has_arrived_is_kept_for_the_next_time(shop):
    part = shop.put("a", BIG)
    shop.ways[:] = ["breaks"] + ["nothing"] * fetch.TRIES
    with pytest.raises(fetch.Trouble):
        fetch.get([part])
    assert fetch.missing([part]) and (fetch.MODELS / "m/a.part").stat().st_size > len(BIG) // 3
    fetch.get([part])
    assert shop.asked[-1][1] > 0 and (fetch.MODELS / "m/a").read_bytes() == BIG


def test_a_server_that_starts_again_is_no_trouble(shop):
    shop.ways[:] = ["breaks", "from the beginning"]
    fetch.get([shop.put("a", BIG)])
    assert (fetch.MODELS / "m/a").read_bytes() == BIG


@pytest.mark.parametrize("ways, said", [(["404"], "refused (404)"), (["407"], "refused (407)"), (["sign in first"] * 20, "right file"), (["nothing"] * 20, "broke off")])
def test_what_is_wrong_is_never_taken_for_the_model(shop, ways, said):
    part = shop.put("a", BIG)
    shop.ways[:] = list(ways)
    with pytest.raises(fetch.Trouble) as e:
        fetch.get([part])
    assert said in str(e.value) and fetch.missing([part]) and len(shop.asked) < 15


def test_another_file_of_the_same_length_is_refused(shop):
    part = shop.put("a", BIG)
    shop.files["/a"] = b"x" * len(BIG)
    with pytest.raises(fetch.Trouble, match="right file"):
        fetch.get([part])
    assert fetch.missing([part]) and not (fetch.MODELS / "m/a.part").exists()


def test_a_package_is_unpacked_whole_and_stays_in_its_folder(shop):
    box = io.BytesIO()
    with zipfile.ZipFile(box, "w") as z:
        for name in ("p/__init__.py", "p/deep/x.pyd", "other/no.py", "p/../../../out.txt"):
            z.writestr(name, name)
    fetch.get([shop.put("w", box.getvalue(), "her/p", "p/")])
    assert sorted(x.name for x in fetch.MODELS.rglob("*") if x.is_file()) == ["__init__.py", "x.pyd"]


def test_no_room_and_no_internet_are_said_plainly(shop, monkeypatch):
    part = shop.put("a", BIG)
    with pytest.raises(fetch.Trouble, match="internet"):
        fetch.get([part._replace(url="http://127.0.0.1:9/a")])
    monkeypatch.setattr(fetch.shutil, "disk_usage", lambda _: type("D", (), {"free": 1000}))
    with pytest.raises(fetch.Trouble, match="room"):
        fetch.get([part])


def test_the_list_has_all_that_listening_needs():
    assert {p.path for p in fetch.LISTENS} == {f"parakeet-v3/{f}" for f in voice.MODEL_FILES}
    assert fetch.SPEAKS[-1].path.endswith("model.q8.gguf") and fetch.ITSELF is True
    assert all(p.url.startswith("https://") and len(p.sha) == 64 for p in fetch.LISTENS + fetch.SPEAKS)


def until(app, true, seconds=5):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while time.monotonic() < end and not true():
        QApplication.processEvents()
        time.sleep(0.01)
    assert true()


def test_one_press_is_enough_where_it_fetches_by_itself(ui, monkeypatch):  # noqa: F811
    started, go = [], threading.Event()
    monkeypatch.setattr(fetch, "ITSELF", True)
    monkeypatch.setattr(voice, "model_ready", lambda *_: False)
    monkeypatch.setattr(ui.voice, "start", lambda: started.append(1))
    monkeypatch.setattr(voice, "download_model", lambda told: (told(300_000_000, 660_000_000), go.wait(5)))
    ui._toggle_mic()
    until(ui, lambda: "300 of 660 MB" in ui.message.text())
    ui._toggle_mic()  # pressed again, it doesn't start a second one
    ui._tell("Something else that matters.")
    ui._on_voice("downloading", "Getting the speech model: 400 of 660 MB")
    assert ui.message.text() == "Something else that matters."
    go.set()
    until(ui, lambda: started == [1])
    assert ui._download == ""


def test_a_failed_download_says_why_and_can_go_on(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fetch, "ITSELF", True)
    monkeypatch.setattr(voice, "model_ready", lambda *_: False)
    def fail(told):  # noqa: E306
        raise fetch.Trouble("The download can't be reached. Is there internet?")
    monkeypatch.setattr(voice, "download_model", fail)
    ui._toggle_mic()
    until(ui, lambda: "Is there internet?" in ui.message.text())
    assert "Press Mic" in ui.message.text() and ui._download == ""


@pytest.mark.parametrize("itself, speak, name, asked", [(True, "voice", "hadley", 1), (False, "voice", "hadley", 0), (True, "never", "hadley", 0), (True, "voice", "windows", 0)])
def test_hadley_is_only_fetched_where_she_is_wanted(ui, monkeypatch, itself, speak, name, asked):  # noqa: F811
    got = []
    monkeypatch.setattr(fetch, "ITSELF", itself)
    monkeypatch.setattr(fetch, "missing", lambda parts: list(parts))
    monkeypatch.setattr(fetch, "get", lambda parts, told: got.append(parts))
    ui.settings.speak, ui.settings.voice_name = speak, name
    ui._on_voice("listening", "")
    ui._on_voice("listening", "")
    time.sleep(0.1)
    assert got == [fetch.SPEAKS] * asked
