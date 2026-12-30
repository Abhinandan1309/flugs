"""Models on the internet, used with an API key. The services here are made up, but answer the way the real ones say they do."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flugs import check, connect, models
from flugs.brain import Brain, BrainError
from flugs.config import Settings
from flugs.ui import SettingsDialog
from tests.test_streamlined import wait_for
from tests.test_window import ui  # noqa: F401

DEEP, ROUTER = connect.SERVICES


class Online:
    """Like DeepSeek, which lists its models only for a good key, or like OpenRouter, which lists them for anyone."""

    def __init__(self, like: connect.Service) -> None:
        self.router, self.asked, self.keys = like is ROUTER, [], []
        me = self

        class H(BaseHTTPRequestHandler):
            def reply(self, code: int, what: dict) -> None:
                body = json.dumps(what).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def refused(self) -> bool:
                me.keys.append(key := self.headers.get("Authorization"))
                if key not in ("Bearer good", "Bearer poor"):
                    self.reply(401, {"error": {"message": "Authentication Fails", "type": "authentication_error", "code": 401 if me.router else "authentication_error"}})
                return key not in ("Bearer good", "Bearer poor")

            def do_GET(self):
                if not me.router and self.refused():
                    return
                self.reply(200, {"object": "list", "data": [
                    {"id": "deepseek-v4-pro", "input_modalities": ["text"]}, {"id": "deepseek-flash", "input_modalities": ["text", "image"]}] if not me.router else [
                    {"id": "deepseek/deepseek-chat", "architecture": {"input_modalities": ["text"]}},
                    {"id": "moonshotai/kimi-k3.2-flash", "architecture": {"input_modalities": ["text", "image"]}},
                    {"id": "deepseek/deepseek-v4.1-flash-1214", "architecture": {"input_modalities": ["text", "image"]}}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.refused():
                    return
                me.asked.append(body)
                if self.headers["Authorization"] == "Bearer poor":
                    return self.reply(402, {"error": {"message": "Insufficient Balance", "code": 402}})
                if not body.get("stream"):
                    return self.reply(200, {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]})
                quiet = body.get("reasoning") == {"effort": "none"} if me.router else body.get("thinking") == {"type": "disabled"}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if me.router:
                    self.wfile.write(b": OPENROUTER PROCESSING\n\n")
                for delta in ([] if quiet else [{"reasoning" if me.router else "reasoning_content": "Hmm."}]) + [{"content": '{"do":"click","id":90}\n'}]:
                    self.wfile.write(f"data: {json.dumps({'choices': [{'delta': delta, 'finish_reason': None}]})}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *a):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.service = connect.Service(like.name, f"http://127.0.0.1:{self.server.server_port}{'/api' if self.router else ''}/v1", like.model, like.keys, like.quick)


@pytest.fixture
def services(monkeypatch):
    both = [Online(DEEP), Online(ROUTER)]
    monkeypatch.setattr(connect, "ONLINE", True)
    monkeypatch.setattr(connect, "SERVICES", tuple(b.service for b in both))
    yield both
    for b in both:
        b.server.shutdown()
        b.server.server_close()


def settle(dialog, ui):  # noqa: F811
    from PySide6.QtWidgets import QApplication
    wait_for(QApplication.instance(), lambda: dialog.save.isEnabled(), 10)


@pytest.mark.parametrize("which", [0, 1])
def test_a_key_is_all_that_a_service_needs(ui, services, own_setup, which):  # noqa: F811
    ui.settings.server_url, one = "", services[which]
    dialog = SettingsDialog(ui.settings, shortcut="Ctrl+Alt+Space")
    dialog.source.setCurrentIndex(which)
    assert not dialog.form.isRowVisible(dialog.url) and one.service.name in dialog.privacy.text() and not dialog.key_page.isHidden()
    dialog.key.setText("  Bearer good ")
    dialog._done()
    settle(dialog, ui)
    s = ui.settings
    assert (s.server_url, s.model) == (one.service.url, one.service.model) and own_setup == {s.server_url: "good"}
    assert s.extra_body == one.service.quick(s.model) and s.read_ahead is False and s.send_images
    assert dialog.pages.currentWidget() is dialog.last


def test_what_is_wrong_with_a_key_is_said_before_anything_is_saved(ui, services, own_setup):  # noqa: F811
    ui.settings.server_url = ""
    dialog = SettingsDialog(ui.settings)
    for which in (0, 1):
        dialog.source.setCurrentIndex(which)
        dialog.key.clear()
        dialog._done()
        assert "needs an API key" in dialog.result.text()
        for key, words in (("bad", "key"), ("poor", "no credit")):
            dialog.key.setText(key)
            dialog._done()
            settle(dialog, ui)
            assert words in dialog.result.text() and not ui.settings.server_url and not own_setup


def test_their_own_server_is_still_a_choice(ui, services):  # noqa: F811
    ui.settings.server_url = ""
    dialog = SettingsDialog(ui.settings)
    dialog.source.setCurrentIndex(2)
    assert dialog.form.isRowVisible(dialog.url) and dialog.privacy.isHidden() and dialog.url.text() == ""
    ui.settings.server_url = "http://10.0.0.5:8000/v1"
    dialog = SettingsDialog(ui.settings)
    assert not dialog.form.isRowVisible(dialog.source) and dialog.privacy.isHidden()
    dialog._change_server()
    assert dialog.form.isRowVisible(dialog.source) and dialog.source.currentData() == "" and dialog.url.text() == "http://10.0.0.5:8000/v1"


def test_a_key_goes_to_no_other_address(ui, services, own_setup):  # noqa: F811
    own_setup[services[0].service.url] = "good"
    dialog = SettingsDialog(ui.settings)
    dialog._change_server()
    dialog.source.setCurrentIndex(1)
    dialog._done()
    assert "needs an API key" in dialog.result.text() and not services[1].keys


def test_without_the_choice_nothing_of_it_shows(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(connect, "ONLINE", False)
    dialog = SettingsDialog(ui.settings)
    dialog._change_server()
    assert dialog.source.parent() is None and dialog.privacy.parent() is None
    assert dialog.form.isRowVisible(dialog.url)


@pytest.mark.parametrize("which", [0, 1])
def test_it_answers_without_thinking_and_can_think(services, which):
    one = services[which]
    s = Settings(server_url=one.service.url, model=one.service.model, extra_body=one.service.quick(one.service.model))
    brain, lines = Brain(s, "good"), []
    assert [k for k, _ in brain.pieces([{"role": "user", "content": "x"}])] == ["text"]
    assert [k for k, _ in brain.pieces([{"role": "user", "content": "x"}], careful=True)] == ["thinking", "text"]
    one.asked.clear()
    assert check.pick_quickest(brain, s, lines.append) and len(one.asked) == 2  # each one costs them money
    assert s.extra_body == one.service.quick(one.service.model)
    brain.close()


def test_no_credit_later_on_is_said_plainly(services):
    s = Settings(server_url=services[0].service.url, model="deepseek-flash", extra_body=models.DEEPSEEK_API_OFF)
    brain = Brain(s, "poor")
    with pytest.raises(BrainError, match="no credit left"):
        list(brain.pieces([{"role": "user", "content": "x"}]))
    assert len(services[0].asked) == 1
    brain.close()


def test_only_models_that_see_are_offered(services):
    assert connect.find(services[0].service.url, "good")[1] == ["deepseek-flash"]
    assert connect.find(services[1].service.url, "good")[1] == ["moonshotai/kimi-k3.2-flash", "deepseek/deepseek-v4.1-flash-1214"]
    assert connect.options_for({}, "moonshotai/kimi-k3.2-flash", services[1].service.url) == models.ROUTER_LOW  # it can't stop altogether


def test_the_real_addresses():
    for s in (DEEP, ROUTER):
        assert s.url.startswith("https://") and s.keys.startswith("https://") and connect.candidates(s.url) == [s.url]
        assert connect.service(s.url) is s and connect.service(s.url.replace(".", "x", 1)) is None
    assert connect.service("") is None and connect.service("http://10.0.0.5:8000/v1") is None
