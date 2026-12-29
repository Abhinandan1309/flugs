"""A model server that makes the mistakes real ones make: sloppy formats, wrong steps, cut-off or slow replies,
dropped connections, refused options. It speaks the same protocol as vLLM, so everything from the network up is real.

It knows the right steps of a small made-up library (tests/test_clumsy.py), then spoils its own replies at random.
The same seed always gives the same mistakes.
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.second_ok import agrees

FAULTS = ["fence", "prose_first", "other_names", "string_ids", "python_dict", "array", "tool_call", "verb_json", "verb_pairs", "think_tags",
          "wrong_id", "stale_id", "missing_id", "unquoted", "cut_off", "empty", "prose_only", "unknown_action",
          "early_done", "twice", "busy", "drop_before", "drop_midway", "slow", "reasoning_only", "trickle",
          "bad_place", "null_fields", "endless_repeat", "extra_after_done", "bad_chunk", "half_line", "wrong_name"]
SLIPS = ["digit", "swapped", "letter"]  # a value from the request that is typed almost right


def slip(text: str, how: str, rng) -> str:
    spots = [i for i, c in enumerate(text[:-1]) if c.isalnum() and text[i + 1].isalnum() and c != text[i + 1]]
    i = rng.choice(spots)
    if how == "swapped":
        return text[:i] + text[i + 1] + text[i] + text[i + 2:]
    if text[i].isdigit():
        return text[:i] + str((int(text[i]) + 1) % 10) + text[i + 1:]
    return text[:i] + ("e" if text[i] != "e" else "a") + text[i + 1:]


def quote(o) -> str:
    return json.dumps(o, ensure_ascii=False)


class Clumsy:
    """`answer(prompt)` gives the right actions. `rate` is how often a reply is spoilt."""

    def __init__(self, answer, rate=0.4, seed=0, faults=FAULTS, refuse=(), delay=0.0):
        self.answer, self.rate, self.rng, self.faults = answer, rate, random.Random(seed), list(faults)
        self.refuse, self.delay = set(refuse), delay
        self.made: dict[str, int] = {}
        self.asked, self.last_body, self.bodies = 0, None, []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a): ...

            def do_GET(self):
                body = b'{"data":[{"id":"library-model"}]}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                try:
                    if not agrees(self, body):
                        outer.reply(self, body)
                except (ConnectionError, OSError):
                    self.close_connection = True

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, *a): ...  # broken connections are the point

        self.http = Quiet(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def _error(self, h, code, text, **headers):
        body = quote({"error": {"message": text}}).encode()
        h.send_response(code)
        h.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            h.send_header(k.replace("_", "-"), v)
        h.end_headers()
        h.wfile.write(body)

    def reply(self, h, body):
        for name in self.refuse:
            if name in body:
                return self._error(h, 400, f"Unsupported parameter: '{name}' is not supported with this model.")
        if body.get("max_tokens") == 1 or body.get("max_completion_tokens") == 1 or not body.get("stream"):
            return self._error(h, 200, "")
        with self.lock:
            self.asked += 1
            self.last_body = body
            self.bodies.append(body)
            fault = self.rng.choice(self.faults) if self.faults and self.rng.random() < self.rate else ""
            seed = self.rng.random()
            if fault:
                self.made[fault] = self.made.get(fault, 0) + 1
        rng = random.Random(seed)
        if fault == "busy":
            return self._error(h, rng.choice([429, 500, 503]), "too many requests", Retry_After="0.05")
        if fault == "drop_before":
            h.close_connection = True
            h.connection.close()
            return
        text = "\n".join(m["content"] if isinstance(m["content"], str) else
                         "\n".join(p.get("text", "") for p in m["content"]) for m in body["messages"][1:])
        actions = self.answer(text)
        said, finish = self.spoil(fault, actions, text, rng)
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()

        def send(raw: bytes):
            h.wfile.write(b"%x\r\n%s\r\n" % (len(raw), raw))
            h.wfile.flush()

        def event(o):
            send(b"data: " + quote(o).encode() + b"\n\n")

        time.sleep(self.delay + (0.6 if fault == "slow" else 0))
        event({"choices": [{"delta": {"role": "assistant", "content": ""}}]})
        field = "reasoning_content" if fault == "reasoning_only" else "content"
        size = 1 if fault == "trickle" else rng.choice([3, 7, 20, 400])
        for i in range(0, len(said), size):
            if fault == "drop_midway" and i >= len(said) // 2:
                h.close_connection = True
                h.connection.close()
                return
            if fault == "bad_chunk" and i == 0:
                send(b": keep-alive\n\ndata: \n\n")
            event({"choices": [{"delta": {field: said[i:i + size]}}]})
        event({"choices": [{"delta": {}, "finish_reason": finish}]})
        event({"choices": [], "usage": {"total_tokens": 1}})
        send(b"data: [DONE]\n\n")
        h.wfile.write(b"0\r\n\r\n")

    def spoil(self, fault, actions, prompt, rng) -> tuple[str, str]:
        lines = [quote(a) for a in actions]
        plain, first = "\n".join(lines), actions[0]
        ids = [int(i) for i in re.findall(r"(?m)^(\d+) (?:button|edit|link)", prompt)]
        if fault in SLIPS:
            typed = [i for i, a in enumerate(actions) if a["do"] == "type" and re.search(r"\d{4}|@", a["text"])]
            if typed:
                i = rng.choice(typed)
                actions = [dict(a) for a in actions]
                actions[i]["text"] = slip(actions[i]["text"], fault, rng)
            return "\n".join(map(quote, actions)), "stop"
        if fault == "fence":
            return f"```json\n{plain}\n```", "stop"
        if fault == "prose_first":
            return f"I'll do that now. First the next step:\n{plain}\nThat should do it!", "stop"
        if fault == "other_names":
            return "\n".join(quote({"action": a["do"], **{k: v for k, v in a.items() if k != "do"}}) for a in actions), "stop"
        if fault == "string_ids":
            return "\n".join(quote({k: str(v) if type(v) is int else v for k, v in a.items()}) for a in actions), "stop"
        if fault == "python_dict":
            return "\n".join(str(a) for a in actions), "stop"
        if fault == "array":
            return json.dumps(actions, indent=1), "stop"
        if fault == "tool_call":
            return "\n".join(f'<tool_call>{quote({"name": a["do"], "arguments": {k: v for k, v in a.items() if k != "do"}})}</tool_call>'
                             for a in actions), "stop"
        if fault == "verb_json":  # these two are what a real model wrote: the word of one form with the values of the other
            return "\n".join(f'{a["do"]} {quote({k: v for k, v in a.items() if k != "do"})}' for a in actions), "stop"
        if fault == "verb_pairs":
            return "\n".join(" ".join([a["do"], *(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in a.items() if k != "do")]) for a in actions), "stop"
        if fault == "think_tags":
            return f'<think>Maybe {{"do":"click","id":1}}? No.</think>\n{plain}', "stop"
        if fault == "wrong_name":  # a control that never comes
            return "\n".join(quote({**a, "on": "Continue to the next page"} if "on" in a else a) for a in actions), "stop"
        if fault == "wrong_id" and "id" in first and ids:
            return quote({**first, "id": rng.choice(ids)}) + '\n{"do":"look"}', "stop"
        if fault == "missing_id":
            return quote({"do": "click", "id": 987}) + "\n" + plain, "stop"
        if fault == "stale_id" and "id" in first:
            return quote({**first, "id": first["id"] + 1}) + '\n{"do":"look"}', "stop"
        if fault == "unquoted":
            return '{"do":"type","text":"the "quoted" words"}\n{"do":"key","keys":"enter"}', "stop"
        if fault == "cut_off":
            return plain[:max(4, len(plain) // 2)], "length"
        if fault == "empty":
            return "", "stop"
        if fault == "prose_only":
            return "I can see the window. The next thing to do is to press the button.", "stop"
        if fault == "unknown_action":
            return quote({"do": "teleport", "where": "there"}) + "\n" + plain, "stop"
        if fault == "early_done":
            return plain.replace('{"do": "look"}', '{"do": "done", "text": "All finished."}'), "stop"
        if fault == "twice":
            return plain + "\n" + plain, "stop"
        if fault == "bad_place":
            return quote({"do": "click", "x": 5000, "y": -3}) + "\n" + plain, "stop"
        if fault == "null_fields":
            return "\n".join(quote({**a, "button": None, "hold": None, "x": None, "count": None}) for a in actions), "stop"
        if fault == "endless_repeat":
            return "\n".join([lines[0]] * 40), "length"
        if fault == "extra_after_done":
            return plain + '\n{"do":"done","text":"ok"}\n{"do":"click","id":1}', "stop"
        if fault == "half_line":
            return plain + '\n{"do":', "stop"
        return plain, "stop"
