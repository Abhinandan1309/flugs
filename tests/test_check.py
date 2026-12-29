"""The server check, against a stand-in server that thinks unless told not to and aims too low."""
import base64
import io
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
from PIL import Image

from flugs import check
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import Observation
from flugs.screen import Motion


class Server(BaseHTTPRequestHandler):
    down, sees, short_works, pixels = 50, True, True, False

    def log_message(self, *a): ...

    def _send(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(json.dumps({"data": [{"id": "library-model"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        content, out = body["messages"][-1]["content"], []
        if body.get("chat_template_kwargs") != {"enable_thinking": False}:
            out.append({"reasoning_content": "let me think"})
        if isinstance(content, str):
            item = re.search(r"press Item (\d+)", content)
            reply = {"do": "click", "id": int(item[1]) if item else 90}
        elif self.sees:
            data = base64.b64decode(content[1]["image_url"]["url"].split(",")[1])
            image = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)
            ys, xs = np.nonzero((image[..., 0] > 170) & (image[..., 1] < 90))
            reply = {"do": "click", "x": round(xs.mean() * 1000 / image.shape[1]),
                     "y": round(ys.mean() * 1000 / image.shape[0]) + self.down}
            if self.pixels:  # whatever it is asked for
                reply |= {"x": round(xs.mean()), "y": round(ys.mean())}
        else:
            reply = {"do": "done", "text": "I can't see"}
        text = json.dumps(reply)
        if "id" in reply and self.short_works and "\nclick 12 " in body["messages"][0]["content"]:
            text = f"click {reply['id']}"
        elif "id" in reply and "\nclick 12 " in body["messages"][0]["content"]:
            text = "click the button"
        else:
            time.sleep(0.1)
        out.append({"content": text})
        self._send(b"".join(b"data: " + json.dumps({"choices": [{"delta": d}]}).encode() + b"\n\n" for d in out)
                   + b"data: [DONE]\n\n", "text/event-stream")


@pytest.fixture
def address():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_finds_the_setting_that_stops_thinking_and_corrects_the_aim(address):
    s = Settings(server_url=address)
    assert check.run(s, "", say=lambda *_: None, sizes=[(1366, 768), (1920, 1080)])
    assert s.model == "library-model"
    assert s.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert not s.short_actions  # both forms are read well here, so the one that leaves no doubt is used
    assert set(s.aims) == {"1366x768", "1920x1080"} and s.click_shift == [0.0, 0.0] and not s.window_only
    for found in s.aims.values():
        assert abs(found["x"][0] - 1) < 0.02 and abs(500 * found["y"][0] + found["y"][1] - 450) < 6


def test_notices_a_model_that_answers_in_pixels(address, monkeypatch):
    monkeypatch.setattr(Server, "pixels", True)
    s, said = Settings(server_url=address), []
    assert check.run(s, "", say=said.append)
    assert s.pixel_points and all(abs(v["x"][0] - 1) < 0.02 and abs(v["y"][0] - 1) < 0.02 for v in s.aims.values()), said
    assert any("better in pixels" in line for line in said) and not any("too uneven" in line for line in said)


def test_says_so_when_the_model_cannot_see(address, monkeypatch):
    monkeypatch.setattr(Server, "sees", False)
    said = []
    assert not check.run(Settings(server_url=address), "", say=said.append)
    assert any("image input" in line for line in said)


def test_the_correction_moves_clicks_by_picture_only():
    agent = Agent(Settings(), lambda *_: None)
    from flugs.uia import Element
    obs = Observation(None, [], [Element(1, "button", "Save", (10, 20, 90, 60))], (0, 0), (1000, 1000))
    agent.executor.shift = (0.0, -50.0)
    assert agent.executor._point({"x": 500, "y": 550}, obs) == (500, 500)
    assert agent.executor._point({"x": 500, "y": 20}, obs) == (500, 0)
    assert agent.executor._point({"id": 1}, obs) == (50, 40)


def test_a_playing_video_is_ignored_but_a_new_dialog_is_not():
    motion, rng = Motion(), np.random.default_rng(0)
    screen = np.zeros((384, 683), np.uint8)

    def frame():
        screen[100:200, 100:300] = rng.integers(0, 255, (100, 200))
        return screen.copy()

    seen = [motion.changed(frame()) for _ in range(60)]
    assert all(seen[:5]) and not any(seen[30:])
    screen[250:330, 400:600] = 200
    assert motion.changed(frame())


def test_keeps_json_when_the_model_gets_short_commands_wrong(address, monkeypatch):
    monkeypatch.setattr(Server, "short_works", False)
    s = Settings(server_url=address)
    assert check.run(s, "", say=lambda *_: None) and not s.short_actions


@pytest.mark.parametrize("down", [0, 14, -14])
def test_small_dots_are_counted_with_the_usual_error_put_right(address, monkeypatch, down):
    monkeypatch.setattr(Server, "down", down)
    said = []
    assert check.run(Settings(server_url=address), "", say=said.append)
    assert any("it hits 8 of 8 small dots" in line for line in said), said


def test_it_says_whether_thoughts_were_seen(address):
    said = []
    assert check.run(Settings(server_url=address), "", say=said.append)
    assert not any("no thoughts were seen" in line for line in said)
