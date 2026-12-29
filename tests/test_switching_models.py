"""One set of saved options has to work for whichever model is named in Settings."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flugs import check, models
from flugs.brain import Brain
from flugs.config import Settings


@pytest.fixture
def kimi():
    """Refuses what Kimi's server refuses, in its words."""
    got = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append(body)
            effort = body.get("reasoning_effort", (body.get("chat_template_kwargs") or {}).get("reasoning_effort"))
            bad = effort is not None and effort not in Server.takes
            data = json.dumps({"object": "error", "message": f"Kimi K3 supports reasoning_effort low, medium, high, got {effort}",
                               "type": "BadRequestError", "code": 400}).encode() if bad else (
                b'data: {"choices":[{"delta":{"content":"{\\"do\\":\\"look\\"}"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
            self.send_response(400 if bad else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    Server.takes = ("low", "medium", "high")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1", got, Server
    server.shutdown()


def reply(brain, careful=False):
    return "".join(brain.stream([{"role": "user", "content": "x"}], careful))


@pytest.mark.parametrize("name", ["moonshotai/Kimi-K3.1-Pro", "kimi-k3", "k3"])
def test_deepseeks_options_work_with_kimi(kimi, name):
    url, got, _ = kimi
    brain = Brain(Settings(server_url=url, model=name))  # options as they are for DeepSeek
    assert "look" in reply(brain) and "look" in reply(brain, careful=True) and "look" in reply(brain)
    assert [b["reasoning_effort"] for b in got] == ["low", "high", "low"]
    assert not any("chat_template_kwargs" in b for b in got)


def test_a_refused_moment_of_thought_does_not_end_the_task(kimi):
    url, got, _ = kimi
    brain = Brain(Settings(server_url=url, model="library-model"))  # a name that doesn't say which model it is
    assert "look" in reply(brain, careful=True) and brain.no_thought and len(got) == 2
    assert "look" in reply(brain, careful=True) and len(got) == 3  # not tried again
    assert got[-1]["chat_template_kwargs"] == {"thinking": False}


def test_low_effort_is_not_lost_when_only_more_is_refused(kimi):
    url, got, server = kimi
    server.takes = ("low",)
    brain = Brain(Settings(server_url=url, model="kimi-k3"))
    assert "look" in reply(brain, careful=True) and got[-1]["reasoning_effort"] == "low"


def test_check_says_so(kimi):
    url, _, _ = kimi
    s, said = Settings(server_url=url, model="library-model"), []
    check.try_thinking(Brain(s), s, said.append)
    assert s.think_when_stuck is False and "refused" in said[0]


def test_going_back_to_deepseek():
    assert models.fit(models.EFFORT_LOW, "deepseek-ai/DeepSeek-V4.1-Flash-1214") == models.VLLM_OFF
    assert models.fit(models.VLLM_OFF, "deepseek-ai/DeepSeek-V4.1-Flash-1214") == models.VLLM_OFF
    own = {"chat_template_kwargs": {"thinking": False, "x": 1}, "top_k": 5}
    assert models.fit(own, "kimi-k3") == {"reasoning_effort": "low", "top_k": 5, "chat_template_kwargs": {"x": 1}}
    assert models.fit({"reasoning_effort": "high"}, "kimi-k3") == {"reasoning_effort": "high"}  # their own choice
