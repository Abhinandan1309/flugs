"""A few seconds to cancel before something is sent, paid or deleted for good."""
import threading
import time

import pytest

from flugs import agent as agent_module
from flugs import safety, win32
from flugs.agent import REVIEW, WORKING, Agent, Interrupted
from flugs.config import Settings
from flugs.safety import Ask, lasting
from flugs.uia import Element
from tests.test_window import ui  # noqa: F401


@pytest.mark.parametrize("label, kind", [
    ("Send", "send"), ("Send now", "send"), ("Send ‪(Ctrl-Enter)‬", "send"), ("Post", "send"), ("Publish changes", "send"),
    ("Delete", "delete"), ("Yes, delete it", "delete"), ("Permanently delete", "delete"), ("Empty Recycle Bin", "delete"), ("Don’t save", "delete"),
    ("Pay ₹1,840", "pay"), ("Confirm and pay", "pay"), ("Buy now", "pay"), ("Place your order", "pay"),
    ("New post", ""), ("Undo send", ""), ("View order", ""), ("Reply all", ""), ("Share", ""), ("Save", ""), ("Order", ""), ("Remove filter", ""),
    ("Sign in", ""), ("Install", "install"), ("The quarterly report we send to customers", "")])
def test_what_cannot_be_taken_back(label, kind):
    assert lasting(label) == kind


def window(process="notepad.exe", title="Note"):
    return win32.Window(7, title, "x", 1, process)


def test_which_steps_are_reviewed():
    box = [Element(1, "edit", "Type a message", (0, 0, 9, 9))]
    find = [Element(1, "edit", "Search or start a new chat", (0, 0, 9, 9))]
    chat = window("whatsapp.exe", "WhatsApp")
    assert safety.check_key("enter", chat, box).kind == "send" and not safety.check_key("enter", chat, find).kind
    assert safety.check_key("shift+delete", window("explorer.exe"), None).kind == "delete"
    assert not safety.check_key("delete", window("explorer.exe"), None).kind  # that goes to the Recycle Bin
    assert not safety.check_key("enter", window("powershell.exe"), None).kind  # commands go straight on
    assert safety.check_agree("OK", ("Permanently delete 3 files?", True), window()).kind == "delete"
    assert not safety.check_agree("OK", (None, True), window()).kind


@pytest.fixture
def held(monkeypatch):
    idle = {"for": 0.0}
    monkeypatch.setattr(agent_module.win32, "idle_seconds", lambda: idle["for"])
    out = []
    a = Agent(Settings(review_seconds=0.4), lambda *e: out.append(e))
    a.state, a.out, a.idle = WORKING, out, idle
    return a


def start(a, ask=Ask("Click “Send” in “Mail”", "send")):
    got = {}

    def work():
        began = time.monotonic()
        try:
            got["answer"] = a._review(ask, (1, 2, 3, 4))
        except Interrupted:
            got["answer"] = "dropped"
        got["took"] = time.monotonic() - began
    t = threading.Thread(target=work, daemon=True)
    t.start()
    time.sleep(0.1)
    assert a.state == REVIEW
    return t, got


def test_it_goes_on_by_itself(held):
    t, got = start(held)
    t.join(2)
    assert got["answer"] is True and 0.35 < got["took"] < 0.8 and held.state == WORKING and not held.history


@pytest.mark.parametrize("yes", [True, False])
def test_the_buttons_do_not_wait(held, yes):
    t, got = start(held)
    held.answer(yes)
    t.join(1)
    assert got["answer"] is yes and got["took"] < 0.3
    assert any("did NOT allow" in h for h in held.history) is not yes


def test_moving_the_mouse_stops_the_clock_and_it_starts_again_afterwards(held):
    t, got = start(held)
    held.pause()
    time.sleep(0.6)
    assert not got and held.state == REVIEW and ("review", 0) in held.out
    held.idle["for"] = 5
    t.join(2)
    assert got["answer"] is True and ("review", 0.4) in held.out and not held._pause


def test_the_pointer_on_the_card_keeps_it_there(held):
    t, got = start(held)
    held.pause()
    held.hovering, held.idle["for"] = True, 5
    time.sleep(0.6)
    assert not got
    held.hovering = False
    t.join(2)
    assert got["answer"] is True


def test_talking_and_writing_to_us_stop_the_clock_too(held):
    held.talking = True
    t, got = start(held)
    time.sleep(0.6)
    assert not got
    held.talking, held.typing_until = False, time.monotonic() + 0.5
    time.sleep(0.4)
    assert not got
    t.join(2)
    assert got["answer"] is True


@pytest.mark.parametrize("what", ["changed", "said", "stopped"])
def test_nothing_goes_if_things_have_changed(held, what):
    t, got = start(held)
    if what == "changed":  # they corrected the draft
        held.pause()
        held.watcher.version += 1
        held.idle["for"] = 5
    elif what == "said":
        held.submit("add a line about the budget")
    else:
        held.stop()
    t.join(1)
    assert got["answer"] == "dropped" and "NOT done" in held.history[-1]


def test_only_final_steps_are_held():
    from flugs.executor import ActionFailed, Executor
    seen = []
    ex = Executor.__new__(Executor)
    ex.ask_first, ex.vet, ex.approve = False, None, lambda r: pytest.fail("asked")
    ex.sending = lambda hwnd: None
    ex.review = lambda ask, rect: seen.append(ask.kind) or ask.kind != "pay"
    assert ex._ask(Ask("Run a command")) is False and ex._ask(None) is False and not seen
    assert ex._ask(Ask("x", "send")) is True and seen == ["send"]
    with pytest.raises(ActionFailed, match="did not allow"):
        ex._ask(Ask("x", "pay"))
    ex.review = None
    assert ex._ask(Ask("x", "send")) is False


def test_the_card(ui, monkeypatch):  # noqa: F811
    got = []
    ui.marks.decide = got.append
    ui._show_state(REVIEW, {"kind": "delete", "reason": "Click “Delete” in “Files”", "rect": (300, 300, 380, 330), "seconds": 3.0})
    card = ui.marks.reviewed
    assert card.isVisible() and card.label.text() == "Deleting in 3…" and int(card.winId()) in ui.marks.handles() and ui.marks._outline.isVisible()
    assert not card.geometry().intersects(ui.marks._logical((300, 300, 380, 330)))
    from PySide6.QtWidgets import QPushButton
    buttons = {b.text(): b for b in card.findChildren(QPushButton)}
    buttons["Cancel"].click(), buttons["Delete now"].click(), card.x.click()
    assert got == [False, True, False]
    ui._on_event("review", 0)
    assert card.label.text() == "Deleting on hold"
    ui.marks.clear()
    assert ui.marks.reviewed is card  # clearing drawings doesn't hide what is about to happen
    ui._show_state(WORKING)
    assert ui.marks.reviewed is None and not ui.marks._outline.isVisible()


def test_saying_yes_or_something_else(ui, monkeypatch):  # noqa: F811
    got, sent = [], []
    ui.settings.server_url = "http://x"
    monkeypatch.setattr(ui.agent, "answer", got.append)
    monkeypatch.setattr(ui.agent, "submit", sent.append)
    ui.agent.state = REVIEW
    for text in ("Yes.", "Send it.", "Okay, go ahead."):
        ui._heard(text)
    assert got == [True] * 3 and not sent
    ui._heard("No, change the subject first.")
    assert len(got) == 3 and sent
    ui.agent.state = "idle"


def test_naming_the_button_during_its_pause_means_yes(ui, monkeypatch):  # noqa: F811
    got, sent = [], []
    ui.settings.server_url = "http://x"
    monkeypatch.setattr(ui.agent, "answer", got.append)
    monkeypatch.setattr(ui.agent, "submit", sent.append)
    ui.agent.state, ui.agent.reviewing = REVIEW, "Click “Send” in “Mail”"
    for text in ("Click send.", "Yes, press the Send button."):
        ui._heard(text)
    assert got == [True] * 2 and not sent
    for text in ("Click Save.", "Don't click send.", "Click send later."):
        ui._heard(text)
    assert len(got) == 2 and len(sent) == 3
    ui.agent.state = "idle"


# ------------------------------------------------------- the wider list, after OpenAI's and Google's rules for computer use

WIDER = {
    "send": ["Send message", "Tweet", "Send receipt"],
    "submit": ["Submit", "Submit request", "Apply now", "Register", "Book now", "Reserve", "Confirm booking", "Approve", "Reject", "Submit claim", "RSVP"],
    "agree": ["I agree", "Agree and continue", "Accept all", "Accept terms", "Accept", "Sign document"],
    "install": ["Install now", "Run anyway", "Add extension", "Add to Chrome"],
    "subscribe": ["Subscribe", "Unsubscribe", "Start free trial", "Unsubscribe from all"],
    "share": ["Make public", "Grant access", "Invite people", "Update permissions"],
    "pay": ["Complete order", "Finish purchase", "Confirm payment"],
    "": ["Next", "Search", "Installed", "Installed apps", "Registered Trademarks", "Submitted requests", "Show rejected", "Approved", "Registry Editor", "Submit a ticket",
         "Subscriptions", "Subscribed", "Publisher", "Postpone", "Posts", "Payment methods", "Order history", "Apply", "Apply filter", "Install folder options",
         "Invitations", "Agreement", "Accepted", "Booking details", "Reservations", "About installation", "Reject all cookies"]}


def clicked(name, kind="button", win=None):
    ask = safety.check_click([Element(1, kind, name, (0, 0, 90, 20))], win or window("msedge.exe", "Page"))
    return ask.kind if ask else ""


@pytest.mark.parametrize("name, kind", [(n, k) for k, names in WIDER.items() for n in names])
def test_the_wider_list_of_final_steps(name, kind):
    assert clicked(name) == kind


def test_a_result_that_only_mentions_installing_opens_a_page():
    assert clicked("Install Docker on Windows", "link") == "" and clicked("Register for the webinar", "link") == ""
    assert clicked("Unsubscribe", "link") == "subscribe" and clicked("Accept all", "link") == "agree"


def field(name, value="", password=False, rect=(0, 0, 200, 30), kind="edit"):
    return Element(1, kind, name, rect, value=value, password=password)


@pytest.mark.parametrize("name, boxes, theirs", [
    ("Proceed to intranet (unsafe)", [], True), ("Accept the Risk and Continue", [], True), ("Continue to this webpage (not recommended)", [], True),
    ("Continue without extras (not recommended)", [], False), ("Go to page 2", [], False),
    ("Change password", ["Current password", "New password"], True), ("Save changes", ["Current password", "New password"], True),
    ("Save", ["Password"], False), ("Reset password", ["Password"], False), ("Save password", ["Password"], False), ("Change password", [], False),
    ("Continue", ["Password", "Confirm password"], False), ("Cancel", ["New password"], False)])
def test_steps_that_are_left_to_the_person(name, boxes, theirs):
    elements = [field(n, password=True) for n in boxes]
    if theirs:
        with pytest.raises(safety.Refused):
            safety.leave_to_them(name, elements)
    else:
        safety.leave_to_them(name, elements)


def around(name, elements, win=None, rect=(400, 0, 460, 30)):
    ask = safety.check_around(Element(9, "button", name, rect), elements, win or window("msedge.exe", "Page"))
    return ask.kind if ask else ""


def test_what_is_around_a_button_tells_what_it_does():
    box = field("Write a message", "See you at five", rect=(0, 0, 390, 30))
    assert around("Fly!", [box]) == "send" and around("Senden", [box]) == "send"
    assert around("Fly!", [field("Write a message", rect=(0, 0, 390, 30))]) == ""  # nothing is typed yet
    assert around("Emoji", [box]) == "" and around("Cancel", [box]) == "" and around("Fly!", [box], rect=(400, 700, 460, 730)) == ""
    assert around("Fly!", [field("Search messages", "five", rect=(0, 0, 390, 30))]) == ""
    card = field("Card number", "", rect=(0, 0, 390, 30))
    assert around("Let's go", [card]) == "pay" and around("Back", [card]) == "" and around("Let's go", []) == ""
    total = [field("Order total", kind="text"), field("₹1,840", kind="text")]
    assert around("Finish", total) == "pay" and around("Continue", total) == "" and around("Finish", total[:1]) == ""


def test_next_on_a_page_of_new_terms_accepts_them():
    page = window("msedge.exe", "We're updating our terms - Edge")
    assert around("Next", [], page) == "agree" and around("Learn more about these updates", [], page) == "" and around("Next", []) == ""
    assert around("Continue", [field("By continuing, you agree to the Terms of Service", kind="text")]) == "agree"


def test_the_model_can_add_a_pause_but_never_take_one_away():
    from types import SimpleNamespace as N
    from flugs.executor import Executor
    obs = N(by_id={1: Element(1, "button", "Los", (0, 0, 9, 9))}, window=N(title="Post"))
    assert Executor._mark_of({"do": "click", "id": 1, "final": "send"}, obs) == ("send", "Click “Los” in “Post”")
    assert Executor._mark_of({"do": "click", "id": 1, "final": True}, obs)[0] == "submit"  # any mark will do
    assert Executor._mark_of({"do": "click", "id": 1}, obs) == ("", "") and Executor._mark_of({"do": "scroll", "final": "send"}, obs)[0] == ""
    held = []
    x = Executor.__new__(Executor)
    x.ask_first, x.vet, x.review, x.lasted = False, lambda ask: None, lambda ask, rect: held.append(ask) or True, ""
    x.sending = lambda *a: None
    x._marked, x._doing = "send", "Click “Los” in “Post”"
    x._ask(None)
    x._ask(Ask("Click “Pay” in “Shop”", "pay"))
    assert [a.kind for a in held] == ["send", "pay"]


def test_a_button_that_turned_out_to_send_gets_the_pause_from_then_on(tmp_path):
    from flugs.learned import Learned
    win, go = window("quill.exe", "Chat"), Element(1, "button", "Go!", (0, 0, 9, 9))
    known = Learned(tmp_path / "learned.json")
    assert known.wonders(win, "Go!") and not known.wonders(win, "Cancel") and not known.wonders(win, "Send")
    known.clicked(win, go, [go], {"Go!"})
    known.looked(win, [go, Element(2, "text", "Message sent", (0, 0, 9, 9))])
    assert known.final(win, "Go!") == "send" and known.final(win, "Other") == "" and known.final(window("other.exe"), "Go!") == ""
    assert not known.wonders(win, "Go!")
    known.save()
    assert Learned(tmp_path / "learned.json").final(win, "Go!") == "send"
    slip = Learned(tmp_path / "c.json")
    for n, seen in enumerate(([Element(2, "text", "Please fill in the date", (0, 0, 9, 9))], [], None, [Element(2, "text", "Message sent", (0, 0, 9, 9))])):
        assert slip.wonders(win, "Go!"), n  # a mistake in the form, or a window that couldn't be read, says nothing about the button
        slip.clicked(win, go, [go], {"Go!"})
        slip.looked(win, [go], lambda seen=seen: seen)
    assert slip.final(win, "Go!") == "send"
    for _ in range(3):
        assert slip.wonders(win, "Wave")
        slip.clicked(win, Element(1, "button", "Wave", (0, 0, 9, 9)), [go], {"Go!"})
        slip.looked(win, [go])
    assert not slip.wonders(win, "Wave") and slip.final(win, "Wave") == ""
    undo = Learned(tmp_path / "b.json")
    undo.clicked(win, go, [go], {"Go!"})
    undo.looked(win, [go, Element(2, "text", "Message sent", (0, 0, 9, 9)), Element(3, "button", "Undo", (0, 0, 9, 9))])
    assert undo.final(win, "Go!") == ""


def test_approving_a_list_is_quicker_after_the_first(held):
    held.settings.review_seconds = 1.2
    took = []
    for name, kind in (("Approve” beside “REC-1", "submit"), ("Approve” beside “REC-2", "submit"), ("Reject” beside “REC-3", "submit")):
        t, got = start(held, Ask(f"Click “{name}” in “Claims”", kind))
        t.join(3)
        took.append(got["took"])
    assert took[0] > 1.15 and 0.95 < took[1] < 1.15 and took[2] > 1.15


def test_a_request_that_names_the_button_asks_for_what_it_does():
    from flugs.fits import Fit
    fit = Fit()
    fit.heard("wave to Leah")
    assert fit.doubt("send", "Click “Wave” in “Leah”", "Leah", []) == ""
    fit.heard("open the report")
    assert "didn't ask to send" in fit.doubt("send", "Click “Wave” in “Leah”", "Leah", [])
    fit.heard("tidy my mails")
    assert "didn't ask to give" in fit.doubt("share", "Click “Make public” in “Album”", "Album", [])


def test_the_seconds_only_start_once_the_card_can_be_seen(held):
    """The card once took 2.4 s to be drawn, and most of the time to cancel was over before it showed."""
    held.shows_cards = True
    t, got = start(held)
    time.sleep(0.9)  # far longer than the pause itself
    assert not got and held.state == REVIEW
    held.card_is_up({"kind": "send"})  # that of an earlier pause doesn't count
    time.sleep(0.6)
    assert not got
    began = time.monotonic()
    held.card_is_up(held._card)
    t.join(3)
    assert got["answer"] is True and 0.35 < time.monotonic() - began < 0.9


def test_without_a_card_nothing_final_is_done(held, monkeypatch):
    from flugs import agent as module
    monkeypatch.setattr(module, "NO_CARD", 0.3)
    held.shows_cards = True
    with pytest.raises(module.ActionFailed, match="NOT done"):
        held._review(Ask("Click “Send” in “Mail”", "send"), (1, 2, 3, 4))


@pytest.mark.parametrize("slow", [0.0, 1.2])
def test_in_the_running_app_a_slow_card_still_leaves_all_the_time(monkeypatch, tmp_path, slow):
    from flugs import marks
    from tests.whole_app import App, Pc, Thing, act, running
    with running(monkeypatch, tmp_path) as start_app:
        shown, review = [], marks.Marks.review

        def late(self, *a, **k):
            time.sleep(slow)
            review(self, *a, **k)
            shown.append(time.monotonic())
        monkeypatch.setattr(marks.Marks, "review", late)
        sent = []
        pc = Pc(App(0x7F000001, "Mail", "mail.exe", [Thing("button", "Send", (300, 300, 460, 340), does=lambda: sent.append(time.monotonic()))]))
        desk = start_app(pc, [act({"do": "click", "id": 1}), act({"do": "done", "text": "Sent."})], review_seconds=1.0, ask_first=False)
        desk.ask("answer it")
        assert shown and sent and 0.9 < sent[0] - shown[0] < 2.2


def test_talk_nearby_only_stops_the_clock_and_their_own_words_start_it_again(held):
    t, got = start(held)
    for _ in range(12):  # a call: more than the whole pause, in gaps that are each shorter
        held.talking = True
        time.sleep(0.08)
        held.talking = False
        time.sleep(0.12)
    t.join(0.5)
    assert got["answer"] is True


def test_after_their_own_words_all_of_the_pause_is_left(held):
    t, got = start(held)
    time.sleep(0.15)
    held.talking = True
    time.sleep(0.1)
    held.spoke, ended = time.monotonic(), time.monotonic()
    held.talking = False
    t.join(2)
    assert got["answer"] is True and time.monotonic() - ended >= 0.38
