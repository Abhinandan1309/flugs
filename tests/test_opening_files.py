"""Files and folders open by their path or their name, and programs only after the check for commands."""
from pathlib import Path

import pytest

from flugs import apps, forgive, safety, telling, win32
from flugs import executor as module
from flugs.executor import ActionFailed, Executor, Observation
from flugs.fits import Fit


@pytest.fixture
def x(monkeypatch, tmp_path):
    home = tmp_path / "home"
    for f in ("Documents/Flugs/Solar report.docx", "Documents/Bills/Rent.pdf", "Downloads/setup.exe", "Downloads/Blender setup.msi", "Desktop/notes.txt", "Desktop/tool.lnk"):
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        (home / f).write_text("x")
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(win32, "list_windows", lambda *a, **k: [])
    monkeypatch.setattr(win32, "every_window", lambda *a, **k: set())
    known = {"notepad": "Notepad", "paint.net": "Paint.NET", "word": "Word"}
    x = Executor(None, None, type("Index", (), {"find": lambda self, n: (known[n.lower()], "id") if n.lower() in known else None})(), None, lambda: None)
    x.check, x.home, x.opened_files, x.asked = lambda: None, home, [], []
    x.show = lambda f: x.opened_files.append(Path(f))
    x._until_open = lambda target, label, *a: f"opened {label}"
    x.ask_first, x.review = False, lambda ask, rect: x.asked.append(ask) or True
    monkeypatch.setattr(apps, "launch_app", lambda i: x.opened_files.append(i))
    monkeypatch.setattr(apps, "open_url", lambda u: x.opened_files.append(u))
    return x


def go(x, target, **more):
    return x._do_open({"target": target, **more}, None)


@pytest.mark.parametrize("target, file", [("Solar report.docx", "Documents/Flugs/Solar report.docx"), ("solar report", "Documents/Flugs/Solar report.docx"), ("solar_report", "Documents/Flugs/Solar report.docx"),
                                          ("rent", "Documents/Bills/Rent.pdf"), ("Bills", "Documents/Bills"), ("downloads", "Downloads"), ("notes.txt", "Desktop/notes.txt")])
def test_by_name(x, target, file):
    said = go(x, target)
    assert x.opened_files == [x.home / file] and not x.asked and "It is" in said and str((x.home / file).parent) in said


def test_by_path_also_when_it_is_somewhere_else(x):
    there = x.home / "Desktop" / "notes.txt"
    for path in (str(there), f'"{there}"', there.as_uri(), str(there).replace("\\", "/")):
        assert go(x, path) == "opened notes.txt"
    said = go(x, r"C:\Reports\notes.txt")
    assert "There is nothing at C:\\Reports" in said and str(there.parent) in said and set(x.opened_files) == {there}


def test_what_was_made_comes_first_wherever_it_is(x, tmp_path):
    far = tmp_path / "far" / "Solar report.docx"
    far.parent.mkdir()
    far.write_text("x")
    x.last_picture = far
    go(x, "Solar report.docx")
    assert x.opened_files == [far]


def test_what_is_not_there_is_said_with_the_newest(x):
    for target, words in (("Sales.docx", "there is no file “Sales.docx”"), ("Frobnicator", "no installed app is called"), (r"C:\no\Sales.docx", "there is no file")):
        with pytest.raises(ActionFailed, match=words) as e:
            go(x, target)
        assert "Solar report.docx" in str(e.value)
    assert not x.opened_files


def test_apps_and_pages_open_as_before(x):
    for target in ("notepad", "Paint.NET", "word", "https://example.org/a"):
        go(x, target)
    assert x.opened_files == ["id", "id", "id", "https://example.org/a"] and not x.asked


@pytest.mark.parametrize("target", ["setup.exe", "Downloads\\setup.exe", "tool.lnk", "Blender setup.msi"])
def test_programs_get_the_check_for_commands(x, target):
    go(x, str(x.home / target) if "\\" in target else target)
    assert [a.kind for a in x.asked] == ["run"] and len(x.opened_files) == 1
    x.review, x.opened_files = lambda ask, rect: False, []
    with pytest.raises(ActionFailed, match="did not allow"):
        go(x, target.rpartition("\\")[2])
    assert not x.opened_files


def test_an_app_that_is_missing_does_not_start_its_installer(x):
    with pytest.raises(ActionFailed, match="no installed app"):
        go(x, "Blender")
    assert not x.opened_files and not x.asked


@pytest.mark.parametrize("name, runs", [("a.exe", 1), ("a.exe.", 1), ("a.exe ", 1), ("a.BAT", 1), ("a.ps1", 1), ("a.py", 1), ("a.jar", 1), ("a.msix", 1), ("a.reg", 1), ("a.url", 1), ("a.hta", 1), ("a.docx", 0), ("a.pdf", 0), ("a.png", 0),
                                        ("a.txt", 0), ("a.csv", 0), ("a.html", 0), ("a", 0)])
def test_what_counts_as_a_program(tmp_path, name, runs):
    (tmp_path / name.rstrip(". ")).write_text("x")
    assert bool(safety.check_file(tmp_path / name)) == bool(runs)
    (tmp_path / "folder.exe").mkdir()
    assert safety.check_file(tmp_path / "folder.exe") is None


def test_a_hidden_stream_in_a_file_is_not_opened(x):
    with pytest.raises(ActionFailed, match="isn't a path"):
        go(x, str(x.home / "Desktop" / "notes.txt") + ":evil.exe")


def test_the_warning_fits_a_program(tmp_path):
    ask = safety.Ask("Run “setup.exe” in “C:\\Downloads”", "run")
    for request, warns in (("show me the report", True), ("run the setup", False), ("open setup.exe", False), ("install blender", False)):
        fit = Fit()
        fit.heard(request)
        assert bool(fit.doubt("run", ask.reason, "", [])) == warns
    assert fit.doubt("run", "Run “del x” in “cmd”", "", []) == "you didn't ask to delete or undo anything"


def test_it_is_said_in_plain_words():
    assert telling.doing({"do": "open", "target": r"C:\Users\Asha\Documents\Solar report.docx"}, "", "") == "Opening Solar report.docx"
    assert forgive.OTHER_NAMES["open"]["path"] == "target"


def test_nothing_that_opens_such_files(x):
    def show(file):
        e = OSError("none")
        e.winerror = 1155
        raise e
    x.show = show
    with pytest.raises(ActionFailed, match="no program here opens .txt files"):
        go(x, "notes.txt")
