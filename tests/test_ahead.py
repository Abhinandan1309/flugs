"""Writing ahead of the screen, what buttons open, and a browser's own pop-ups."""
import dataclasses
import threading
import time

import pytest

from flugs import agent as agent_module
from flugs import ahead, win32
from flugs import executor as executor_module
from flugs.agent import Agent
from flugs.brain import read_short
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation, validate
from flugs.learned import Learned
from flugs.uia import Element
from flugs.win32 import Window

APP = Window(7, "Orders", "x", 1, "orders.exe")


def el(i, kind, name, at=0, **k):
    return Element(i, kind, name, (100, 60 * i + at, 300, 60 * i + 40 + at), **k)


def view(*elements, window=APP):
    return Observation(window, [window], list(elements), (0, 0), (1000, 1000), worded=True)


def test_short_and_long_forms():
    assert read_short('click "Save as"') == {"do": "click", "on": "Save as"}
    assert read_short('wait "Saved"') == read_short('wait for "Saved"') == {"do": "wait", "for": "Saved"}
    assert ahead.by_name({"do": "click", "on": "Save", "id": 3}) == "" and ahead.by_name({"do": "type", "on": "x"}) == ""
    with pytest.raises(ActionFailed):
        validate({"do": "wait"})
    with pytest.raises(ActionFailed):
        validate({"do": "click", "on": "Save"})  # without a view to find it in, it can't be carried out


def test_picks_only_what_is_clear():
    names = [el(1, "button", "Save As… (F12)"), el(2, "edit", "File name:"), el(3, "button", "Open"), el(4, "listitem", "Open"),
             el(5, "text", "Print")]
    assert ahead.pick("save as", names).id == 1 and ahead.pick("File name", names).id == 2
    assert ahead.pick("Print", names) is None and ahead.pick("Save", names) is None
    with pytest.raises(ActionFailed, match="2 controls"):
        ahead.pick("open", names)


class Brain:
    """Gives these replies, one for each time it is asked."""
    finish = "stop"

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), 0

    def stream(self, messages, careful=False):
        self.asked += 1
        yield self.replies.pop(0) if self.replies else '{"do":"done","text":"ok"}\n'


def play(monkeypatch, brain, screens, act):
    """Runs one request. `screens(now)` gives the view, `act(action, obs)` carries a step out."""
    for part, answer in (("foreground", lambda: 7), ("is_own", lambda h: False), ("locked", lambda: False)):
        monkeypatch.setattr(agent_module.win32, part, answer)
    said = []
    a = Agent(Settings(send_images=False, instant=False), lambda k, v=None: said.append((k, v)))
    a.watcher.version, a.watcher.last_change = 3, 0.0

    def run(action, obs):
        validate(action)
        return act(action, obs)
    monkeypatch.setattr(a.watcher, "settled", lambda since, timeout=1.5: time.monotonic() - a.watcher.last_change > 0.05)
    monkeypatch.setattr(a.watcher, "first_look", lambda since, still=0: None)
    shown = {}

    def look(since=0.0):
        v = screens()
        if shown.get("last") not in (None, v.elements):
            a.watcher.last_change = time.monotonic()  # as the real watcher would notice
        shown["last"] = v.elements
        return dataclasses.replace(v, since=since, version=a.watcher.version)
    monkeypatch.setattr(a, "_observe", lambda since=0.0, picture=True, text=False: look(since))
    monkeypatch.setattr(a.executor, "run", run)
    a._inbox = ["do it"]
    t = threading.Thread(target=a._task, args=(brain,), daemon=True)
    t.start()
    t.join(12)
    assert not t.is_alive()
    return a, said


def test_goes_on_through_windows_it_has_not_seen(monkeypatch):
    done, opened = [], {}
    first, dialog, saved = view(el(1, "button", "Save")), view(el(9, "edit", "File name"), el(4, "button", "OK")), view(el(2, "text", "Saved to disk"))

    def screens():
        if "OK" in done:
            return saved if time.monotonic() - opened["OK"] > 0.15 else dialog
        return dialog if "Save" in done and time.monotonic() - opened["Save"] > 0.2 else first

    def act(action, obs):
        name = obs.by_id[action["id"]].name if "id" in action else action["text"]
        opened[name] = time.monotonic()
        done.append(name)
        return "ok"
    brain = Brain('{"do":"click","id":1}\n{"do":"click","on":"File name"}\n{"do":"type","text":"plan"}\n{"do":"click","on":"OK"}\n'
                  '{"do":"wait","for":"Saved"}\n{"do":"done","text":"Saved."}\n')
    a, said = play(monkeypatch, brain, screens, act)
    assert done == ["Save", "File name", "plan", "OK"] and ("done", "Saved.") in said
    assert brain.asked == 1, "the words it said would prove it came up, so nobody has to look again"
    assert a.guessed_right == 3 and not a.guessed_wrong


def test_a_wrong_guess_stops_everything_after_it(monkeypatch):
    done = []
    brain = Brain('{"do":"click","id":1}\n{"do":"click","on":"Next page"}\n{"do":"type","text":"lost"}\n')
    a, _ = play(monkeypatch, brain, lambda: view(el(1, "button", "Save")), lambda action, obs: done.append(action["do"]) or "ok")
    assert done == ["click"] and a.guessed_wrong == 1 and any("did not appear" in h for h in a.history)


def test_the_same_next_button_needs_a_new_page(monkeypatch):
    """The old “Next” is still there for a moment. Clicking it again would skip a page, or send a form twice."""
    page, clicks = {"n": 1, "at": 0.0}, []

    def screens():
        n = page["n"] - (time.monotonic() - page["at"] < 0.3 and page["n"] > 1)
        return view(el(1, "button", "Next"), el(2, "text", f"Page {n}"))

    def act(action, obs):
        clicks.append(next(e.name for e in obs.elements if e.kind == "text"))
        page.update(n=page["n"] + 1, at=time.monotonic())
        return "ok"
    brain = Brain('{"do":"click","id":1}\n{"do":"click","on":"Next"}\n{"do":"click","on":"Next"}\n')
    play(monkeypatch, brain, screens, act)
    assert clicks == ["Page 1", "Page 2", "Page 3"]


def test_nothing_after_open_uses_old_ids(monkeypatch):
    done = []
    brain = Brain('{"do":"open","target":"Notepad"}\n{"do":"click","id":1}\n')
    play(monkeypatch, brain, lambda: view(el(1, "button", "Delete")), lambda action, obs: done.append(action["do"]) or "ok")
    assert done == ["open"]


def test_learns_what_a_button_opens(tmp_path):
    file = tmp_path / "learned.json"
    m = Learned(file)
    before = [el(1, "button", "File"), el(2, "link", "Ravi's receipt")]
    m.clicked(APP, before[0], before)
    m.looked(APP, [*before, el(3, "menuitem", "Save As"), el(4, "menuitem", "Print"), el(5, "link", "Private letter"),
              el(6, "listitem", "Asha Nair"), el(7, "edit", "Card number", value="4111"), el(8, "menuitem", "Receipt 20931"),
              el(9, "edit", "PIN", password=True), el(10, "tab", "Salary letter.docx")])
    m.looked(APP, [el(9, "button", "Unrelated")])  # only the first view after the click counts
    m.save()
    again = Learned(file)
    lines = again.tell(APP, before)
    assert lines[1] == "“File” opens: Save As, Print, Card number"
    raw = file.read_text("utf-8")
    assert not any(x in raw for x in ("Private", "Asha", "4111", "20931", "PIN", "Ravi", "Unrelated", "Salary"))
    assert again.tell(APP, [el(1, "button", "Edit")]) == [] and again.tell(Window(8, "x", "x", 2, "other.exe"), before) == []
    again.forget()
    assert not file.exists() and Learned(file).apps == {}
    file.write_text("{broken", "utf-8")
    assert Learned(file).apps == {}
    file.write_text('["x"]', "utf-8")
    assert Learned(file).apps == {}


def test_links_and_rows_are_not_learnt_from():
    m = Learned(None)
    m.clicked(APP, el(1, "link", "Salary letter"), [])
    m.looked(APP, [el(2, "button", "Download")])
    assert m.apps == {}


@pytest.fixture
def popup(monkeypatch):
    """A browser's own pop-up (window 50) hangs over a text box on the page (window 7)."""
    page = Window(7, "Form - Edge", "Chrome_WidgetWin_1", 1, "msedge.exe")
    ex = Agent(Settings(), lambda *a: None).executor
    state = {"over": 50, "pressed": [], "focus": True, "in": [el(1, "button", "Saved info")]}
    fake = executor_module.win32
    monkeypatch.setattr(fake, "window_at", lambda x, y: state["over"])
    monkeypatch.setattr(fake, "is_browser", lambda h: True)
    monkeypatch.setattr(fake, "pid_of", lambda h: 1)
    monkeypatch.setattr(fake, "foreground", lambda: 7)
    monkeypatch.setattr(fake, "window_rect", lambda h: (0, 0, 1000, 1000) if h == 7 else (100, 100, 300, 200))
    monkeypatch.setattr(fake, "describe", lambda h: page if h == 7 else dataclasses.replace(page, hwnd=50, title=state.get("title", "")))

    def press(keys):
        state["pressed"].append(keys)
        state["over"] = 7
    monkeypatch.setattr(fake, "press", press)
    team = el(2, "edit", "Team")
    monkeypatch.setattr(ex.inspector, "at", lambda x, y: state["in"])
    monkeypatch.setattr(ex.inspector, "inside", lambda h: state.get("inside", []))
    monkeypatch.setattr(ex.inspector, "focus", lambda h, e: state["focus"])
    monkeypatch.setattr(ex.inspector, "focused", lambda: [team])
    return ex, state, view(team, window=page), team


def test_a_covered_text_box_gets_the_cursor_without_a_click(popup):
    ex, state, obs, team = popup
    assert ex._uncover(*team.center, obs, team, True) is True and state["pressed"] == []


def test_otherwise_the_popup_is_closed_first(popup):
    ex, state, obs, team = popup
    state["focus"] = False
    assert ex._uncover(*team.center, obs, team, True) is False and state["pressed"] == ["esc"]


@pytest.mark.parametrize("change", [{"over": 7}, {"title": "Another window"}, {"in": [el(2, "edit", "Team")]},
                                    {"inside": [el(5, "edit", "Team")]}])
def test_escape_is_only_for_popups_in_the_way(popup, change):
    ex, state, obs, team = popup
    state.update(change, focus=False)
    assert ex._uncover(*team.center, obs, team, True) is False and state["pressed"] == []


def test_only_what_the_button_itself_brought_up_is_learnt():
    save = el(1, "button", "Later")
    for window in (Window(9, "", "Shell_TrayWnd", 3, "explorer.exe"), Window(9, "x", "x", 3, "other.exe")):
        m = Learned(None)
        m.clicked(APP, save, [save])
        m.looked(window, [el(2, "button", "Start"), el(3, "button", "Search")])
        assert m.apps == {}
    files = Window(9, "Docs", "CabinetWClass", 3, "explorer.exe")
    m = Learned(None)
    m.clicked(files, save, [save])
    m.looked(Window(5, "", "Progman", 3, "explorer.exe"), [el(2, "button", "Start")])
    assert m.apps == {}


def test_page_titles_are_not_kept_readable():
    page = Window(9, "Asha Nair salary letter - Microsoft Edge", "x", 3, "msedge.exe")
    m, b = Learned(None), el(1, "button", "Share")
    m.clicked(page, b, [b])
    m.looked(page, [b, el(2, "button", "Copy link")])
    assert m.tell(page, [b])[1] == "“Share” opens: Copy link" and "salary" not in str(m.apps).lower()


@pytest.mark.parametrize("kind", ["listitem", "menuitem", "other"])
def test_an_open_drop_down_list_is_never_closed_on_the_way_to_its_own_choice(popup, kind):
    """It is a window of its own too. Closing it once sent the click to the file button underneath."""
    ex, state, obs, team = popup
    state["focus"] = False
    two = el(3, kind, "Two")
    assert ex._uncover(*two.center, obs, two, True) is False and state["pressed"] == []


@pytest.mark.parametrize("under, stops", [([("button", "Choose File")], True), ([("edit", "Notes")], True),
                                          ([("text", "Two"), ("listitem", "Two")], False), ([("listitem", "Two (2)")], False),
                                          ([("other", "")], False)])
def test_a_choice_whose_list_has_closed_is_not_clicked_through(popup, monkeypatch, under, stops):
    ex, state, obs, team = popup
    two = el(3, "listitem", "Two")
    obs = view(two, window=obs.window)
    chain = [el(9, k, n) for k, n in under]
    monkeypatch.setattr(ex, "_make_way", lambda *a: None)
    monkeypatch.setattr(ex, "_uncover", lambda *a: False)
    monkeypatch.setattr(ex, "_ours_at", lambda x, y: [])
    monkeypatch.setattr(ex, "_guard_point", lambda x, y: (obs.window, chain))

    class Reached(Exception):
        pass

    def reached(*a):
        raise Reached
    monkeypatch.setattr(executor_module.safety, "check_click", reached)
    with pytest.raises(ActionFailed if stops else Reached):
        ex._do_click({"do": "click", "id": 3}, obs)


@pytest.mark.parametrize("chain", [[("button", "Yes")], [("text", "Yes"), ("button", "Yes")], [("other", ""), ("text", "Yes"), ("button", "Yes")],
                                   [("text", "Yes")], [("other", "")]])
def test_yes_is_checked_however_windows_reports_the_button(popup, monkeypatch, chain):
    ex, state, obs, team = popup
    yes = el(3, "button", "Yes")
    obs = view(yes, window=obs.window)
    monkeypatch.setattr(ex, "_make_way", lambda *a: None)
    monkeypatch.setattr(ex, "_uncover", lambda *a: False)
    monkeypatch.setattr(ex, "_ours_at", lambda x, y: [])
    monkeypatch.setattr(ex, "_guard_point", lambda x, y: (obs.window, [el(9, k, n) for k, n in chain]))
    monkeypatch.setattr(ex.inspector, "question", lambda *a: ("Do you want to replace it?", True))
    asked = []

    class Asked(Exception):
        pass

    def ask(what, rect=None):
        asked.append(what)
        raise Asked
    monkeypatch.setattr(ex, "_ask", ask)
    try:
        ex._do_click({"do": "click", "id": 3}, obs)
    except (Asked, ActionFailed):
        pass
    assert not asked or asked[0], "it would have clicked Yes without asking"


def test_a_page_that_has_not_arrived_yet_is_told_from_one_that_has():
    tool = el(1, "button", "Refresh")
    assert ahead.blank_page([tool, el(2, "document", "")])
    assert not ahead.blank_page([tool])  # not a browser
    assert not ahead.blank_page([tool, el(2, "document", "Travel claim 2 of 4")])
    assert not ahead.blank_page([el(2, "document", "Shop"), el(3, "document", "")])  # a frame inside a page


@pytest.mark.parametrize("rescued", [True, False])
def test_a_lost_click_on_a_text_box_is_put_right_once_and_never_typed_into_the_wrong_one(monkeypatch, rescued):
    city, date = el(1, "edit", "City"), el(2, "edit", "Travel date")
    state, tried = {"at": city}, []

    class Page:
        def focused(self):
            return [state["at"]]

        def focus(self, hwnd, want):
            tried.append(want.name)
            state["at"] = date if rescued else city
            return rescued
    ex = executor_module.Executor(Page(), None, None, None, lambda: None)
    obs = view(city, date)
    monkeypatch.setattr(executor_module.win32, "is_browser", lambda hwnd: True)
    monkeypatch.setattr(ex, "_front", lambda o: obs.window)
    ex._clicked, ex._aimed = time.monotonic(), date

    class Typing(Exception):
        pass

    def typing(*a, **k):
        raise Typing
    for name in ("check_type", "is_shell", "check_submit", "is_messaging"):
        if hasattr(executor_module.safety, name):
            monkeypatch.setattr(executor_module.safety, name, typing)
    with pytest.raises(Typing if rescued else ActionFailed):
        ex._do_type({"do": "type", "text": "4 January"}, obs)
    assert tried == ["Travel date"]
