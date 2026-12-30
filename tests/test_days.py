"""The day someone asks for, and the day that was chosen."""
from datetime import date

import pytest

from flugs import dates

SUNDAY = date(2026, 12, 27)


@pytest.mark.parametrize("request_, answer, wrong", [
    ("book 2 tickets for Dune tomorrow", "Booked 2 tickets, today, 27 Dec 2026, 7:25 PM, seats D03 and D04", True),
    ("book 2 tickets for Dune tomorrow", "Two tickets for Monday 28 December, 7:25 PM", False),
    ("book 2 tickets for Dune tomorrow", "Two tickets for tomorrow at 7:25 PM", False),
    ("book a table on the 3rd of January", "Table booked for January 4", True),
    ("book a table on 3 January", "Table booked for Jan 3rd", False),
    ("set up a call with Asha on Friday", "The call is on 1 January at 10", False),
    ("set up a call with Asha next Friday", "The call is on 8 January at 10", False),
    ("set up a call with Asha on Friday", "The call is on 30 December", True),
    ("book a cab for the day after tomorrow", "Cab booked for 29 Dec", False),
    ("book 2 tickets for Dune", "Two tickets for 27 Dec", False),  # no day was asked for
    ("book 2 tickets for Dune tomorrow", "The tickets are in the basket", False),  # nothing to compare
    ("move Friday's review to 5 Jan", "The review is on 5 January now", False),
    ("mark 12 rows and march on", "Marked 12 rows", False),
    ("send the 10 decks to Asha", "Sent on 29 December", False),  # words that only begin like a month
    ("give the 5 marketing people access", "They have access from 1 January", False),
    ("book a table on 3 Sept", "Table booked for September 4", True),
])
def test_a_different_day_is_noticed(request_, answer, wrong):
    assert dates.differs(request_, answer, SUNDAY) is wrong


def test_tomorrow_can_be_in_another_year():
    assert dates.named("tomorrow", date(2026, 12, 31)) == {(1, 1)}
