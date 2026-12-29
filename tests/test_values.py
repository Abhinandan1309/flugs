"""Values from the request that were typed almost right."""
import pytest

from flugs.values import mistyped, nearly, values
from tests.clumsy import SLIPS
from tests.test_clumsy import one, quiet  # noqa: F401


@pytest.mark.parametrize("typed, request_, wrong", [
    ("080 5550 1243", "call 080 5550 1234", True),  # swapped
    ("08055501243", "call 080 5550 1234", True),  # written another way
    ("08055501234", "call 080 5550 1234", False),
    ("ash@example.com", "mail asha@example.com", True),
    ("asha@example.cmo", "mail asha@example.com.", True),
    ("Asha@Example.com", "mail asha@example.com", False),
    ("Hi Asha, receipt REC-4417 is due.", "write to Asha that receipt REC-4471 is due", True),
    ("The total is 1,840 rupees", "the total is 1840", False),
    ("1,480", "claim 1,840 for the taxi", True),
    ("640", "taxi 650", False),  # too short to tell
    ("Change 4471 to 4472", "change 4471 to 4472", False),
    ("4472", "change 4471 to 4472", False),
    ("2027", "move it from 2026 to next year", True),  # only asked about, and only once
    ("shopping list", "write a shopping list", False),
    ("12:30", "meeting at 12:30 on 14/11/2026", False),
    ("14/12/2026", "meeting on 14/11/2026", True),
    ("9000 and 12000", "budget 50000", False),
    ("15:00", "a target of 1,000, and book the review for 3 pm", False),  # a time is no slip for an amount
    ("15:30", "book it for 15:00", True),  # but one time can be a slip for another
    ("1,500", "the target is 1,000", True),
])
def test_only_near_misses_count(typed, request_, wrong):
    assert bool(mistyped(typed, request_)) is wrong, (values(typed), values(request_))


def test_nearly():
    assert nearly("1234", "1243") and nearly("1234", "124") and nearly("1234", "12345") and nearly("x", "y")
    assert not nearly("1234", "1234") and not nearly("1234", "2143") and not nearly("1234", "12")


@pytest.mark.parametrize("seed", range(12))
def test_a_slip_is_put_right_before_it_is_saved(quiet, seed):  # noqa: F811
    r = one(seed, 0.5, quiet, SLIPS)
    told = "Please check it" in str(r["end"])  # it made the same slip twice, so the person hears of it
    assert (r["result"] == "right") != told and len(r["saved"]) == 1, (r["end"], r["history"])


def test_a_model_that_means_it_is_told_only_once(quiet, monkeypatch):  # noqa: F811
    import tests.test_clumsy as t

    def stubborn(prompt):
        steps = [dict(s, text="080 5550 1235") if s.get("text") == t.WANTED["Phone"] else s for s in t.right_steps(prompt)]
        done = "080 5550 1235" in prompt[prompt.rindex("Controls in the front window"):]
        return steps[-2:] if done and len(steps) > 2 else steps
    r = one(1, 0, quiet, answer_with=stubborn)
    assert sum(h.startswith("CHECK:") for h in r["history"]) == 1 and len(r["saved"]) == 1, r["history"]
    assert "080 5550 1235" in str(r["end"]) and "Please check it" in str(r["end"])


def test_the_warning_is_about_the_newest_slip():
    from flugs.progress import Progress
    p, ask = Progress(), "call 080 5550 1234"
    assert p.slipped("080 5550 1244", ask) and p.slipped("090 5550 1234", ask) and not p.slipped("080 5550 1244", ask)
    assert "1244" in p.warning(None, ask)
    assert not p.slipped("080 5550 1234", ask) and not p.slips
