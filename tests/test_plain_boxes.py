"""Days, seats and cards that a site made out of plain boxes are listed by the words in them."""
import pytest

from flugs.uia import Element, choose

SCREEN = (0, 0, 1366, 768)


def box(l, t, r, b, kind="other", name=""):
    return Element(0, kind, name, (l, t, r, b))


def word(name, l, t, r, b):
    return box(l, t, r, b, "text", name)


def listed(*found, text=False):
    return [(e.kind, e.name) for e in choose(list(found), SCREEN, text)]


@pytest.mark.parametrize("words", ["Sat 26", "26", "B2", "10:15 AM", "Hindi"])
def test_a_box_with_a_word_is_a_button_with_that_name(words):
    assert listed(box(170, 113, 234, 156), word(words, 185, 125, 219, 145)) == [("button", words)]


def test_a_card_is_named_by_all_its_words_and_wider_than_an_icon():
    assert listed(box(100, 100, 420, 290), word("The Long Road", 110, 230, 220, 250), word("UA 13+", 110, 255, 170, 275)) == [("button", "The Long Road UA 13+")]


def test_the_words_are_not_listed_a_second_time():
    assert listed(box(170, 113, 234, 156), word("Sat 26", 185, 125, 219, 145), word("Choose a day", 20, 60, 120, 80), text=True) \
        == [("button", "Sat 26"), ("text", "Choose a day")]


def test_the_inner_box_has_the_words_and_the_outer_one_only_what_is_left():
    assert listed(box(100, 100, 500, 200), box(110, 110, 180, 150), box(190, 110, 260, 150), word("Fri 25", 120, 120, 165, 140), word("Sat 26", 200, 120, 245, 140)) \
        == [("button", "Fri 25"), ("button", "Sat 26")]


def test_a_real_button_inside_keeps_its_own_words():
    assert listed(box(100, 100, 500, 220), box(400, 170, 480, 200, "button", "Book"), word("Book", 420, 175, 460, 195), word("The Long Road", 110, 110, 230, 130)) \
        == [("button", "Book"), ("button", "The Long Road")]


def test_a_whole_part_of_the_page_is_not_a_button():
    assert listed(box(0, 100, 1300, 700), word("Welcome", 20, 120, 90, 140)) == []
    assert listed(box(0, 100, 600, 300), word("x" * 200, 20, 120, 590, 140)) == []


def test_an_icon_stays_an_icon():
    icon = box(200, 100, 240, 140)
    assert listed(icon) == [("other", "")]
    assert listed(icon, word("3", 228, 100, 238, 112)) == [("other", "")]  # a count in its corner
    assert listed(icon, word("\ue8b6", 210, 110, 230, 130)) == [("other", "")]  # drawn with a letter of an icon font
    assert listed(icon, word("✕", 210, 110, 230, 130)) == [("other", "")]


def test_out_of_view_is_not_listed():
    assert listed(box(170, 900, 234, 950), word("Sat 26", 185, 915, 219, 935)) == []
