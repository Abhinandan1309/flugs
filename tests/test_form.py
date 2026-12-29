"""Replies whose form the model server itself keeps to. A small matcher stands in for the server's, for the parts of the notation that the grammar uses."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flugs import check, form, kits
from flugs.brain import JSON_ACTIONS, ActionParser, Brain, BrainError, system_prompt
from flugs.config import Settings

PART = re.compile(r'"(?:[^"\\]|\\.)*"|\[(?:[^\]\\]|\\.)*\]|::=|[()|*+?]|\w+')


def rules(text):
    out = {}
    for line in text.splitlines():
        name, body = line.split(" ::= ", 1)
        out[name] = PART.findall(body)
    return out


def accepts(text, grammar):
    """Every way of matching is followed at once: a set of the places reached so far."""
    known = rules(grammar)

    def either(tokens, at, places):
        out = set()
        while True:
            got, at = one_after_another(tokens, at, places)
            out |= got
            if at >= len(tokens) or tokens[at] != "|":
                return out, at
            at += 1

    def one_after_another(tokens, at, places):
        while at < len(tokens) and tokens[at] not in ("|", ")"):
            start, end = at, at + 1
            if tokens[at] == "(":
                depth = 1
                while depth:
                    depth += {"(": 1, ")": -1}.get(tokens[end], 0)
                    end += 1
            how = tokens[end] if end < len(tokens) and tokens[end] in "*+?" else ""
            took = item(tokens, start, places)
            if how in ("*", "+"):
                new = took
                while new:
                    new = item(tokens, start, new) - took
                    took |= new
            places = took | (places if how in ("*", "?") else set())
            at = end + bool(how)
        return places, at

    def item(tokens, at, places):
        t = tokens[at]
        if t == "(":
            return either(tokens, at + 1, places)[0]
        if t[0] == '"':
            word = json.loads(t)
            return {p + len(word) for p in places if text.startswith(word, p)}
        if t[0] == "[":
            return {p + 1 for p in places if p < len(text) and re.match(t, text[p])}
        return set().union(*(rule(t, p) for p in places))

    memo = {}

    def rule(name, place):
        if (name, place) not in memo:
            memo[name, place] = either(known[name], 0, {place})[0]
        return memo[name, place]
    return len(text) in rule("root", 0)


G = form.grammar(JSON_ACTIONS)


def shown():
    """Every action that the instructions show, as it stands there."""
    text = JSON_ACTIONS + "\n" + system_prompt(True) + "\n" + "\n".join(str(x) for x in kits.LINES.values())
    out = []
    for m in re.finditer(r'\{"do":', text):
        try:
            action, end = json.JSONDecoder().raw_decode(text, m.start())
        except ValueError:
            continue  # shortened there, with … or [...]
        out.append(text[m.start():end])
    return list(dict.fromkeys(out))


def test_everything_the_model_is_taught_can_be_said():
    taught = shown()
    assert len(taught) > 30
    assert [a for a in taught if not accepts(a, G)] == []
    assert accepts("\n".join(taught[:12]), G)


@pytest.mark.parametrize("action", [
    {"do": "type", "text": 'He said "no".\n\tThen: C:\\temp, 50 % – நன்றி 😀 {"a":[1]}'}, {"do": "done", "text": ""},
    {"do": "drag", "points": [[1, 2], [3.25, 4]]}, {"do": "guide", "for": "word"}, {"do": "called", "id": 4, "text": "Brush"}, {"do": "say", "text": "Hm"}])
def test_any_text_and_any_depth_fit(action):
    for how in ({}, {"separators": (",", ":")}, {"ensure_ascii": False}):
        text = json.dumps(action, **how)
        assert accepts(text, G) and list(ActionParser().feed(text + "\n")) == [action]


@pytest.mark.parametrize("broken", [
    '{"do":"done":[1]}', '{"do":"done":[3],"keep":["a"]}', '{"do":"click","id":17"}', '{"do":"drag","x":5 0}', '<｜DSML｜ calls>', "I'll click it.", "",
    '{"do":"click","id":1', '{"do":"click","id":1}}', '{"do":"fly"}', '{"do":"type","text":"a\nb"}', '{"do":"type","text":"say "hi""}', '```json\n{"do":"look"}\n```'])
def test_no_broken_reply_of_a_real_model_can_be_written(broken):
    assert not accepts(broken, G)


class Library(BaseHTTPRequestHandler):
    """`obeys` is the field that this server takes notice of. The rest is ignored without a word, as the real ones do."""
    obeys, wrong, refuses, empty = "structured_outputs", False, 0, False

    def log_message(self, *a): ...

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        given = body.get(self.obeys)
        given = given["grammar"] if isinstance(given, dict) else given
        self.server.asked.append(given)
        item = re.search(r"press Item (\d+)", str(body["messages"][-1]["content"]))
        text = json.dumps({"do": "click", "id": int(item[1]) if item else 90})
        if given == form.PROBE:
            text = "zq1234kv"
        elif given and self.refuses:
            return self.send_error(self.refuses, "bad grammar")
        elif given and self.empty:
            text = ""
        elif given and self.wrong:
            text = '{"do": "look"}'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": text}}]}).encode() + b"\n\ndata: [DONE]\n\n")


@pytest.fixture
def library():
    made = []

    def start(**how):
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("Now", (Library,), how))
        server.asked = []
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        made.append(server)
        return server, Settings(server_url=f"http://127.0.0.1:{server.server_port}/v1", model="m")
    yield start
    for server in made:
        server.shutdown()


@pytest.mark.parametrize("how, found", [
    ({}, "vllm"), ({"obeys": "ebnf"}, "sglang"), ({"obeys": "nothing"}, "no"), ({"wrong": True}, "no"), ({"refuses": 400}, "no"), ({"refuses": 500}, "no")])
def test_it_is_used_only_where_the_server_really_obeys(library, how, found):
    server, s = library(**how)
    lines = []
    assert check.run_form(s, "", lines.append) and s.strict_form == found and len(lines) == 1, lines


ACT = [{"role": "system", "content": system_prompt(True)}, {"role": "user", "content": "press Item 7"}]


def test_only_actions_are_held_to_it(library):
    server, s = library()
    s.strict_form = "vllm"
    brain = Brain(s, "")
    assert "7" in "".join(brain.stream(ACT)) and server.asked == [G]
    "".join(brain.stream([{"role": "system", "content": "Is this right? Answer OK or say why not"}, {"role": "user", "content": "x"}]))
    "".join(brain.stream(ACT, True))  # it thinks first
    s.short_actions = True
    "".join(brain.stream(ACT))
    assert server.asked[1:] == [None, None, None]


@pytest.mark.parametrize("how", [{"refuses": 400}, {"refuses": 500}])
def test_a_server_that_objects_later_is_asked_the_usual_way(library, how):
    server, s = library(**how)
    s.strict_form = "vllm"
    brain = Brain(s, "")
    assert "7" in "".join(brain.stream(ACT)) and server.asked == [G, None]
    assert "7" in "".join(brain.stream(ACT)) and server.asked == [G, None, None]


def test_an_empty_answer_switches_it_off(library):
    server, s = library(empty=True)
    s.strict_form = "vllm"
    brain = Brain(s, "")
    assert "".join(brain.stream(ACT)) == "" and "7" in "".join(brain.stream(ACT))


def test_an_older_setup_is_asked_once(library):
    _, s = library()
    s.note_server(tuned=True)
    assert s.profile()["strict_form"] == ""
    check.run_form(s, "", lambda line: None)
    s.note_server(tuned=True)
    assert s.profile()["strict_form"] == "vllm"
