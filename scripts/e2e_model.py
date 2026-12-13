"""A scripted stand-in for Ollama's ``POST /api/chat``, for the browser tests (never a real model).

Deterministic, so the agent's steps are known in advance:

1. First turn: search the user's images for the task's last word.
2. After the search: if the task asks for a thumbnail and an image was found, ask to make one
   (the server then waits for the person to approve); otherwise answer, citing what was found.
3. After the thumbnail (made or declined): answer.

Ask (a request without tools) gets one sentence citing the first image in the prompt,
or "I don't know" when the prompt holds none.

Run on its own to try the Agent page locally without Ollama:
``python scripts/e2e_model.py --port 11435``, then start the API with
``SIGHTGUARD_LLM__PROVIDER=ollama SIGHTGUARD_LLM__BASE_URL=http://127.0.0.1:11435``.
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ULID = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")
MAX_BODY = 1024 * 1024


def _tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
    }


def _say(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


def next_message(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """The scripted assistant turn for this conversation."""
    task = next(m["content"] for m in messages if m.get("role") == "user")
    results = [m for m in messages if m.get("role") == "tool"]
    if not results:
        words = re.findall(r"[A-Za-z0-9]+", task)
        return _tool_call("search_images", {"query": words[-1] if words else task})
    found = ULID.findall(results[0]["content"])
    if not found:
        return _say("I found no matching images.")
    if len(results) == 1 and "thumbnail" in task.lower():
        return _tool_call(
            "make_thumbnail", {"asset_id": found[0], "max_width": 64, "max_height": 64}
        )
    if len(results) > 1 and '"declined"' in results[-1]["content"]:
        return _say(f"Understood: I made nothing. The image is [{found[0]}].")
    return _say(f"Done. The image is [{found[0]}].")


def ask_message(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """The scripted Ask answer: cite the first image given as context, if any."""
    found = ULID.findall(" ".join(str(m.get("content", "")) for m in messages))
    return _say(f"Your best match is [{found[0]}]." if found else "I don't know.")


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/api/chat" or not 0 < length <= MAX_BODY:
            self.send_error(404 if self.path != "/api/chat" else 400)
            return
        request = json.loads(self.rfile.read(length))
        messages = request["messages"]
        reply = {
            "model": request.get("model", "e2e"),
            "message": next_message(messages) if request.get("tools") else ask_message(messages),
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 100,
            "eval_count": 10,
        }
        body = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet: the stack's output is for the API and the worker."""


@contextmanager
def running_model() -> Iterator[str]:
    """Serve the scripted model on a free loopback port; yield its base URL."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    """Serve the scripted model on a fixed loopback port until Ctrl+C."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=11435)
    port = parser.parse_args(argv).port
    with ThreadingHTTPServer(("127.0.0.1", port), _Handler) as server:
        print(f"scripted model on http://127.0.0.1:{port} (Ctrl+C to stop)", flush=True)
        with suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
