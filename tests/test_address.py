"""Computers and user names said aloud: “remote connect to 10.24.118.7, username priya underscore k”."""
import numpy as np
import pytest

from flugs import address, safety, voice, who
from flugs.uia import Element
from flugs.win32 import Window

SAVED = [("10.24.118.7", "corp\\priya_k"), ("172.16.0.9", ""), ("BUILD-PC", "admin")]


@pytest.mark.parametrize("heard, typed", [
    ("Remote desktop to172.16.0.9, user corp backslash Vikram.", "Remote desktop to 172.16.0.9, user corp\\vikram."),
    ("username is Priya underscore K.", "username is priya_k."), ("Username is m.patel at Contoso.com", "Username is m.patel@contoso.com"),
    ("the login is test dash user", "the login is test-user"),
    ("Meet me at the station at 5", "Meet me at the station at 5"), ("Add a dash after the title", "Add a dash after the title"),
    ("I work at Contoso", "I work at Contoso"), ("Open test_Report", "Open test_report")])
def test_written_as_it_is_typed(heard, typed):
    assert address.written(heard) == typed


@pytest.mark.parametrize("text", ["Remote connect to 10.24", "connect to 10.24.118", "Connect to my neighbour's machine, the IP is 107", "the IP is", "ping 10.0.0.", "username is",
                                  "user corp backslash", "connect to 192 dot", "remote desktop to 172.16"])
def test_a_breath_in_the_middle_of_an_address(text):
    assert voice.breath(text) == 2


@pytest.mark.parametrize("text", ["Remote connect to 10.24.118.7", "scroll down", "set the price to 3.5", "install version 3.11.2", "connect to the printer", "delete row 12", "open Chrome",
                                  "put 24 in the box", "make it 10.5"])
def test_nobody_waits_longer_for_anything_else(text):
    assert not voice.unfinished(text)


@pytest.mark.parametrize("text, good, odd", [
    ("connect to 10.24.118.7 as x", ["10.24.118.7"], []), ("connect to 10.24.118", [], ["10.24.118"]), ("connect to 10.24.318.7", [], ["10.24.318.7"]),
    ("connect to 10.24.11.8.7", [], ["10.24.11.8.7"]), ("install version 3.11.2", [], []), ("set it to 3.5", [], []), ("the IP is 10.24", [], ["10.24"]), ("chapter 2.1.4 of the book", [], [])])
def test_whole_and_broken_addresses(text, good, odd):
    assert address.addresses(text) == (good, odd)


def test_what_the_model_is_told():
    said = " ".join(address.advice("remote connect to 10.24.118.7 username priya_k", True, SAVED))
    assert "10.24.118.7 is saved. Choose it" in said and "(user name corp\\priya_k)" in said
    said = " ".join(address.advice("remote connect to 10.24.180.7", True, SAVED))
    assert "ask which one is meant" in said and "10.24.118.7" in said
    assert "ask which" not in " ".join(address.advice("remote connect to 10.24.180.7", False, SAVED))  # typed, so it is what they mean
    assert "ask which" not in " ".join(address.advice("remote connect to 10.9.33.200", True, SAVED))
    assert "not a whole IP address" in " ".join(address.advice("connect to 10.24.118", True, SAVED))
    assert address.advice("open Excel and add 3.5 to row 4", True, SAVED) == []


def test_the_pause_before_connecting():
    win = Window(1, "Remote Desktop Connection", "#32770", 1, "mstsc.exe")
    button = Element(1, "button", "Connect", (0, 0, 80, 20))
    assert safety.check_click([button], win).kind == "connect"
    assert safety.check_submit(win, [Element(2, "combobox", "Computer:", (0, 0, 80, 20))]).kind == "connect"
    assert safety.check_click([Element(1, "button", "Show Options", (0, 0, 80, 20))], win) is None


def voices():
    r = np.random.default_rng(3)
    a, b = r.normal(size=512), r.normal(size=512)
    return tuple((v / np.linalg.norm(v)).astype(np.float32) for v in (a, b))


def test_a_remembered_voice(tmp_path):
    me, other = voices()
    file = tmp_path / "v.json"
    who.remember(me, 0.8, file)
    mine = who.remembered(file)
    assert float(mine[0] @ me) > 0.999 and mine[1] == 0.8
    speaking = {"now": other}
    near = voice.Closest(lambda a: speaking["now"], mine)
    sound = (np.sin(np.arange(3 * voice.RATE) * 0.06) * 0.2).astype(np.float32)
    words = voice.Heard([voice.Word(f" {w}", [w], [1.0], [t]) if False else (w, t) for w, t in (("send", 0.1), ("it", 0.8), ("to", 1.4), ("everyone", 2.0))], 3.0)
    near.begin()
    assert near.words(words, sound, True) == []  # the very first phrase, by somebody else
    speaking["now"] = me
    near.begin()
    assert len(near.words(words, sound, True)) == 4
    near.forget()
    assert near.print is not None  # silence for a while doesn't open it to others
    who.forget(file)
    assert who.remembered(file) is None
    file.write_text('{"voice": [1, 2], "clear": "x"}')
    assert who.remembered(file) is None


@pytest.mark.parametrize("text, joined", [("Press the backslash key twice.", "the\\key"), ("Replace every underscore with a space.", "every_with"), ("Rename it to budget underscore march", "budget_march")])
def test_a_sign_may_be_meant_itself(text, joined):
    assert address.written(text) == text
    assert joined in " ".join(address.advice(text, True, SAVED)) and not address.advice(text, False, SAVED)
