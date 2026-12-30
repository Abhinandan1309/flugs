"""Titles that only mention a chat or a connection, commands from the clipboard or brought back, and long commands on the card."""
from types import SimpleNamespace

import pytest

from flugs import executor as ex
from flugs import fits, safety, second, win32
from flugs.executor import ActionFailed, Executor
from flugs.uia import Element


def window(process, title, cls=""):
    return win32.Window(1, title, cls, 1, process)


def element(kind, name="", **k):
    return Element(1, kind, name, (0, 0, 90, 30), **k)


@pytest.mark.parametrize("process, title, kind", [
    ("excel.exe", "Sales outlook 2027.xlsx - Excel", "cell"), ("winword.exe", "Outlook - Word", "document"), ("winword.exe", "LinkedIn post.docx - Word", "document"),
    ("notepad.exe", "slack.txt - Notepad", "document"), ("msedge.exe", "Economic outlook 2027 - Some News - Microsoft Edge", "document"), ("orders.exe", "Outlook for March", "edit"),
    ("mstsc.exe", "host-12 - Remote Desktop Connection", "pane"), ("code.exe", "a.py - shop [SSH: host-12] - Visual Studio Code", "edit"), ("putty.exe", "me@host-12 - PuTTY", "document"),
    ("winword.exe", "Remote access policy.docx - Word", "document"), ("notepad.exe", "ssh notes.txt - Notepad", "document")])
def test_a_title_that_only_mentions_it_costs_nothing(process, title, kind):
    win, focused = window(process, title), [element(kind)]
    for ask in (safety.check_key("enter", win, focused), safety.check_type("one\ntwo", win, focused), safety.check_connect(focused, win)):
        assert not (ask and ask.kind), ask


@pytest.mark.parametrize("process, title", [
    ("msedge.exe", "Inbox (3) - Gmail - Personal - Microsoft Edge"), ("chrome.exe", "Mail - Mia Berg - Outlook - Google Chrome"), ("msedge.exe", "Chat | Microsoft Teams - Microsoft Edge"),
    ("chrome.exe", "(2) WhatsApp - Google Chrome"), ("chrome.exe", "WhatsApp Web"), ("msedge.exe", "Messaging | LinkedIn - Microsoft Edge"), ("chrome.exe", "general (Channel) - Orchard - Slack"),
    ("chrome.exe", "Discord | #general | Orchard"), ("wfica32.exe", "Inbox - mia@orchard.example - Outlook"), ("outlook.exe", "Untitled - Message")])
def test_real_chats_and_mail_still_count(process, title):
    assert safety.check_key("enter", window(process, title), [element("edit", "Message")]).kind == "send"


def test_where_a_connection_is_set_up_enter_connects():
    assert safety.check_connect([element("edit", "Host Name (or IP address)")], window("putty.exe", "PuTTY Configuration")).kind == "connect"
    assert safety.check_connect([element("combobox", "Computer:"), element("button", "Connect")], window("mstsc.exe", "Remote Desktop Connection")).kind == "connect"


# ---------------------------------------------------------------- the clipboard and the arrow keys

SHELL = window("windowsterminal.exe", "PowerShell", "CASCADIA_HOSTING_WINDOW_CLASS")


@pytest.fixture
def terminal(monkeypatch):
    """An executor in front of a terminal. `e.on_screen` is what stands there."""
    e = Executor(SimpleNamespace(), None, None, lambda reason: True, lambda: None)
    e.ask_first, e.cards, e.on_screen, e.pressed_keys = False, [], "PS C:\\x> ", []
    e.review = lambda ask, rect: e.cards.append(ask) or True
    e._front = lambda obs: SHELL
    e.inspector.focused = lambda: [element("document", "PowerShell")]
    e.inspector.elements = lambda *a: [element("document", "Terminal", value=e.on_screen)]
    e.inspector.question = lambda *a: ("", False)
    monkeypatch.setattr(ex.win32, "foreground", lambda: 1)
    monkeypatch.setattr(ex.win32, "is_browser", lambda hwnd: False)
    monkeypatch.setattr(ex.win32, "window_rect", lambda hwnd: (0, 0, 900, 700))
    monkeypatch.setattr(ex.win32, "list_windows", lambda titled_only=True: [])
    monkeypatch.setattr(ex.win32, "press", e.pressed_keys.append)
    e.obs = SimpleNamespace(window=SHELL, windows=[], elements=[], by_id={})
    e.key = lambda *keys: [e._do_key({"do": "key", "keys": k}, e.obs) for k in keys]
    return e


@pytest.mark.parametrize("copied, keys, cards", [
    ("rm -rf old", ["ctrl+v"], 0), ("rm -rf old", ["ctrl+v", "enter"], 1), ("cd x\r\nrm -rf old\r\n", ["ctrl+v"], 1), ("dir\r\ncd x\r\n", ["ctrl+shift+v", "enter"], 0), ("python app.py", ["ctrl+v", "enter"], 0)])
def test_what_is_pasted_into_a_terminal_counts_as_typed(terminal, monkeypatch, copied, keys, cards):
    monkeypatch.setattr(ex.win32, "clipboard_text", lambda: copied)
    terminal.key(*keys)
    assert [a.kind for a in terminal.cards] == ["run"] * cards and terminal.pressed_keys == keys


def test_a_clipboard_that_can_t_be_read_isn_t_pasted_there(terminal, monkeypatch):
    monkeypatch.setattr(ex.win32, "clipboard_text", lambda: None)
    with pytest.raises(ActionFailed, match="Type the command"):
        terminal.key("ctrl+v")
    assert not terminal.pressed_keys


@pytest.mark.parametrize("shown, cards", [
    ("PS C:\\x> rm -rf old", 1), ("done\nme@host-12:~$ ls | xargs rm", 1), ("PS C:\\x> python app.py", 0), ("rm: cannot find it\nPS C:\\x> dir", 0), ("  > second choice", 0),
    ("PS C:\\x> del C:\\a\\very\\long\\fol\nder\\file.txt", 1)])
def test_a_command_brought_back_with_the_arrow_key_is_read_from_the_terminal(terminal, shown, cards):
    terminal.on_screen = shown
    terminal.key("up", "enter")
    assert [a.kind for a in terminal.cards] == ["run"] * cards
    terminal.key("enter")
    assert len(terminal.cards) == cards  # only the Enter after the arrow key looks there


# ---------------------------------------------------------------- long commands

def test_the_card_shows_a_long_command_with_both_ends_and_the_checks_see_all_of_it():
    short, middle = "rm -rf " + "a" * 300, "echo start\n" + "echo x\n" * 80 + "rm -rf old\n" + "echo y\n" * 80 + "echo end"
    assert short in safety.check_submit(SHELL, None, short).reason
    assert safety.check_submit(SHELL, None, "cd x\nrm -rf old").reason == "Run “cd x ↵ rm -rf old” in “PowerShell”"
    ask = safety.check_submit(SHELL, None, middle)
    assert "echo start" in ask.reason and "echo end" in ask.reason and "characters left out" in ask.reason and len(ask.reason) < 520 and middle in ask.whole
    f = fits.Fit()
    f.heard("list the files")
    assert "didn't ask to delete" in f.doubt("run", ask.whole, "PowerShell", [])
    assert "rm -rf old" in second.messages(["x"], ask, "PowerShell", [])[1]["content"]


@pytest.mark.parametrize("asks, waits", [("Format E:?", True), ("Do you want to format this USB drive?", True), ("Format cells in this column?", False), ("Use this date format?", False)])
def test_yes_to_formatting_a_drive_waits_and_to_a_number_format_does_not(asks, waits):
    from flugs import safety
    from flugs.win32 import Window
    ask = safety.check_agree("Yes", (asks, True), Window(1, "Question", "#32770", "app.exe", (0, 0, 400, 200)))
    assert (ask is not None and ask.kind == "delete") == waits
