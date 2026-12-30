"""A press on a button that has no effect, at the end of a reply that filled in boxes: the model has to hear of it."""
from types import SimpleNamespace

import numpy as np
import pytest

from flugs.outcome import Press
from flugs.uia import Element
from tests.whole_app import App, Pc, Thing, act, running


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as start:
        yield start


def form(deaf: int):
    """A form whose button doesn't hear its first presses."""
    app = App(5, "New joiner", "notes.exe", [Thing("edit", "Full name", (0, 100, 600, 140)), Thing("edit", "Email", (0, 200, 600, 240)), Thing("button", "Add joiner", (0, 300, 200, 340))])
    heard = []

    def add():
        heard.append(1)
        if len(heard) > deaf:
            app.things.append(Thing("text", "Joiner added", (0, 400, 300, 430)))
    app["Add joiner"].does = add
    return app, heard


FILL = act({"do": "click", "id": 1}, {"do": "type", "text": "Leah Thomas"}, {"do": "click", "id": 2}, {"do": "type", "text": "leah@library.example"}, {"do": "click", "id": 3}, {"do": "look"})


@pytest.mark.parametrize("deaf", [1, 0])
def test_a_press_without_effect_after_filled_boxes_is_said(start, deaf):
    app, heard = form(deaf)
    desk = start(Pc(app), [FILL, act({"do": "done", "text": "Added."})])
    desk.ask("add Leah Thomas as a new joiner")
    told = "\n".join(desk.agent.history)
    print(told)
    assert desk.agent._came_of.unheard == bool(deaf) and not (deaf and desk.agent._all_shown(["leah thomas"], desk.agent._looking))
    assert ("click on “Add joiner”, nothing else" in told) == bool(deaf)


def quiet(change=None, value="Leah", state="", elements=None, used=()):
    before = np.full((400, 600), 200, np.uint8)
    after = before.copy()
    after[95:125, 5:205] = 120  # the button lights up
    after[48:72, 0:302] = 90  # the frame of the box goes
    if change:
        l, t, r, b = change
        after[t:b, l:r] = 30
    button, box = Element(3, "button", "Add joiner", (20, 200, 400, 240)), Element(2, "edit", "Email", (10, 100, 600, 140), value="Leah")
    now = SimpleNamespace(grey=after, origin=(0, 0), elements=elements if elements is not None else [
        Element(3, "button", "Add joiner", (20, 200, 400, 240), state=state), Element(2, "edit", "Email", (10, 100, 600, 140), value=value)])
    return Press(before, button, box, used).quiet(now)


def test_the_glow_of_the_button_and_the_frame_of_the_box_are_no_answer():
    assert quiet()


def test_a_list_that_shows_its_new_choice_only_now_is_none_either():
    late = {"change": (10, 250, 200, 270)}
    assert not quiet(**late) and quiet(**late, used=[Element(4, "combobox", "Department", (20, 500, 400, 540))])


@pytest.mark.parametrize("how", [{"change": (50, 200, 160, 215)}, {"value": ""}, {"state": "pressed"}, {"elements": []}])
def test_a_message_an_emptied_box_or_another_state_is_one(how):
    assert not quiet(**how)
