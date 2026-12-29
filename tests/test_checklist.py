"""The steps of a long job, as the person sees them."""
import pytest
from PySide6.QtWidgets import QApplication

from flugs.agent import IDLE, WORKING
from flugs.plan import Plan
from tests.test_window import ui  # noqa: F401

STEPS = ["Find the receipt", "Fill in the dates", "Check the total <b>5%</b>"]


def told(ui, **action):
    ui.agent.plan.apply(action)
    ui._on_event("plan", ui.agent.plan.count)


@pytest.fixture
def busy(ui):  # noqa: F811
    ui.show()
    ui.agent.state = WORKING
    ui._show_state(WORKING)
    ui._open_box(False)
    return ui


def test_a_new_plan_shows_for_a_moment_and_then_makes_room(busy):
    told(busy, steps=STEPS)
    assert not busy.todo.isHidden() and all(s in busy.todo.text() for s in STEPS[:2])
    busy.glance.stop()
    busy._show_todo()
    assert busy.todo.isHidden()
    told(busy, done=[1])  # a tick doesn't bring it back
    assert busy.todo.isHidden()


def test_a_click_on_the_bar_shows_what_is_done_and_what_is_next(busy):
    told(busy, steps=STEPS, done=[1])
    busy.glance.stop()
    busy._toggle_box()
    rows = busy.todo.text().split("<br>")
    assert "✓" in rows[0] and "→" in rows[1] and "•" in rows[2]
    assert "&lt;b&gt;5%" in rows[2]  # what the model writes is only words
    busy._toggle_box()
    assert busy.todo.isHidden()


def test_the_bar_names_the_step_it_is_on(busy):
    busy._title = "Send the receipt"
    told(busy, steps=STEPS)
    assert busy.job.toolTip().endswith("1 of 3") and "Find the receipt".startswith(busy.job.text().rstrip("…"))
    told(busy, done=[1])
    assert busy.job.toolTip().endswith("2 of 3") and "Fill in the dates".startswith(busy.job.text().rstrip("…")) and not busy.status.text()


def test_without_a_plan_nothing_is_different(busy):
    busy._title = "Send the receipt"
    busy._show_pill()
    busy._toggle_box()
    assert "Send the receipt".startswith(busy.job.text().rstrip("…")) and busy.todo.isHidden()


def test_it_is_gone_when_the_job_is_over_or_something_needs_the_place(busy):
    told(busy, steps=STEPS)
    busy._tell("The connection was lost")
    assert busy.todo.isHidden()
    busy._put_message_away()
    assert not busy.todo.isHidden()
    busy.agent.state = IDLE
    busy._show_state(IDLE)
    assert busy.todo.isHidden()


def test_a_very_long_plan_shows_the_part_it_is_on(busy):
    told(busy, steps=[f"Row {n}" for n in range(1, 31)], done=list(range(1, 16)))
    text = busy.todo.text()
    assert "Row 16" in text and "Row 30" not in text and "13 finished before" in text and "8 more after that" in text


def test_the_activity_log_tells_what_became_of_the_plan():
    plan, lines = Plan(), []
    for action in ({"steps": STEPS[:2]}, {"done": [1]}, {"add": ["Tell Asha"]}, {"drop": [2]}, {"undo": [1]}):
        before = [tuple(s) for s in plan.steps]
        plan.apply(action)
        lines += plan.news(before)
    assert lines == ["Plan: 1. Find the receipt  2. Fill in the dates", "Step finished: Find the receipt", "Added to the plan: Tell Asha",
                     "Taken out of the plan: Fill in the dates", "Not finished after all: Find the receipt"]
