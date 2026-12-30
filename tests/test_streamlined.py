"""From setup to finishing: as few steps for the person as possible."""
import json
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flugs import connect, shortcuts
from flugs.agent import AS_ADMIN, IDLE, Agent
from flugs.config import Settings
from flugs.ui import SettingsDialog
from flugs.uia import Element
from tests.test_window import ui  # noqa: F401


@pytest.mark.parametrize("typed, first", [
    ("10.0.0.5:8000", "http://10.0.0.5:8000/v1"), (" http://10.0.0.5:8000/ ", "http://10.0.0.5:8000/v1"),
    ("http://h:8000/v1/chat/completions", "http://h:8000/v1"), ("http://h:8000/v1/models", "http://h:8000/v1"),
    ("https://ai.library/api", "https://ai.library/api"), ("http://h:3000/api/chat/completions", "http://h:3000/api"),
    ("http://h:8000/docs", "http://h:8000/v1")])
def test_any_way_of_writing_the_address_works(typed, first):
    assert connect.candidates(typed)[0] == first


def test_the_usual_ports_are_tried_only_when_none_is_given():
    assert "http://10.0.0.5:8000/v1" in connect.candidates("10.0.0.5")
    assert all(":9000" in c for c in connect.candidates("10.0.0.5:9000"))
    for bad in ("", "hello there", "ftp://x", "http://h:99999"):
        assert connect.candidates(bad) == []


@pytest.fixture
def server():
    what = {"path": "/v1/models", "names": ["bge-m3", "moonshotai/Kimi-K3.1-Pro"], "status": 200, "html": False, "keys": []}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            what["keys"].append(self.headers.get("Authorization"))
            ok = self.path == what["path"]
            body = b"<html>chat</html>" if what["html"] else json.dumps({"data": [{"id": n} for n in what["names"]]} if ok else {"detail": "x"}).encode()
            self.send_response(what["status"] if ok or what["html"] else 404)
            self.send_header("Content-Type", "text/html" if what["html"] else "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    what["at"] = f"127.0.0.1:{s.server_port}"
    yield what
    s.shutdown()
    s.server_close()


def test_finding_a_server_and_saying_what_is_wrong(server):
    assert connect.find(server["at"]) == (f"http://{server['at']}/v1", server["names"])
    server["path"] = "/api/models"
    assert connect.find(server["at"], "k")[0] == f"http://{server['at']}/api" and server["keys"][-1] == "Bearer k"
    for change, words in (({"status": 401}, "access key"), ({"status": 200, "names": []}, "no model"), ({"html": True}, "web page")):
        server.update(change)
        with pytest.raises(connect.NotFound, match=words):
            connect.find(server["at"])
    with pytest.raises(connect.NotFound, match="Nothing answers"):
        connect.find("127.0.0.1:1")


def test_choosing_and_naming_models():
    names = ["bge-m3", "qwen", "deepseek-ai/DeepSeek-V4.1-Flash-1214"]
    assert connect.choose(names, "x") == names[2] and connect.choose(names, "qwen") == "qwen"
    assert connect.choose(["my-model"], "x") == "my-model"
    known = [{"model": names[2]}, {"model": "moonshotai/Kimi-K3.1-Pro"}]
    assert connect.named("use Kimi", known) is known[1] and connect.named("Switch to DeepSeek please.", known) is known[0]
    for other in ("use Chrome", "switch to Excel", "use Kimi to write a poem", "open Kimi"):
        assert connect.named(other, known) is None


def wait_for(app, what, seconds=6):
    until = time.monotonic() + seconds
    while not what() and time.monotonic() < until:
        app.processEvents()
        time.sleep(0.01)
    assert what()


def test_an_address_is_all_that_setup_needs(ui, server, own_setup):  # noqa: F811
    from PySide6.QtWidgets import QApplication
    ui.settings.server_url = ""
    dialog = SettingsDialog(ui.settings)
    assert dialog.save.text() == "Connect" and dialog.rest.isHidden()
    dialog.url.setText(server["at"])
    dialog.key.setText("secret")
    dialog._done()
    wait_for(QApplication.instance(), lambda: dialog.result.text() != "Connecting…" or ui.settings.server_url)
    s = ui.settings
    assert (s.server_url, s.model) == (f"http://{server['at']}/v1", "moonshotai/Kimi-K3.1-Pro")
    assert s.extra_body == {"reasoning_effort": "low"} and own_setup == {s.server_url: "secret"}
    assert shortcuts.starts_with_windows() is False and len(s.servers) == 1


def test_a_wrong_address_can_still_be_saved(ui):  # noqa: F811
    from PySide6.QtWidgets import QApplication
    dialog = SettingsDialog(ui.settings)
    dialog.url.setText("127.0.0.1:2")
    dialog._done()
    wait_for(QApplication.instance(), lambda: not dialog.anyway.isHidden(), 12)
    assert "Nothing answers" in dialog.result.text() and ui.settings.server_url == "http://127.0.0.1:1/v1"


def test_an_outside_address_needs_a_second_yes(ui):  # noqa: F811
    dialog = SettingsDialog(ui.settings)
    dialog._show_result("https://api.example.com/v1\ndeepseek-flash", ["deepseek-flash"], "outside")
    assert "outside your own network" in dialog.result.text() and not dialog.anyway.isHidden()
    assert ui.settings.server_url == "http://127.0.0.1:1/v1"


def test_going_back_to_a_model_brings_its_settings_back(ui):  # noqa: F811
    s = ui.settings
    s.model, s.click_shift = "deepseek-ai/DeepSeek-V4.1", [0.0, -12.0]
    s.note_server(tuned=True)
    s.server_url, s.model, s.extra_body, s.click_shift = "http://10.0.0.6/v1", "Kimi-K3.1", {"reasoning_effort": "low"}, [0.0, 0.0]
    s.note_server()
    ui._submit("use DeepSeek")
    assert s.server_url == "http://127.0.0.1:1/v1" and s.click_shift == [0.0, -12.0] and "thinking" in str(s.extra_body)
    assert not [x for x in ui.log_ if x[0] == "submit"] and s.profile()["tuned"]
    ui._submit("use Kimi")
    assert s.server_url == "http://10.0.0.6/v1" and s.extra_body == {"reasoning_effort": "low"} and not s.profile()["tuned"]


def test_tuning_waits_until_nobody_needs_it_and_keeps_what_it_finds(ui, monkeypatch):  # noqa: F811
    from flugs import ui as module
    runs = []

    def run(s, key, say, halt):
        runs.append(halt())
        s.click_shift = [0.0, -9.0]
        return True
    monkeypatch.setattr(module.check, "run", run)
    from PySide6.QtWidgets import QApplication
    ui._quiet = time.monotonic()
    ui._tune()
    assert not runs and not ui._tuning
    ui._quiet -= 60
    ui.agent.state = "working"
    ui._tune()
    assert not runs
    ui.agent.state, ui._quiet = IDLE, time.monotonic() - 60
    ui._tune()
    wait_for(QApplication.instance(), lambda: not ui._tuning)
    assert ui.settings.click_shift == [0.0, -9.0] and ui.settings.profile()["tuned"]
    ui._quiet -= 60
    ui._tune()
    assert len(runs) == 1  # once is enough


def test_old_settings_lose_the_low_limit(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"max_steps": 60, "server_url": "http://h/v1"}), "utf-8")
    assert Settings.load(path).max_steps == 400
    path.write_text(json.dumps({"max_steps": 25}), "utf-8")
    assert Settings.load(path).max_steps == 25


def test_the_request_survives_a_restart_as_administrator(ui, monkeypatch):  # noqa: F811
    from flugs import ui as module
    monkeypatch.setattr(ui, "close", lambda: None)
    asked = []
    monkeypatch.setattr(module.win32, "run_as_admin", lambda *a: asked.append(a) or True)
    ui._submit("open PowerShell as administrator and go to C:\\logs")
    ui._submit(AS_ADMIN)
    assert asked and module.RESUME.exists()
    monkeypatch.setattr(module.win32, "is_admin", lambda: True)
    ui._carry_on()
    assert ui.log_[-1][0] == "submit" and ui.log_[-1][1].startswith("open PowerShell as administrator") and not module.RESUME.exists()
    n = len(ui.log_)
    module.RESUME.write_text(json.dumps({"text": "old", "at": time.time() - 999}))
    ui._carry_on()
    assert len(ui.log_) == n and not module.RESUME.exists()


def test_it_carries_on_once_the_password_has_been_typed(monkeypatch):
    said = []
    a = Agent(Settings(), lambda *e: said.append(e))
    secret, other = Element(1, "edit", "Password", (0, 0, 9, 9), password=True), Element(2, "document", "Inbox", (0, 0, 9, 9))
    now = {"focus": [other]}
    monkeypatch.setattr(a.inspector, "focused", lambda: now["focus"])
    monkeypatch.setattr("flugs.agent.win32.idle_seconds", lambda: 5.0)
    monkeypatch.setattr("flugs.agent.win32.is_own", lambda h: False)
    a.history = ["YOU (ask): Please type your password"]
    t = threading.Thread(target=a._after_secret, daemon=True)
    t.start()
    now["focus"] = [secret]
    time.sleep(0.6)
    now["focus"] = [other]  # clicked in and out again without typing
    time.sleep(1.4)
    assert not a._inbox
    now["focus"] = [secret]
    a.takeover.last_key = time.monotonic() + 0.3
    time.sleep(0.6)
    now["focus"] = [other]
    t.join(3)
    assert a._inbox and "password" in a._inbox[0] and ("typed", None) in said


def test_unused_objects_are_cleared_only_by_the_window_thread(ui):  # noqa: F811
    import gc
    assert not gc.isenabled() and ui.cleaner.isActive()
    ui.cleaner._clean()


def test_a_shortcut_in_the_start_menu(tmp_path):
    from comtypes import CoInitialize  # Qt does this in the app
    CoInitialize()
    shortcuts.set_up("C:\\Windows\\System32\\notepad.exe", True, tmp_path)
    assert shortcuts.link(tmp_path).exists() and shortcuts.starts_with_windows(tmp_path)
    shortcuts.set_up("C:\\Windows\\System32\\notepad.exe", False, tmp_path)
    assert shortcuts.link(tmp_path).exists() and not shortcuts.starts_with_windows(tmp_path)


def test_speech_keeps_knowing_the_buttons_after_a_task_used_them():
    from types import SimpleNamespace as Thing
    a = Agent(Settings(), lambda *e: None)
    a._last_seen, a._ahead = [Thing(name="Send", password=False), Thing(name="hunter2", password=True)], None
    assert "Send" in a.names() and "hunter2" not in a.names()


def test_the_names_reach_the_speech_model_in_the_running_app(capfd):
    """They once didn't: the list failed to build, on a side thread where nobody saw it."""
    from flugs import voice
    got = []

    class Model:
        def expect(self, names): got.append(names)
    a, v = Agent(Settings(), lambda *e: None), voice.Voice(lambda *e: None)
    a.index._apps = {"Knack Chat": "x"}
    v.names, v._transcriber = lambda: a.names(), Model()
    v._expect()
    assert got and "Flugs" in got[0] and "Knack Chat" in got[0]
    v.names = lambda: a.nothing_like_that()
    v._beside.submit(v._expect).add_done_callback(voice._complain)
    v._beside.shutdown(wait=True)
    assert "nothing_like_that" in capfd.readouterr().err


def test_nothing_is_cleared_away_while_someone_speaks(ui, monkeypatch):  # noqa: F811
    from flugs import ui as module
    done = []
    monkeypatch.setattr(module.gc, "collect", lambda *a: done.append(a))
    monkeypatch.setattr(module.gc, "freeze", lambda: done.append("kept"))
    monkeypatch.setattr(module.gc, "get_count", lambda: (0, 0, 0))
    ui.cleaner._full -= 500
    for who, what in ((ui.talker, "saying"), (ui.agent, "talking")):
        setattr(who, what, True)
        ui.cleaner._clean()
        setattr(who, what, False)
    assert not done
    ui.cleaner._clean()
    ui.cleaner._full -= 500
    ui.cleaner._clean()
    assert done == [(), "kept", ()]


def test_settings_and_tuning_leave_each_others_changes_alone(ui):  # noqa: F811
    import copy
    s, slow, quick = ui.settings, {"thinking": True}, {"thinking": False}
    s.extra_body = slow
    s.note_server()
    dialog = SettingsDialog(s)
    ui._untuned, found = copy.deepcopy(s), copy.deepcopy(s)
    found.extra_body = quick
    ui._keep_tuning((found, True, []))
    dialog.notify.setChecked(False)
    dialog._save()
    assert s.extra_body == quick and s.notify is False  # tuned while Settings was open
    ui._untuned, found = copy.deepcopy(s), copy.deepcopy(s)
    found.click_shift = [0.0, 5.0]
    dialog = SettingsDialog(s)
    dialog.think.setChecked(False)
    dialog._save()
    ui._keep_tuning((found, True, []))
    assert s.think_when_stuck is False and s.click_shift == [0.0, 5.0]  # changed while it was being tuned


def test_settings_say_why_another_voice_answers(ui, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QLabel
    monkeypatch.setattr(type(ui.talker.hadley), "why_not", property(lambda self: "this PC is short of memory"))
    ui._settings()
    dialog = ui._windows[SettingsDialog]
    assert any("because this PC is short of memory" in x.text() for x in dialog.findChildren(QLabel))
    dialog.close()
