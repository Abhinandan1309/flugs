"""The scripted models have no opinion of their own, so when they are asked for a second look they agree."""
import json

from flugs.second import SYSTEM


def agrees(handler, body: dict, say: str = "OK") -> bool:
    if body["messages"][0]["content"] != SYSTEM:
        return False
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.end_headers()
    handler.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": say}}]}).encode() + b"\n\ndata: [DONE]\n\n")
    return True
