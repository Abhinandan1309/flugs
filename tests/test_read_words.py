"""{"do":"read"} without a file: the exact words of whatever is in front."""
import re

import pytest

from flugs import brain
from flugs.executor import PIECE, ActionFailed, Executor, pieces
from flugs.uia import plain
from flugs.win32 import Window


class Front:
    """Just enough of an executor to read the window in front."""
    _do_read, _words_in_front = Executor._do_read, Executor._words_in_front
    _go_through, in_view = Executor._go_through, False

    def __init__(self, text: str) -> None:
        self.inspector, self.text = self, text

    def whole(self, hwnd: int) -> str:
        return self.text

    def _front(self, obs) -> Window:
        return Window(7, "Employee details.pdf", "Chrome_WidgetWin_1", 1, "msedge.exe")


def test_the_words_come_exactly():
    said = Front("Name: Asha Rao\nPhone: 080 5550 0142")._do_read({"do": "read"}, None)
    assert "Employee details.pdf" in said and said.endswith("Name: Asha Rao\nPhone: 080 5550 0142")


def test_a_long_page_comes_in_parts_without_losing_a_letter():
    text = "\n".join(f"Line {i}: the amount is {i * 37}" for i in range(1500))
    parts = pieces(text)
    assert "\n".join(parts) == text and all(0 < len(p) <= PIECE for p in parts) and len(parts) > 3
    front, got = Front(text), []
    for n in range(1, len(parts) + 1):
        said = front._do_read({"do": "read", "part": n if n % 2 else str(n)}, None)
        assert (f'"part":{n + 1}' in said) == (n < len(parts))
        got.append(re.split(r"\n\((?:That was|The end)", said.split("word for word:\n", 1)[1])[0])
    assert "\n".join(got) == text
    assert front._do_read({"do": "read", "part": 99}, None) == front._do_read({"do": "read", "part": len(parts)}, None)
    assert "Line 0:" in front._do_read({"do": "read", "part": "the table"}, None)


def test_one_endless_line_is_cut_too():
    text = "x" * (PIECE * 2 + 5)
    assert "".join(pieces(text)) == text


@pytest.mark.parametrize("text", ["", " ", "\n"])
def test_a_window_without_words_says_what_to_do(text):
    with pytest.raises(ActionFailed, match="picture"):
        Front(plain(text))._do_read({"do": "read"}, None)


def test_marks_for_pictures_and_empty_lines_go():
    assert plain("\ufffc\r\n\ufffc Name:\xa0 Asha\u200b \r\n\r\n\n  Rao\ufffc") == "Name: Asha\nRao"


def test_the_model_is_told():
    both = [v for k, v in vars(brain).items() if isinstance(v, str) and '{"do":"zoom"' in v and k.endswith("ACTIONS")]
    assert both and all('{"do":"read"}   the exact words of the window in front' in x for x in both)
