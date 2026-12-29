"""Checks that need no model and never touch the mouse or keyboard."""
import json
import numpy as np
import pytest

from flugs import safety, screen, win32
from flugs.brain import ActionParser
from flugs.config import Settings, is_private_host
from flugs.executor import ActionFailed, validate
from flugs.uia import Element

R = (0, 0, 10, 10)
PLAIN = win32.Window(1, "Budget - Excel", "XLMAIN", 1, "excel.exe")
CHAT = win32.Window(2, "Priya | Microsoft Teams", "X", 2, "ms-teams.exe")
SHELL = win32.Window(3, "PowerShell", "X", 3, "windowsterminal.exe")
RUN = win32.Window(4, "Run", "#32770", 4, "explorer.exe")


def el(kind, name="", **kw):
    return Element(0, kind, name, R, **kw)


def parse(*chunks):
    p = ActionParser()
    return [a for c in chunks for a in p.feed(c)]


def test_action_is_ready_as_soon_as_its_brace_closes():
    p = ActionParser()
    assert list(p.feed('{"do":"click","id":')) == []
    assert list(p.feed("3}")) == [{"do": "click", "id": 3}]


def test_parser_survives_messy_output():
    text = 'Sure!\n```json\n{"do":"type","text":"a } \\" { b"}\n{bad}\n{"do":"look"}\n```'
    want = [{"do": "type", "text": 'a } " { b'}, {"do": "look"}]
    assert parse(text) == want
    assert parse(*text) == want  # one character at a time


def test_thinking_is_never_acted_on():
    text = '<think>maybe {"do":"click","id":9} {</think>{"do":"look"}'
    assert parse(text) == parse(*text) == [{"do": "look"}]


def test_cut_off_action_is_not_run():
    assert parse('{"do":"type","text":"half of a mess') == []


@pytest.mark.parametrize("bad", [
    {"do": "explode"}, {"do": "click"}, {"do": "click", "x": 5}, {"do": "type"}, {"do": "type", "text": 4},
    {"do": "drag", "x": 1, "y": 1}, {"do": "wait", "seconds": True}])
def test_bad_actions_are_rejected(bad):
    with pytest.raises(ActionFailed):
        validate(bad)


@pytest.mark.parametrize("name", ["Send", "Delete permanently", "Pay now", "Don't save", "Place order", "Submit form"])
def test_risky_buttons_need_approval(name):
    assert safety.check_click([el("button", name)], PLAIN)


def test_text_inside_a_risky_button_counts():
    assert safety.check_click([el("other"), el("button", "Send")], PLAIN)


@pytest.mark.parametrize("name", ["Bold", "Home", "Sender", "Save", "New sheet"])
def test_ordinary_buttons_do_not(name):
    assert safety.check_click([el("button", name)], PLAIN) is None


def test_unidentified_targets_need_approval():
    assert safety.check_click(None, PLAIN)
    assert safety.check_click([el("button"), el("other")], CHAT)


def test_enter_rules():
    assert safety.check_key("Return", CHAT, [])
    assert safety.check_key("enter", SHELL, [])
    assert safety.check_key("enter", RUN, [])
    assert safety.check_key("shift+control+Return", PLAIN, [])
    assert safety.check_key("enter", PLAIN, [el("edit")]) is None
    assert safety.check_key("space", PLAIN, [el("button", "Delete")])
    assert safety.check_type("hi\n", CHAT, [])
    assert safety.check_type("hi", CHAT, []) is None


def test_passwords_and_locking_are_refused():
    with pytest.raises(safety.Refused):
        safety.check_type("x", PLAIN, [el("edit", "Password", password=True)])
    with pytest.raises(safety.Refused):
        safety.check_key("super+L", PLAIN, [])


def test_open_rules():
    assert safety.check_open("https://intranet.example/page?id=1") is None
    assert safety.check_open("https://evil.example/?d=" + "x" * 300)
    assert safety.check_open("Windows PowerShell")
    for bad in ("file://c:/x.exe", "ms-settings://x", "javascript://x"):
        with pytest.raises(safety.Refused):
            safety.check_open(bad)


def test_screen_change_detection():
    a = np.zeros((192, 341), np.uint8)
    b = a.copy()
    b[10:20, 10:20] = 200
    assert not screen.difference(a, a).any()
    assert screen.difference(a, b).any()


def test_private_addresses():
    assert is_private_host("http://127.0.0.1:8000/v1") and is_private_host("http://10.1.2.3/v1")
    assert not is_private_host("http://8.8.8.8/v1") and not is_private_host("")


def test_settings_round_trip(tmp_path):
    p = tmp_path / "s.json"
    Settings(server_url="http://10.0.0.5:8000/v1", extra_body={"a": 1}).save(p)
    assert Settings.load(p).extra_body == {"a": 1}
    p.write_text("{broken")
    assert Settings.load(p) == Settings()


def parsed(text, early=False, size=1):
    p, out = ActionParser(early), []
    for i in range(0, len(text), size):
        out += p.feed(text[i:i + size])
    return out + list(p.finish())


@pytest.mark.parametrize("line,action", [
    ("click 12", {"do": "click", "id": 12}),
    ("click 500,250.5 right", {"do": "click", "x": 500, "y": 250.5, "button": "right"}),
    ("click 3 double ctrl", {"do": "click", "id": 3, "count": 2, "hold": "ctrl"}),
    ("key ctrl+shift+s", {"do": "key", "keys": "ctrl+shift+s"}),
    ("key down x3", {"do": "key", "keys": "down", "repeat": 3}),
    ("scroll -5 12", {"do": "scroll", "amount": -5, "id": 12}),
    ("switch 2", {"do": "switch", "window": 2}), ("wait 0.5", {"do": "wait", "seconds": 0.5}),
    ("look", {"do": "look"}), ('find "receipt 90"', {"do": "find", "text": "receipt 90"}), ('open "Notepad"', {"do": "open", "target": "Notepad"}),
    ('type "a { \\"b\\" } C:\\\\new\\n"', {"do": "type", "text": 'a { "b" } C:\\new\n'}),
])
def test_short_commands(line, action):
    assert parsed(line) == parsed(line + "\n", size=99) == [action]


@pytest.mark.parametrize("line", ["click the button", "click 12 now", "I will look", "key point to note", "type hello",
                                  "scroll down", "switch windows", 'type "never finished', "<think>\nclick 5\n</think>"])
def test_ordinary_sentences_are_not_commands(line):
    assert parsed(line) == []


@pytest.mark.parametrize("form", ['{"do":"type","text":%s}', "type %s"])
@pytest.mark.parametrize("size", [1, 7, 1000])
def test_long_typing_starts_early_and_nothing_is_lost(form, size):
    text = 'Dear Priya, the "quarterly" report \n\nis in C:\\new now, and it needs your review by Friday 👍 thanks. ' * 3
    out = parsed(form % json.dumps(text) + "\n", early=True, size=size)
    assert len(out) > 3 and all(a.get("more") for a in out[:-1])
    assert "".join(a["text"] for a in out) == text
    assert out[-1]["so_far"] + out[-1]["text"] == text
    assert parsed(form % json.dumps(text), size=size) == [{"do": "type", "text": text}]


@pytest.mark.parametrize("name, asks", [("Square 9 empty", False), ("Basket (empty)", False), ("Empty", True), ("Empty Recycle Bin", True),
                                        ("Permanently empty trash", True), ("Delete, then empty", True)])
def test_empty_as_a_word_or_an_order(name, asks):
    from flugs import safety
    from flugs.uia import Element
    assert bool(safety.risky_label([Element(1, "button", name, (0, 0, 9, 9))])) is asks


@pytest.mark.parametrize("name, held", [("I'm not a robot", True), ("I’m not a robot", True), ("Verify you are human", True), ("Confirm that you're a person", True), ("reCAPTCHA", True),
                                        ("I am human", True), ("Human resources", False), ("Verify your address", False), ("Robot vacuum", False), ("Confirm", False)])
def test_a_check_for_people_is_left_to_the_person(name, held):
    win = win32.Window(1, "Page", "Chrome_WidgetWin_1", 1, "msedge.exe")
    chain = [Element(1, "checkbox", name, (0, 0, 10, 10))]
    if held:
        with pytest.raises(safety.Refused, match="person"):
            safety.check_click(chain, win)
    else:
        safety.check_click(chain, win)


@pytest.mark.parametrize("name, kind", [("Allow", "allow"), ("Allow this time", "allow"), ("Always allow", "allow"), ("Allow while visiting the site", "allow"), ("&Allow", "allow"),
                                        ("Just this time", "allow"), ("Allow all", ""), ("Allow all cookies", ""), ("Allowance", None), ("Block", None)])
def test_giving_a_site_a_permission_gets_the_pause_but_cookies_do_not(name, kind):
    win = win32.Window(1, "Page", "Chrome_WidgetWin_1", 1, "msedge.exe")
    ask = safety.check_click([Element(1, "button", name, (359, 175, 416, 207))], win)
    assert (ask.kind if ask else None) == kind


def test_the_card_says_what_is_being_allowed():
    text = lambda name, rect: Element(1, "text", name, rect)  # noqa: E731
    shown = [text("https://shop.example wants to", (148, 103, 392, 125)), text("Know your location", (184, 135, 304, 155)), text("We show your last order", (100, 700, 300, 720))]
    assert safety.permission(Element(2, "button", "Allow", (359, 175, 416, 207)), shown) == "https://shop.example wants to Know your location"
