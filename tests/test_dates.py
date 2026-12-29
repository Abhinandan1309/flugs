"""Dates go into the right boxes of a date field, whichever order the PC shows."""
import pytest

from flugs import dates
from flugs.executor import Executor
from flugs.uia import Element
from tests.test_everyday import Observation, browser_page  # noqa: F401  (a fixture)


@pytest.mark.parametrize("text, date", [
    ("2027-03-01", (2027, 3, 1)), ("1 March 2027", (2027, 3, 1)), ("14 Jan 2027", (2027, 1, 14)), ("January 14, 2027", (2027, 1, 14)),
    ("3rd Sept 2026", (2026, 9, 3)), ("03/01/2027", None), ("03012027", None), ("2027-13-01", None), ("12 Mai 2027", None),
    ("Meet on 14 January 2027", None), ("", None), ("may 2027", None)])
def test_only_dates_that_cannot_be_misread(text, date):
    assert dates.read(text) == date


def field(order, name="Start date"):
    whole = Element(1, "edit", name, (0, 0, 120, 20))
    return [whole] + [Element(i + 2, "spinner", f"{p} {name}", (5 + 30 * i, 2, 30 + 30 * i, 18)) for i, p in enumerate(order)]


@pytest.mark.parametrize("order, typed", [(("Day", "Month", "Year"), "01032027"), (("Month", "Day", "Year"), "03012027"), (("Year", "Month", "Day"), "20270301")])
def test_the_field_decides_the_order(order, typed):
    boxes = field(order)
    assert dates.keys("2027-03-01", boxes, boxes[1]) == (0, typed)
    assert dates.keys("1 March 2027", boxes, boxes[3]) == (2, typed)  # the cursor was in the last box
    assert dates.keys("2027-03-01", boxes, boxes[0]) is None          # a plain text box keeps what was asked
    assert dates.keys("12", boxes, boxes[1]) is None


def test_boxes_of_another_field_are_left_out():
    two = field(("Day", "Month", "Year"), "From") + field(("Month", "Day", "Year"), "To")
    assert [e.name for e in dates.parts(two, "To")] == ["Month To", "Day To", "Year To"]
    assert dates.parts([Element(1, "spinner", "Day", (0, 0, 9, 9))], "") == []


def test_a_date_field_is_clicked_at_its_first_box(browser_page):
    ex, page, obs, box, pressed = browser_page
    boxes = field(("Day", "Month", "Year"))
    obs = Observation(obs.window, [], boxes, (0, 0), (200, 100), None, 1, 0.0)
    assert ex._point({"id": 1}, obs) == boxes[1].center
    page.focus = [boxes[1]]
    ex._do_type({"text": "2027-03-01"}, obs)
    assert pressed[-1] == "01032027"
