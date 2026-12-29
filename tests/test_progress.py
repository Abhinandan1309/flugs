"""It must not call a task done unseen, nor go round in circles. Both without slowing down the ordinary case."""
import dataclasses
import json
import time

import numpy as np
import pytest

from flugs import agent as agent_module
from flugs import win32
from flugs.agent import Agent
from flugs.config import Settings
from flugs.executor import ActionFailed, Observation
from flugs.uia import Element

GREY = np.full((32, 48), 200, np.uint8)


def screen(title="Notes", controls=("Save", "Close"), small=GREY, cls="x"):
    window = win32.Window(7, title, cls, 1, "notes.exe")
    return Observation(window, [], [Element(i, "button", n, (0, 20 * i, 50, 20 * i + 15)) for i, n in enumerate(controls, 1)],
                       (0, 0), (1000, 1000), None, 3, 0.0, (), small)


class Brain:
    """Gives the prepared replies one by one, then keeps repeating the last."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), 0

    def stream(self, messages, careful=False):
        self.asked += 1
        actions = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        yield "\n".join(json.dumps(a) for a in actions)


DONE = {"do": "done", "text": "Finished."}
LOOK = {"do": "look"}
SAVE = {"do": "click", "id": 1}


@pytest.fixture
def run(monkeypatch):
    """run(brain, screens, results) carries out one task and returns the agent and everything it told the window."""
    def go(brain, screens=(screen(),), result=lambda action: "ok", ask="write a note", **settings):
        said = []
        a = Agent(Settings(**{"pointer_speed": "fast", **settings}), lambda kind, value=None: said.append((kind, value)))  # no rests between steps
        for part, answer in (("foreground", lambda: 7), ("is_own", lambda h: False), ("locked", lambda: False)):
            monkeypatch.setattr(agent_module.win32, part, answer)
        for part, answer in (("first_look", lambda since, still=0: None), ("settled", lambda since: True)):
            monkeypatch.setattr(a.watcher, part, answer)
        a.watcher.version = 3
        shown = list(screens)
        monkeypatch.setattr(a, "_observe", lambda since=0.0: dataclasses.replace(shown.pop(0) if len(shown) > 1 else shown[0]))
        tried = []

        def act(action, obs):
            tried.append(action)
            answer = result(action)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(a.executor, "run", act)
        a._inbox = [ask]
        a._task(brain)
        a.tried = tried
        return a, said
    return go


def finals(said, kind="done"):
    return [value for k, value in said if k == kind]


# ---------------------------------------------------------------- done

def test_done_right_after_acting_is_checked_once(run):
    brain = Brain([SAVE, DONE], [DONE])
    a, said = run(brain)
    assert brain.asked == 2 and finals(said) == ["Finished."]
    assert any("CHECK before you finish" in line for line in a.history)


def test_a_result_that_was_seen_costs_nothing_extra(run):
    brain = Brain([SAVE, LOOK], [DONE])
    a, said = run(brain)
    assert brain.asked == 2 and a.checked == 0 and finals(said) == ["Finished."]


def test_an_answer_without_any_action_is_not_checked(run):
    brain = Brain([DONE])
    a, _ = run(brain)
    assert brain.asked == 1 and a.checked == 0


def test_scrolling_needs_no_check(run):
    brain = Brain([{"do": "scroll", "amount": 5}, DONE])
    run(brain)
    assert brain.asked == 1


def test_the_check_lets_a_mistake_be_put_right(run):
    brain = Brain([SAVE, DONE], [{"do": "key", "keys": "ctrl+s"}, LOOK], [DONE])
    a, said = run(brain)
    assert [x["do"] for x in a.tried] == ["click", "key"] and finals(said) == ["Finished."]


def test_done_after_a_failure_is_doubted_once(run):
    brain = Brain([SAVE], [DONE])
    a, said = run(brain, result=lambda x: ActionFailed("it is gone"))
    assert brain.asked == 3 and a.checked == 1 and finals(said) == ["Finished."]


def test_unsaved_changes_are_noticed_and_in_the_end_reported(run):
    brain = Brain([{"do": "key", "keys": "ctrl+s"}, LOOK], [DONE])
    a, said = run(brain, screens=[screen("● price.py - Visual Studio Code")])
    assert a.checked == 2 and "unsaved" in finals(said, "info")[0]


def test_unsaved_changes_do_not_matter_when_nobody_asked_to_save(run):
    brain = Brain([SAVE, LOOK], [DONE])
    a, said = run(brain, screens=[screen("*notes - Notepad")])
    assert a.checked == 0 and not finals(said, "info")


def test_a_window_still_asking_something_is_noticed(run):
    brain = Brain([SAVE, LOOK], [DONE])
    a, _ = run(brain, screens=[screen(), screen("Confirm Save As", ("Yes", "No"), cls="#32770")])
    assert a.checked == 1


def test_a_long_task_is_compared_with_the_request(run):
    brain = Brain(*[[{"do": "type", "text": f"line {i}"}, LOOK] for i in range(11)], [DONE])
    a, _ = run(brain, screens=[screen(title=f"page {i}") for i in range(12)])
    assert a.checked == 1 and any("compare each thing" in line for line in a.history)


def test_the_check_can_be_switched_off(run):
    brain = Brain([SAVE, DONE])
    run(brain, check_work=False)
    assert brain.asked == 1


def test_a_model_that_always_acts_before_saying_done_still_ends(run):
    brain = Brain([SAVE, DONE])
    a, said = run(brain, screens=[screen(title=str(i)) for i in range(30)])
    assert brain.asked == 3 and finals(said) == ["Finished."]


# ---------------------------------------------------------------- stuck

def test_a_step_that_keeps_failing_ends_in_a_question(run):
    a, said = run(Brain([SAVE]), result=lambda x: ActionFailed("nothing there"))
    # four tries, then another way by itself, and only after that a question
    assert len(a.tried) == 8 and sum("STUCK" in line for line in a.history) == 3
    assert "click “Save”" in finals(said, "ask")[0]
    assert finals(said, "question")[0]["options"] == ["Try another way", "Leave it"] and not finals(said)


def test_a_failing_step_is_recognised_after_its_number_changed(run):
    screens = [screen(controls=("Save", "Close")), screen(controls=("New", "Save", "Close"))] * 4
    replies = [[{"do": "click", "id": 1 + i % 2}] for i in range(8)]
    a, _ = run(Brain(*replies), screens=screens, result=lambda x: ActionFailed("nothing there"))
    assert len(a.tried) == 8


def test_a_working_step_between_failures_does_not_hide_them(run):
    """As in Paint: choosing the pencil always works, drawing the line never does."""
    a, _ = run(Brain([SAVE, {"do": "click", "id": 2}]),
               result=lambda x: ActionFailed("covered") if x["id"] == 2 else "clicked",
               screens=[screen(title=str(i)) for i in range(30)])
    assert sum(x["id"] == 2 for x in a.tried) == 8


def test_different_failures_in_a_row_end_too(run):
    replies = [[{"do": "find", "text": f"word {i}"}] for i in range(20)]
    a, said = run(Brain(*replies), result=lambda x: ActionFailed("not found"))
    assert len(a.tried) == 16 and finals(said, "ask")


def test_a_step_without_effect_is_noticed(run):
    a, said = run(Brain([SAVE, LOOK]))
    assert len(a.tried) == 12 and any("looks the same each time" in line for line in a.history) and finals(said, "ask")


def test_repeating_a_step_that_does_something_is_fine(run):
    screens = [screen(title=f"Slide {i}") for i in range(12)]
    a, said = run(Brain(*[[SAVE, LOOK]] * 11, [DONE]), screens=screens)
    assert len(a.tried) == 11 and not any("STUCK" in line for line in a.history) and finals(said)


def test_a_change_only_the_picture_shows_counts_as_change(run):
    pictures = []
    for i in range(12):
        small = GREY.copy()
        small[5, i] = 90
        pictures.append(screen(small=small))
    a, _ = run(Brain(*[[SAVE, LOOK]] * 11, [DONE]), screens=pictures)
    assert not any("STUCK" in line for line in a.history)


def test_the_same_step_many_times_in_one_go_is_meant(run):
    a, _ = run(Brain([SAVE] * 9 + [LOOK], [DONE]))
    assert len(a.tried) == 9 and not any("STUCK" in line for line in a.history)


def test_nobody_is_asked_twice_after_saying_no(run):
    a, said = run(Brain([SAVE]), result=lambda x: ActionFailed("the user did not allow this. Do not try it another way"))
    assert len(a.tried) == 1 and finals(said, "ask")


def test_new_words_start_the_count_afresh(run):
    a, _ = run(Brain([SAVE]), result=lambda x: ActionFailed("nothing there"))
    a._inbox = ["try the other one"]
    a._take_messages()
    assert not a.progress.failures and not a.progress.refused


def test_the_small_picture_costs_next_to_nothing():
    from PIL import Image

    from flugs.screen import thumbnail
    frame = Image.effect_noise((1920, 1080), 60).convert("RGB")
    begun = time.perf_counter()
    for _ in range(20):
        small = thumbnail(frame, (-8, -8, 1928, 1040))
    assert small.shape == (32, 48) and (time.perf_counter() - begun) / 20 < 0.02
    print("ms", (time.perf_counter() - begun) * 50)


def test_the_first_answer_is_not_lost_in_the_check(run):
    brain = Brain([SAVE, {"do": "done", "text": "The page says Received!"}], [DONE])
    a, _ = run(brain)
    assert any("CHECK before you finish" in line and "The page says Received!" in line for line in a.history)


def test_after_a_no_there_is_nothing_to_check(run):
    brain = Brain([SAVE], [DONE])
    a, said = run(brain, result=lambda x: ActionFailed("the user did not allow this"))
    assert brain.asked == 2 and a.checked == 0 and finals(said) == ["Finished."]


def test_the_person_hears_about_a_question_left_open(run):
    a, said = run(Brain([SAVE, LOOK], [DONE]), screens=[screen("Confirm Save As", ("Yes", "No"), cls="#32770")])
    assert "Confirm Save As" in finals(said, "info")[0]


def test_going_to_and_fro_between_two_windows_is_a_circle_too():
    from flugs.progress import Progress
    p, a, b = Progress(), screen("Chat"), screen("Tickets")
    step, told = {"do": "switch", "window": 2}, []
    for i in range(12):
        told.append(p.worked(step, dataclasses.replace(b if i % 2 else a)))
    assert [i for i, (text, _) in enumerate(told) if "to and fro" in text] == [5, 6]
    assert next(i for i, (_, stop) in enumerate(told) if stop) == 11


def test_coming_back_to_a_screen_is_fine_while_new_things_appear():
    from flugs.progress import Progress
    p, step = Progress(), {"do": "switch", "window": 2}
    for i in range(40):  # copies one row after another from one window to the other
        assert p.worked(step, screen(f"Sheet, row {i}") if i % 2 else screen("List")) == ("", False), i


def test_an_answer_to_i_am_stuck_goes_on_with_everything_that_is_open(run):
    """The app asked, not the model. The plan and the other requests must still be there afterwards."""
    from flugs.agent import Agent
    seen, first = [], [{"do": "plan", "keep": ["The code is 4711"]}, {"do": "click", "id": 1}, {"do": "look"}]

    class Stubborn(Brain):
        def stream(self, messages, careful=False):
            seen.append(str(messages[-1]["content"]))
            return super().stream(messages, careful)
    a, said = run(Stubborn(first), result=lambda action: ActionFailed("greyed out"))
    assert a._asked and any(k == "question" and "because it's greyed out. How should I go on?" in v["text"] for k, v in said)
    assert a.plan.facts == ["The code is 4711"]


@pytest.mark.parametrize("there, text, cls, doubted", [
    (False, "{}", "#32770", True), (True, "{}", "#32770", False), (False, "{}", "x", False), (False, "stock.pdf", "#32770", False)])
def test_a_file_that_was_never_saved(tmp_path, monkeypatch, there, text, cls, doubted):
    from flugs import progress
    monkeypatch.setattr(progress, "FILE_WAIT", 0.1)
    file, p = tmp_path / "stock.pdf", progress.Progress()
    p.worked({"do": "type", "text": text.format(file)}, screen("Save Print Output As", cls=cls))
    p.worked({"do": "key", "keys": "enter"}, screen("Save Print Output As", cls=cls))
    if there:
        file.write_bytes(b"%PDF")
    assert ("there is no file" in p.doubt(screen("Company news"), [], "save this page")) is doubted
    assert ("can't find" in p.warning(screen("Company news"), "save this page")) is doubted


def test_a_file_that_is_still_being_written(tmp_path):
    import threading
    from flugs import progress
    file, p = tmp_path / "stock.pdf", progress.Progress()
    p.worked({"do": "type", "text": str(file)}, screen("Save as", cls="#32770"))
    threading.Timer(0.3, file.write_bytes, [b"%PDF"]).start()
    assert p.doubt(screen(), [], "save this page") == ""


def test_a_network_drive_is_not_waited_for(monkeypatch):
    from flugs import progress
    monkeypatch.setattr(progress, "on_this_pc", lambda file: False)
    p = progress.Progress()
    p.worked({"do": "type", "text": r"Q:\away\stock.pdf"}, screen("Save as", cls="#32770"))
    assert p.doubt(screen(), [], "save this page") == ""
