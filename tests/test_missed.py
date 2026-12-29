"""After a click by eye that did nothing, the model is shown where it landed. Only if the model in use was measured to gain from it."""
import re

import numpy as np
import pytest

from flugs import missed, outcome
from tests.test_feedback import number, shop
from tests.whole_app import Pc, act, running, words_of


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def pink(url: str) -> tuple[float, float] | None:
    """The middle of the cross, in thousandths."""
    a = np.asarray(missed._open(url)).astype(int)
    ys, xs = np.nonzero((a[..., 0] > 200) & (a[..., 1] < 110) & (a[..., 2] > 110))
    return (float((xs.min() + xs.max()) * 500 / a.shape[1]), float((ys.min() + ys.max()) * 500 / a.shape[0])) if len(xs) > 8 else None


def red(url: str) -> tuple[float, float]:
    a = np.asarray(missed._open(url)).astype(int)
    ys, xs = np.nonzero((a[..., 0] > 170) & (a[..., 1] < 90) & (a[..., 2] < 90))
    return float(xs.mean() * 1000 / a.shape[1]), float(ys.mean() * 1000 / a.shape[0])


@pytest.mark.parametrize("x, y", [(500, 500), (3, 4), (997, 995), (120, 860)])
def test_the_cross_is_where_the_click_was_and_leaves_what_is_there_in_view(x, y):
    plain = missed.dot(x, y, (1680, 945))
    crossed = missed.marked(plain, x, y)
    if 30 < x < 970:
        at = pink(crossed)
        assert abs(at[0] - x) < 2 and abs(at[1] - y) < 2
    was = red(plain)
    assert abs(red(crossed)[0] - was[0]) < 2 and abs(red(crossed)[1] - was[1]) < 3


def test_it_is_only_used_when_the_model_hits_more_often_with_it():
    size = (1680, 945)
    stubborn = lambda url, x, y, crossed: red(url) if crossed else (x, y)  # misses the same way again, unless it sees it  # noqa: E731
    assert missed.helps(stubborn, size) == (True, 0, len(missed.DOTS))
    drawn_to_it = lambda url, x, y, crossed: pink(url) if crossed else red(url)  # takes the cross for the thing to click  # noqa: E731
    assert missed.helps(drawn_to_it, size) == (False, len(missed.DOTS), 0)
    good = lambda url, x, y, crossed: red(url)  # noqa: E731
    assert not missed.helps(good, size)[0] and not missed.helps(lambda *_: None, size)[0]


def pictures(desk) -> list:
    out = []
    for body in desk.server.asked:
        urls = [p["image_url"]["url"] for m in body["messages"] if isinstance(m["content"], list) for p in m["content"] if p.get("type") == "image_url"]
        out.append(pink(urls[0]) if urls else None)
    return out


def walk(start, first, answers=False, **settings):
    """One step, then a look, then a click on something else, then done."""
    heard = []

    def model(messages):
        heard.append(words_of(messages))
        return act(first(messages), {"do": "look"}) if len(heard) == 1 else act({"do": "click", "id": number(messages, "Next")}, {"do": "look"}) if len(heard) == 2 \
            else act({"do": "done", "text": "Done."})
    desk = start(Pc(shop(answers)), model, send_images=True, **settings)
    desk.type("press the buttons in the shop")
    desk.finish()
    return desk, heard


def test_a_click_by_eye_that_did_nothing_is_shown_until_the_next_step(start):
    desk, heard = walk(start, lambda m: {"do": "click", "x": 700, "y": 700}, show_miss=True)
    seen = pictures(desk)
    assert seen[0] is None and abs(seen[1][0] - 700) < 3 and abs(seen[1][1] - 700) < 3, seen
    assert missed.SAID in heard[1] and re.search(rf"AFTER THAT: {outcome.NOTHING}[^\n]*{re.escape(missed.SAID)}", heard[1])
    assert seen[2] is None and missed.SAID not in heard[2]  # the next step was on a listed button, and the old line doesn't speak of a cross that isn't there


@pytest.mark.parametrize("first, answers, settings", [
    (lambda m: {"do": "click", "x": 700, "y": 700}, False, {}),  # not measured to help
    (lambda m: {"do": "click", "id": number(m, "Next")}, False, {"show_miss": True}),  # picked from the list, so it can't have missed
    (lambda m: {"do": "click", "x": 150 * 1000 / 1000, "y": 330 * 1000 / 800}, True, {"show_miss": True})])  # it did something
def test_otherwise_the_picture_stays_as_it_is(start, first, answers, settings):
    desk, heard = walk(start, first, answers, **settings)
    assert pictures(desk)[1] is None and missed.SAID not in heard[1], (desk.agent.history, desk.pc.did('click'))
