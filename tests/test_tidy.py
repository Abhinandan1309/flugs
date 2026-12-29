"""Cleaning up after the tests must never touch a note of the user's."""
from collections import Counter

import pytest

from tests import tidy

TEMP = "C:\\Users\\a\\AppData\\Local\\Temp\\flugs-test-x1\\"


def record(path: str) -> bytes:
    n = len(path)
    size = bytes([n]) if n < 128 else bytes([n & 127 | 128, n >> 7])
    return b"NP\x00\x01" + size + path.encode("utf-16-le") + b"\x05\x01rest"


@pytest.mark.parametrize("path", ["C:\\a.txt", TEMP + "plan.txt", "C:\\" + "x" * 200 + ".txt"])
def test_reads_where_a_tab_points(path):
    assert tidy.record_path(record(path)) == path


@pytest.mark.parametrize("data", [b"", b"NP\x00\x00\x01secret note", b"XX\x00\x01\x05abc", b"NP\x00\x01\x50short"])
def test_unsaved_or_unreadable_is_nobodys(data):
    assert tidy.record_path(data) is None


def test_a_name_the_user_also_has_is_left_alone():
    assert tidy.left_behind([TEMP + "plan.txt", TEMP + "order.txt", "C:\\work\\plan.txt"]) == {"order.txt"}


def test_only_new_tabs_of_ours_are_closed():
    labels = ["my secret. Modified.", "token.txt. Unmodified.", "plan.txt. Unmodified.", "order.txt. Modified.", "Untitled. Unmodified."]
    assert tidy.closable(labels, {"plan.txt", "order.txt"}, Counter(["plan.txt", "token.txt"])) == [3]


def test_tab_labels():
    assert tidy.split("a. Modified. txt. Unmodified.") == ("a. Modified. txt", False)
    assert tidy.split("something else") == ("something else", True)
