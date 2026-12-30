"""Buttons that are only a picture: finding them, telling what they do, and being sure a message really went."""
import types

import numpy as np
import pytest
from PIL import Image, ImageChops, ImageDraw

from flugs import icons, safety
from flugs.agent import Agent
from flugs.brain import ICONS_BELOW, _one_picture
from flugs.config import Settings
from flugs.executor import Observation
from flugs.icons import Icons, crop_of, from_classes, words
from flugs.uia import Element, choose
from flugs.win32 import Window

CHAT = Window(7, "Team room", "Qt5", 3, "chat.exe")
SCREEN = (0, 0, 1000, 800)


def button(mask, size=20, side=36, ink="#444", ground="", page="#fff", kind="plain"):
    """An icon as an app would draw it: any size, colour and button shape."""
    im = Image.new("RGB", (side * 4, side * 4), page)
    draw = ImageDraw.Draw(im)
    if kind == "round":
        draw.ellipse((0, 0, side * 4 - 1, side * 4 - 1), fill=ground)
    elif kind == "square":
        draw.rounded_rectangle((0, 0, side * 4 - 1, side * 4 - 1), 24, fill=ground)
    glyph, at = mask.resize((size * 4, size * 4)), (side * 4 - size * 4) // 2
    im.paste(Image.new("RGB", glyph.size, ink), (at, at), ImageChops.invert(glyph.convert("L")))
    return im.resize((side, side), Image.Resampling.LANCZOS)


LOOKS = [dict(), dict(size=24, side=40, ink="#fff", ground="#1a73e8", kind="round"), dict(size=16, side=28, ink="#ddd", page="#202124"),
         dict(size=18, side=32, ink="#fff", ground="#00a884", page="#eee", kind="square"), dict(size=28, side=48, ink="#1a73e8")]


@pytest.fixture(scope="module")
def known():
    i = Icons(None)
    i.prepare()
    return i


@pytest.mark.parametrize("table,stroke", [(icons._MATERIAL, False), (icons._FEATHER, True)])
def test_common_icons_are_read_in_any_size_and_colour(known, table, stroke):
    right = wrong = total = 0
    for name, drawings in table.items():
        for d in drawings:
            mask = icons._svg([d], stroke, 240)
            for look in LOOKS:
                got = known.recognise(button(mask, **look))
                total, right, wrong = total + 1, right + (got == name), wrong + (got not in ("", name))
    assert right / total > 0.9 and wrong / total < 0.02, (right, wrong, total)


def test_nothing_is_read_into_an_empty_or_noisy_spot(known):
    noise = Image.fromarray(np.random.default_rng(1).integers(0, 255, (36, 36, 3), np.uint8))
    assert known.recognise(Image.new("RGB", (36, 36), "white")) == "" and known.recognise(noise) == ""
    face = button(icons._svg(["M12 2a5 5 0 1 0 0 10a5 5 0 0 0 0-10zM2 22c0-6 4-9 10-9s10 3 10 9z"], False, 240))
    assert known.recognise(face) in ("", "User")


def test_what_an_icon_does_is_remembered_for_that_app_and_survives_a_restart(tmp_path):
    odd = button(icons._svg(["M2 2H22V7H9V22H2Z"], False, 240))
    a = Icons(tmp_path / "icons.json")
    a.learn(odd, "Send", "chat.exe")
    assert a.recognise(odd, "chat.exe") == "Send" and a.recognise(odd, "other.exe") != "Send"
    a.save()
    assert Icons(tmp_path / "icons.json").recognise(odd, "chat.exe") == "Send"
    (tmp_path / "icons.json").write_text("{broken")
    assert Icons(tmp_path / "icons.json").known == {}


def test_only_action_words_are_kept_never_names_or_subjects():
    assert words("btnSendMessage") == "Send message" and words("ic_send_24") == "Send" and words("attach-file-button") == "Attach file"
    assert words("Priya Shah") == "" and words("Receipt 4471") == "" and words("css-1x2y3z") == "" and words(":r1a:") == ""
    assert from_classes("icon-btn fa fa-paper-plane") == "Send" and from_classes("MuiButtonBase-root css-9f") == ""


# ------------------------------------------------------------ what the model is told

BOX = Element(0, "edit", "Message", (300, 700, 800, 740), value="Hi Leah")


def bare(rect, kind="button", **more):
    return Element(0, kind, "", rect, **more)


def test_a_button_without_a_name_is_listed_with_its_place():
    shown = choose([BOX, bare((810, 702, 846, 738)), bare((815, 707, 841, 733), "image"), Element(0, "button", "Menu", (10, 10, 40, 40)),
                    bare((14, 14, 36, 36), "image"), bare((500, 200, 520, 220), "image")], SCREEN, False)
    unnamed = [e for e in shown if not e.name]
    assert len(unnamed) == 1 and unnamed[0].rect[0] >= 810 and unnamed[0].near == "right of the box Message"


def test_a_hundred_nameless_icons_do_not_drown_the_rest():
    many = [bare((x * 40, 100 + y * 40, x * 40 + 30, 130 + y * 40)) for x in range(20) for y in range(8)]
    named = [Element(0, "button", f"Tool {i}", (i * 8, 10, i * 8 + 7, 30)) for i in range(100)]
    shown = choose([BOX, bare((810, 702, 846, 738)), *many, *named], SCREEN, False)
    assert sum(not e.name for e in shown) == 30 and sum(e.name.startswith("Tool") for e in shown) == 100
    assert any(not e.name and e.near == "right of the box Message" for e in shown)


def agent(said=None, **settings):
    return Agent(Settings(server_url="http://x", instant=False, **settings), lambda k, v=None: (said or []).append((k, v)))


def view(elements, **more):
    elements = [Element(i, e.kind, e.name, e.rect, value=e.value, near=e.near, guess=e.guess, focused=e.focused) for i, e in enumerate(elements, 1)]
    return Observation(CHAT, [CHAT], elements, (0, 0), (1000, 800), **more)


def test_the_model_reads_what_the_icon_looks_like_and_sees_unknown_ones_enlarged():
    a = agent()
    obs = view([BOX, bare((810, 702, 846, 738), guess="Send", near="right of the box Message"), bare((850, 702, 880, 738))],
               image="data:screen", icons="data:icons")
    content = a.messages(obs)[-1]["content"]
    text = " ".join(p["text"] for p in content if p["type"] == "text")
    assert '2 button (no name, looks like "Send")' in text and "right of the box Message" in text and "3 button (no name)" in text
    assert [p["image_url"]["url"] for p in content if p["type"] == "image_url"] == ["data:screen", "data:icons"]
    fewer = _one_picture(a.messages(obs))
    assert str(fewer).count("image_url'") == str(a.messages(view([BOX], image="data:screen"))).count("image_url'") and ICONS_BELOW not in str(fewer)
    assert _one_picture(fewer) == []


def test_icons_are_read_from_the_picture_and_only_unknown_ones_enlarged(known):
    a = agent()
    a.icons = known
    frame = Image.new("RGB", (1000, 800), "white")
    plane = button(icons._svg(icons._MATERIAL["Send"], False, 240), 24, 36, "#fff", "#1a73e8", kind="round")
    odd = button(icons._svg(["M2 2H22V7H9V22H2Z"], False, 240))
    frame.paste(plane, (810, 702))
    frame.paste(odd, (850, 702))
    read, sheet = a._read_icons(view([BOX, bare((810, 702, 846, 738)), bare((850, 702, 886, 738))]).elements, frame, (0, 0), CHAT)
    assert read[1].guess == "Send" and not read[2].guess and sheet.startswith("data:image/jpeg")
    a.icons.known.clear()


# ------------------------------------------------------------ clicking it counts as what it does

@pytest.mark.parametrize("target,box,kind", [
    (bare((810, 702, 846, 738)), BOX, "send"),                          # unknown icon after a filled box
    (bare((760, 702, 796, 738)), BOX, "send"),                          # inside the box, at its end
    (bare((810, 702, 846, 738), guess="Send"), BOX, "send"),
    (bare((810, 702, 846, 738), guess="Delete"), BOX, "delete"),
    (bare((810, 702, 846, 738), guess="Attach file"), BOX, None),
    (bare((810, 702, 846, 738), guess="Emoji"), BOX, None),
    (bare((260, 702, 296, 738)), BOX, None),                            # before the box: attach or plus
    (bare((810, 100, 846, 136)), BOX, None),                            # nowhere near it
    (bare((810, 702, 846, 738)), Element(0, "edit", "Message", BOX.rect), None),  # nothing typed yet, so likely the microphone
    (bare((810, 702, 846, 738)), Element(0, "edit", "Search people", BOX.rect, value="Leah"), None),
    (None, BOX, None),
])
def test_what_a_click_on_a_nameless_button_counts_as(target, box, kind):
    ask = safety.check_bare(target, [box], CHAT)
    assert (ask.kind if ask else None) == kind


def test_enter_in_a_chat_box_of_any_app_counts_as_sending():
    send = Element(2, "button", "Send", (810, 702, 846, 738))
    assert safety.is_chat_box(BOX, [BOX, send])
    assert safety.is_chat_box(BOX, [BOX, bare((810, 702, 846, 738))])
    assert not safety.is_chat_box(Element(1, "edit", "Search messages", BOX.rect), [send])
    assert not safety.is_chat_box(Element(1, "edit", "City", BOX.rect), [Element(2, "button", "Next", (810, 702, 846, 738))])
    assert not safety.is_chat_box(BOX, [BOX])


# ------------------------------------------------------------ did it really go

class Model:
    """Replies in turn, and keeps what it was told."""
    one_picture, finish = False, ""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def stream(self, messages, careful=False):
        self.seen.append(str(messages))
        yield self.replies.pop(0) if self.replies else '{"do":"done","text":"ok"}\n'

    def close(self):
        pass


def chat(works_with, model, monkeypatch, **settings):
    """A chat window where only the actions in `works_with` send what is in the box."""
    said, state = [], types.SimpleNamespace(text="", sent=[], did=[])
    a = Agent(Settings(server_url="http://x", instant=False, send_images=False, review_seconds=0, ask_first=False, **settings),
              lambda k, v=None: said.append((k, v)))
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.15)
    look = lambda *x, **k: view([Element(0, "edit", "Message", BOX.rect, value=state.text), bare((810, 702, 846, 738), near="right of the box Message")], version=1)  # noqa: E731
    a._observe = look
    a._still_true = lambda obs: True
    a._confirm = lambda *x: None
    a.inspector.inside = lambda hwnd: look().elements

    def run(action, obs):
        a.executor.lasted = ""
        state.did.append(action)
        if action["do"] == "type":
            state.text += action["text"]
            return "typed"
        way = action.get("keys") or action.get("id")
        a.executor.lasted = "send"
        if way in works_with:
            state.sent.append(state.text)
            state.text = ""
        return f"did {way}"
    a.executor.run = run
    a.watcher.latest = lambda *x: (Image.new('RGB', (1000, 800), 'white'), 1)
    a._request = "tell Leah hi"
    a.progress.reset()
    for _ in range(8):
        finished, _ = a._step(model, look())
        if finished:
            break
    return state, said, a


TYPE = '{"do":"type","text":"Hi Leah, see you at ten"}\n'
ENTER, CTRL, ICON = '{"do":"key","keys":"enter"}\n', '{"do":"key","keys":"ctrl+enter"}\n', '{"do":"click","id":2}\n'
DONE = '{"do":"done","text":"Sent"}\n'


def test_when_enter_only_makes_a_new_line_the_model_is_told_and_uses_the_button(monkeypatch):
    model = Model(TYPE + ENTER + DONE, ICON + '{"do":"look"}\n', DONE)
    state, said, a = chat({2}, model, monkeypatch, learn=False)
    assert state.sent == ["Hi Leah, see you at ten"] and "NOT SENT: Enter" in model.seen[1] and "has left its box" in model.seen[2]
    assert ("done", "Sent") in said and not any(k == "info" for k, _ in said)


def test_a_message_is_never_reported_as_sent_while_it_is_still_in_its_box(monkeypatch):
    state, said, a = chat(set(), Model(TYPE + ENTER, DONE, DONE, DONE, DONE), monkeypatch)
    assert state.sent == [] and any("not sure this was sent: “Hi Leah" in str(v) for k, v in said if k == "info")


def test_an_app_that_hides_its_text_gets_no_false_alarm(monkeypatch):
    a = agent()
    a.inspector.inside = lambda hwnd: []
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.1)
    assert a._went("Hi Leah", 7) is None
    a.inspector.inside = lambda hwnd: [Element(1, "edit", "Message", BOX.rect)]
    assert a._went("Hi Leah", 7) is True
    a.inspector.inside = lambda hwnd: [BOX]
    assert a._went("Hi  leah", 7) is False


def test_the_sent_message_in_the_conversation_is_no_false_alarm(monkeypatch):
    """“I couldn't tell whether it was sent” came up although it had gone: the conversation looks like a text box in some programs."""
    a = agent()
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.1)
    talk = Element(5, "document", "Conversation", (0, 0, 900, 500), value="Leah: hello\nYou: Hi Leah, see you at ten")
    typed = Element(1, "edit", "Message", (0, 540, 900, 640))
    a.inspector.inside = lambda hwnd: [talk, Element(1, "edit", "Message", (0, 580, 900, 620))]  # it is one line high again
    assert a._went("Hi Leah, see you at ten", 7) is False  # as long as it isn't known where the text was typed
    a.executor.typed_in = typed
    assert a._went("Hi Leah, see you at ten", 7) is True
    a.inspector.inside = lambda hwnd: [talk, Element(1, "edit", "Message", (0, 560, 900, 620), value="Hi Leah, see you at ten")]
    assert a._went("Hi Leah, see you at ten", 7) is False
    body = Element(3, "document", "Message body", (0, 200, 900, 700))  # a mail: the text stays in its document until it goes
    a.executor.typed_in = body
    a.inspector.inside = lambda hwnd: [Element(2, "edit", "Subject", (0, 100, 900, 130)), Element(3, "document", "Message body", body.rect, value="Hi Leah, see you at ten")]
    assert a._went("Hi Leah, see you at ten", 7) is False
    a.inspector.inside = lambda hwnd: [Element(2, "edit", "Search", (0, 0, 900, 30))]  # the whole window for writing has closed
    assert a._went("Hi Leah, see you at ten", 7) is True


@pytest.mark.parametrize("box, sends", [("Type a message", True), ("Reply to Leah", True), ("Message #general", True), ("Message body, press Alt+F10 to exit", True),
    ("Enter name, email, group or tag", False), ("Start typing a name", False), ("Type a name or number", False), ("Add people", False), ("To", False),
    ("Search or type a command", False), ("Subject", False), ("Write a message to the group", True)])
def test_enter_in_a_box_for_names_sends_nothing(box, sends):
    win = Window(7, "Chat | Microsoft Teams", "x", 1, "ms-teams.exe")
    ask = safety.check_submit(win, [Element(1, "edit", box, (0, 0, 9, 9))])
    assert (ask.kind == "send") == sends


def test_the_icon_that_sent_it_is_known_next_time(monkeypatch):
    learnt = []
    monkeypatch.setattr(Agent, "_learn_icon", lambda self, e, name: learnt.append(name))
    monkeypatch.setattr("flugs.agent.Agent._icon_at", lambda *x: "")
    chat({2}, Model(TYPE + ICON, DONE), monkeypatch)
    assert learnt == ["Send"]


def test_a_crop_near_the_edge_of_the_screen_is_fine():
    assert crop_of(Image.new("RGB", (100, 100)), (90, 90, 104, 104), (0, 0)).size[0] >= 14


def test_a_page_that_keeps_the_text_is_unclear_and_never_sent_twice(monkeypatch):
    """The first form of this check called it “not sent”, which could have made a model send it again."""
    a = agent()
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.1)
    a.inspector.inside = lambda hwnd: [BOX, Element(2, "text", "Thank you", (0, 0, 90, 20))]
    assert a._went("Hi Leah", 7, {"Leah Moss"}) is None  # something new came up, so the model should look
    assert a._went("Hi Leah", 7, {"Thank you"}) is False
    a.inspector.inside = lambda hwnd: [Element(1, "edit", "Message", BOX.rect, value="Hi Leah\n")]
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 9)
    assert a._went("Hi Leah", 7, set()) is False  # Enter only opened a new line, which is clear at once
    model = Model(TYPE + ICON, DONE, DONE)
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.05)
    state, said, _ = chat({3}, model, monkeypatch, learn=False)
    assert "UNCLEAR" in model.seen[1] and "NOT SENT: Enter" not in model.seen[1] and sum(d["do"] == "click" for d in state.did) == 1


@pytest.mark.parametrize("label,kind", [("Like post 74", ""), ("Save post", ""), ("Edit your post", ""), ("Post", "send"), ("Post reply", "send"),
                                        ("Yes, post", "send"), ("Send", "send"), ("Post comment", "send"), ("Delete post", "delete")])
def test_a_post_is_a_thing_as_well_as_an_order(label, kind):
    assert safety.lasting(safety.plain(label)) == kind


def test_an_earlier_task_does_not_lend_its_people_to_a_new_one():
    from flugs.fits import Fit
    f = Fit()
    for said, leah in (("reply to Leah about the receipt: paid today", True), ("send it again", True), ("like post 74", False)):
        f.heard(said)
        assert ("Leah" in f.request) == leah, said


def test_it_stops_waiting_once_the_screen_is_still():
    """It used to wait 1.6 s each time a page kept the text, three times in one reply."""
    import time
    a = agent()
    a.inspector.inside = lambda hwnd: [BOX]
    begun = time.monotonic()
    assert a._went("Hi Leah", 7) is False and time.monotonic() - begun < 0.9
    begun = time.monotonic()
    assert a._went("Hi Leah", 7, limit=0) is False and time.monotonic() - begun < 0.2


def test_failed_reads_and_a_closed_reader_leave_windows_objects_usable():
    from flugs import uia
    i = uia.Inspector()
    assert uia._kept_valid and i._call("no_such_reading", timeout=5) is None


# ------------------------------------------------ programs that draw their own tools

from flugs import toolbars  # noqa: E402
from flugs.executor import Executor  # noqa: E402
from flugs.icons import hint  # noqa: E402

GLYPHS = [g for g in (icons._svg(v if isinstance(v, list) else [v], False) for v in list(icons._MATERIAL.values())[:12]) if g]


def toolbar(size=20, pitch=38, column=True, frame=False, dark=False, count=9, gap=14):
    page, ink = ((32, 33, 36), (220, 220, 220)) if dark else ((250, 250, 250), (60, 60, 60))
    im = Image.new("RGB", (1366, 768), page)
    draw = ImageDraw.Draw(im)
    for i in range(14):
        draw.text((330 + i % 3 * 250, 120 + i * 40), "Some words of ordinary text here", ink)
    draw.rectangle((400, 300, 900, 700), fill=(90, 140, 90))
    centres, at = [], 60
    for i in range(count):
        at += gap if i == 4 else 0
        x, y = (12, at) if column else (at, 12)
        if frame:
            draw.rounded_rectangle((x - 6, y - 6, x + size + 6, y + size + 6), 4, outline=ink)
        glyph = GLYPHS[i % len(GLYPHS)].resize((size, size), Image.Resampling.LANCZOS)
        im.paste(Image.new("RGB", (size, size), ink), (x, y), ImageChops.invert(glyph.convert("L")))
        centres.append((x + size // 2, y + size // 2))
        at += pitch
    return im, centres


@pytest.mark.parametrize("looks", [{}, {"dark": True}, {"frame": True}, {"frame": True, "pitch": 34}, {"column": False}, {"column": False, "size": 14, "pitch": 30},
                                   {"size": 16, "pitch": 28, "dark": True}, {"size": 28, "pitch": 48}, {"size": 44, "pitch": 66}, {"count": 5, "gap": 0}])
def test_a_toolbar_that_windows_knows_nothing_about_is_found_in_any_size(looks):
    picture, centres = toolbar(**looks)
    lines = toolbars.find(picture, (0, 0, *picture.size))
    spots = [rect for line in lines for rect, _ in line]
    assert all(any(l <= x < r and t <= y < b for l, t, r, b in spots) for x, y in centres)
    assert len(spots) == len(centres)  # and no words, and nothing twice
    assert lines[0][0][1].startswith(f"1st of {len(centres)} in the " + ("column on the left" if looks.get("column", True) else "row at the top"))


@pytest.mark.parametrize("dark", [False, True])
def test_a_chosen_tool_does_not_change_how_many_there_are(dark):
    """The numbers of the icons, and “3rd of 9”, went wrong as soon as one of them was lit up."""
    plain, centres = toolbar(dark=dark)
    old = [(line, toolbars.faces(plain, line)) for line in toolbars.find(plain, (0, 0, *plain.size))]
    for chosen in range(9):
        lit = plain.copy()
        x, y = centres[chosen]
        glyph = lit.crop((x - 10, y - 10, x + 10, y + 10))
        ImageDraw.Draw(lit).rectangle((x - 16, y - 16, x + 16, y + 16), fill=(59, 91, 219))
        lit.paste(glyph.resize((14, 14)), (x - 7, y - 7))
        lines = toolbars.steady(old, toolbars.find(lit, (0, 0, *lit.size)), lit)
        assert [len(line) for line in lines] == [9] and [box for box, _ in lines[0]] == [box for box, _ in old[0][0]]
        old = [(line, toolbars.faces(lit, line)) for line in lines]
    other = Image.new("RGB", plain.size, "white")
    assert toolbars.steady(old, [], other) == []  # another page: nothing is made up


def test_what_lies_beside_the_window_is_not_offered(monkeypatch):
    """A long page reaches further down than its window. What can be seen there is the taskbar, and a click would open something else."""
    from flugs import uia, win32
    picture, centres = toolbar(column=False)
    turned = picture.transpose(Image.Transpose.FLIP_TOP_BOTTOM)  # the icons are now at the very bottom of the screen
    i = uia.Inspector.__new__(uia.Inspector)
    i._searched, i._toolbars = (None, []), (None, [])
    page = Element(1, "document", "PDF Document", (140, 80, 1040, 1900))
    monkeypatch.setattr(win32, "window_rect", lambda h: (140, 30, 1040, 670))
    assert i._drawn(7, turned, (0, 0, 1366, 768), [page], []) == []
    monkeypatch.setattr(win32, "window_rect", lambda h: (0, 0, 1366, 768))
    assert len(i._drawn(7, turned, (0, 0, 1366, 768), [page], [])) >= 6  # in the window itself they are


def test_text_lists_and_an_empty_window_are_no_toolbars():
    page = Image.new("RGB", (1000, 700), "white")
    draw = ImageDraw.Draw(page)
    assert toolbars.find(page, (0, 0, 1000, 700)) == []
    for i in range(20):
        draw.text((40, 30 + i * 30), f"Receipt {i} from the supplier, due in {i + 3} days", "black")
    assert toolbars.find(page, (0, 0, 1000, 700)) == []


@pytest.mark.parametrize("text,kept", [("Polygon (P)", "Polygon (P)"), ("Bounding box tool [B]", "Bounding box tool (B)"), ("Undo (Ctrl + Z)", "Undo (Ctrl+Z)"), ("Magic wand", "Magic wand"),
                                       ("Save Ctrl+S", "Save (Ctrl+S)"), ("Priya Nair", ""), ("Re: salary for May", ""), ("To", ""), ("Call Arun (A)", ""), ("", "")])
def test_only_hints_made_of_words_for_tools_are_written_down(text, kept):
    assert hint(text) == kept


def test_a_tools_name_is_remembered_with_its_key_but_a_persons_only_until_closing(tmp_path):
    i, (one, two) = Icons(tmp_path / "icons.json"), [button(g) for g in GLYPHS[:2]]
    i.learn(one, "Polygon (P)", "marker.exe")
    i.learn(two, "Priya Nair", "marker.exe")
    assert i.recognise(one, "marker.exe") == "Polygon (P)" and i.recognise(two, "marker.exe") == "Priya Nair"
    i.save()
    again = Icons(tmp_path / "icons.json")
    assert again.recognise(one, "marker.exe") == "Polygon (P)" and again.recognise(two, "marker.exe") != "Priya Nair"
    assert "Priya" not in (tmp_path / "icons.json").read_text("utf-8")


def test_two_tools_that_look_nearly_the_same_are_not_mixed_up():
    i, sharp = Icons(None), lambda extra: button(icons._svg(["M4 4H20V20H4Z" + extra], True))  # noqa: E731
    i.learn(sharp(""), "Box", "marker.exe")
    i.learn(sharp("M11.9 11.9h.2v.2h-.2z"), "Filled box", "marker.exe")
    assert i.recognise(sharp(""), "marker.exe") in ("Box", "") and i.recognise(sharp("M11.9 11.9h.2v.2h-.2z"), "marker.exe") in ("Filled box", "")


def test_a_label_or_hidden_hint_beside_an_icon_names_it():
    icon = Element(0, "other", "", (20, 100, 42, 122))
    label = Element(0, "text", "Polygon (P)", (62, 101, 130, 121))
    assert choose([icon, label], SCREEN, False)[0].guess == "Polygon (P)"
    assert choose([icon, Element(0, "text", "Priya Nair", (62, 101, 130, 121))], SCREEN, False)[0].guess == ""
    menu = Element(0, "button", "Polygon (P)", (58, 98, 140, 124))  # the word on another button says nothing about this one
    assert next(e for e in choose([icon, label, menu], SCREEN, False) if not e.name).guess == ""


def test_the_hint_is_found_in_the_picture_whatever_side_it_is_on():
    before, (x, y) = Image.new("RGB", (900, 600), "#eee"), (30, 200)
    for l, t in ((60, 196), (20, 236), (24, 160)):
        now = before.copy()
        draw = ImageDraw.Draw(now)
        draw.rectangle((x - 6, y - 6, x + 26, y + 26), fill="#ccd")  # the button lights up as well
        draw.rectangle((l, t, l + 90, t + 24), fill="#222")
        draw.text((l + 8, t + 6), "Polygon (P)", "white")
        found = toolbars.hint_in(before, now, (x, y, x + 20, y + 20))
        assert found and found[0] <= l + 8 and found[2] >= l + 80 and found[3] - found[1] < 50
    assert toolbars.hint_in(before, before.copy(), (x, y, x + 20, y + 20)) is None


def test_what_a_click_says_about_a_tool_is_its_name(monkeypatch):
    class Page:
        def __init__(self, *after):
            self.after = list(after)

        def texts(self, hwnd):
            return self.after.pop(0) if len(self.after) > 1 else self.after[0]
    learnt = []
    agent = types.SimpleNamespace(_silent={}, _tool_names={}, _check=lambda: None, _learn_icon=lambda e, n: learnt.append(n))
    named = lambda before, *after: (setattr(agent, "inspector", Page(*after)), Agent._named_by(agent, 1, before, None, "marker.exe"))[1]  # noqa: E731
    assert named({"Image 3 of 90"}, {"Image 3 of 90"}, {"Image 3 of 90", "Tool: Polygon"}) == "Polygon"  # it takes a moment to come up
    assert named({"Tool: Polygon"}, {"Tool: Eraser"}) == "Eraser" and agent._silent["marker.exe"] == 0
    assert named({"a"}, {"a", "Priya Nair has joined"}) == "" and named(set(), {"Box", "Brush"}) == ""  # a person, or two answers at once
    assert learnt == ["Polygon", "Eraser"]
    icon = lambda guess="": Element(1, "button", "", (0, 0, 20, 20), guess=guess)  # noqa: E731
    ask = lambda guess, app="marker.exe": Agent._worth_asking(agent, icon(guess), app)  # noqa: E731
    assert ask("") and ask("Favorite") and not ask("Polygon")  # it only looks like a star; the polygon is known from the program itself
    assert ask("", "mail.exe") and not ask("Send", "mail.exe")  # elsewhere nothing gets slower


def test_a_program_that_hangs_has_not_sent_the_message(monkeypatch):
    """Not being able to read the window was taken for an empty box, so the message counted as sent."""
    a, looks = agent(), []
    monkeypatch.setattr("flugs.agent.SENT_WAIT", 0.2)
    a.inspector.inside = lambda hwnd: looks.append(1) or ([BOX] if len(looks) < 3 else None)
    assert a._went("Hi Leah", 7, patient=True) is None
    looks.clear()
    a.inspector.inside = lambda hwnd: looks.append(1) or ([BOX] if len(looks) != 2 else None)  # it answers again, and the text is still there
    assert a._went("Hi Leah", 7, patient=True) is False


def test_a_window_that_does_not_answer_is_not_an_empty_one(monkeypatch):
    from flugs import uia
    i = uia.Inspector()
    monkeypatch.setattr(i, "_call", lambda *a, **k: None)
    assert i.inside(7) is None


def test_a_page_with_many_small_pictures_is_not_searched_for_toolbars(monkeypatch):
    from flugs import uia, win32
    i, searched = uia.Inspector(), []
    monkeypatch.setattr(win32, "window_rect", lambda h: (0, 0, 1366, 768))
    monkeypatch.setattr(toolbars, "find", lambda *a: searched.append(1) or [])
    links = lambda n: [Element(0, "link", f"Story {k}", (100 + k % 5 * 240, 90 + k // 5 * 30, 300 + k % 5 * 240, 110 + k // 5 * 30)) for k in range(n)]  # noqa: E731
    small = [Element(0, "image", "", (70 + k % 5 * 240, 90 + k // 5 * 30, 90 + k % 5 * 240, 110 + k // 5 * 30)) for k in range(45)]
    page, blank = Element(0, "document", "News", (0, 80, 1366, 768)), Image.new("RGB", (1366, 768), "white")
    for names, times in ((100, 0), (15, 1)):  # a tool with more nameless buttons than names is still searched
        found = [page, *links(names), *small]
        i._drawn(7, blank, (0, 0, 1366, 768), found, uia.choose(found, (0, 0, 1366, 768), False))
        assert len(searched) == times
