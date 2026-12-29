"""Reliable and natural before quick: one result for one request, several websites, a thought before a big job, and
instructions that fit the work at hand instead of all of them every time."""
import json
import re

import pytest

from flugs import kits, research, telling
from flugs.agent import needs_thought
from flugs.brain import system_prompt
from flugs.config import Settings
from tests.whole_app import App, Pc, Thing, act, running, words_of

@pytest.mark.parametrize("short", [False, True])
def test_nothing_is_lost_when_the_instructions_are_split(short):
    whole = system_prompt(True, short=short)
    core, parts = kits.split(whole)
    assert set(whole.split("\n")) <= set(kits.add(core, parts, kits.LINES).split("\n"))
    for name, starts in kits.LINES.items():
        for start in starts:
            assert any(line.startswith(start) for line in parts[name]), (name, start)
    assert len(core) < 0.9 * len(whole) and '"guide"' in core


@pytest.mark.parametrize("request_, needs", [("add up the sales column in this sheet", {"sheets"}),
                                             ("open paint and draw a house", {"drawing"}),
                                             ("turn the robot arm around the z axis", {"3d"}), ("show me how to share my screen", {"teaching"}), ("scroll down", set()), ("reply to asha that I'll be late", set())])
def test_each_kind_of_work_brings_its_own(request_, needs):
    assert needs <= kits.wanted(request_) and (needs or not kits.wanted(request_))


def test_a_bigger_job_gets_a_thought_and_a_small_one_does_not():
    assert all(map(needs_thought, ("open paint and draw a house", "open my mail and summarize all the emails of this week", "book two tickets for the film tomorrow evening after 5")))
    assert not any(map(needs_thought, ("open notepad", "scroll down please", "click save", "close this window")))


def test_several_sites_only_when_things_are_put_together():
    ask = "browse the web about rivers and write a summary"
    assert "only en.wikipedia.org" in research.missing(ask, {"en.wikipedia.org"}) and not research.missing(ask, {"a.org", "b.com", "c.in"})
    assert not research.missing("search the web for the price of this phone", set()) and not research.missing("make a summary of this file", set())


def test_choices_made_for_speed_alone_are_made_afresh_once(tmp_path):
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"server_url": "http://10.0.0.1/v1", "model": "m", "short_actions": True, "pointer_speed": "fast", "servers": [
        {"server_url": "http://10.0.0.1/v1", "model": "m", "short_actions": True}]}), "utf-8")
    s = Settings.load(file)
    assert not s.short_actions and s.pointer_speed == "medium" and not s.servers[0]["short_actions"] and s.model == "m"
    s.pointer_speed, s.short_actions = "fast", True  # chosen by the person, and by a newer check
    s.save(file)
    again = Settings.load(file)
    assert again.pointer_speed == "fast" and again.short_actions


@pytest.fixture
def start(monkeypatch, tmp_path):
    with running(monkeypatch, tmp_path) as begin:
        yield begin


def edge(url="news.example.com/today"):
    return App(1, "Page - Microsoft Edge", "msedge.exe", [Thing("edit", "Address and search bar", (100, 10, 900, 40), url), Thing("document", "Page", (0, 60, 1000, 760))])


def test_research_reads_several_sites_before_it_writes(start, tmp_path):
    pages, asked = ["rivers.example.org/facts", "www.water.example.in/trade"], []
    browser = edge("en.wikipedia.org/wiki/River")

    def turn_page():
        browser["Address and search bar"].value = pages.pop(0)
        browser.title = f"Page {len(pages)} - Microsoft Edge"

    browser.things.insert(0, Thing("link", "Next result", (300, 300, 500, 340), does=turn_page))

    def model(messages):
        seen = words_of(messages)
        asked.append("CHECK: The user asked you to find this out on the web" in seen)
        if asked[-1] and pages:
            number = int(re.findall(r"^(\d+) link 'Next result'", seen, re.M)[-1])
            return act({"do": "click", "id": number}, {"do": "look"})
        return act({"do": "done", "text": "Done, with three sources."})

    desk = start(Pc(browser), model)
    desk.type("browse the web about rivers and write a summary")
    desk.finish()
    assert asked[0] is False and any(asked)
    assert desk.agent._sites == {"en.wikipedia.org", "rivers.example.org", "water.example.in"}


@pytest.mark.parametrize("check, stops", [(True, 1), (False, 0)])
def test_an_answer_from_one_site_is_held_back_once(start, check, stops):
    """A job that ends with an answer once was over before the check."""
    desk = start(Pc(edge("en.wikipedia.org/wiki/River")), lambda messages: act({"do": "done", "text": "Rivers carry water to the sea."}), check_work=check)
    desk.type("search the web for what rivers do and summarize it")
    desk.finish()
    assert desk.told("done") == ["Rivers carry water to the sea."]  # it may insist: then the model knows better
    assert sum(h.startswith("CHECK: The user asked you to find") for h in desk.agent.history) == stops


@pytest.mark.parametrize("asks", ["search the web for the price of this phone", "summarize the letter in this file", "read this web page and summarize it", "read the open tab on the internet and write a short summary",
                                  "look up the river page on en.wikipedia.org and summarize it for the web", "read https://news.example.com/today online and give me an overview"])
def test_a_single_fact_or_a_page_they_point_at_needs_no_other_sites(start, asks):
    desk = start(Pc(edge("en.wikipedia.org/wiki/River")), lambda messages: act({"do": "done", "text": "Here it is."}))
    desk.type(asks)
    desk.finish()
    assert desk.told("done") == ["Here it is."] and not any(h.startswith("CHECK: The user asked you to find") for h in desk.agent.history)


def test_the_model_can_ask_for_instructions_it_was_not_given(start):
    seen = []

    def model(messages):
        seen.append(messages[0]["content"])
        return act({"do": "guide", "for": "drawing"}) if len(seen) == 1 else act({"do": "done", "text": "Ready."})

    desk = start(Pc(edge()), model)
    desk.type("get ready")
    desk.finish()
    assert 'To draw a picture' not in seen[0] and 'To draw a picture' in seen[1]


def test_activity_tells_what_was_done_in_a_line():
    page = "“Mail - Portal” says, word for word:\nInbox\nFrom someone\nA private matter. More of it"
    assert telling.finished(page + '\n(That was part 1 of 2. {"do":"read","part":2} gives the next)') == "Read “Mail - Portal”, part 1 of 2"
    assert telling.finished(page) == "Read “Mail - Portal”"
    assert [telling.colour(c) for c in ("0b3d91", "0f766e", "ffffff", "111111", "7a1f3d")] == ["blue", "dark teal", "white", "black", "red"]
    assert telling.failed("Clicking “Search”", "“Widgets” is in front there") == "Couldn't click “Search”: “Widgets” is in front of it. Trying another way"


def test_programs_made_with_chrome_are_never_asked_which_lines_are_in_view():
    """One long text box on a page made every look at Chrome take ten seconds."""
    from types import SimpleNamespace
    from flugs import uia
    asked = []

    class Box:
        CurrentFrameworkId = "Chrome"

        def GetCurrentPattern(self, _):
            asked.append(1)
            raise OSError

    s = SimpleNamespace(_is_chromium=uia._Session._is_chromium, lib=None)
    long = "word " * 5000
    assert uia._Session.written(s, Box(), long).startswith("word word") and not asked
    Box.CurrentFrameworkId = "Win32"  # Notepad and the like answer at once
    assert uia._Session.written(s, Box(), long) and asked
