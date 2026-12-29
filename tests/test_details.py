"""The lines at the top of the activity list, which a person copies and sends on."""
from flugs import aim, details, win32
from flugs.agent import Agent
from flugs.config import Settings


def test_a_copied_list_explains_itself_and_gives_nothing_away(monkeypatch):
    monkeypatch.setattr(win32, "monitors", lambda: [win32.Monitor((0, 0, 1366, 768), (0, 0, 1366, 728), True), win32.Monitor((-1920, 0, 0, 1080), (-1920, 0, 0, 1040), False)])
    found = {"sent": [1680, 924], "x": [0.75, 0.0], "y": [1.0, 0.0], "off": 2.1, "proof": [110.0, 2.1], "on": 9e9, "tries": 1}
    s = Settings(server_url="http://secret.example:8000/v1", model="DeepSeek-V4.1_secret", aims={"1366x768": found}, memory="my secret", instructions="secret")
    agent = Agent(s, lambda *_: None)
    agent.takeover._saw(40, -3, "paused")
    told = "\n".join(details.lines(agent))
    assert "1366 x 768 at" in told and "1920 x 1080 at" in told and "DeepSeek" in told and "Windows build" in told
    assert "x 0.75 +0.0" in told and "picture sent 1680 x 924" in told and "1920 x 1080: not measured yet" in told
    assert "moved 40,-3: paused" in told
    assert "secret" not in told and "http" not in told and len(told.splitlines()) < 16
    assert aim.usable(found)
