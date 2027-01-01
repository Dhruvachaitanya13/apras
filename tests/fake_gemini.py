"""A local stand-in for the services that serve models, good days and bad days included.

Apras talks to it over real HTTP, so these tests cover the request on the wire and the parsing of a
real event stream, not a mock of our own client. It speaks both dialects: Google's Interactions API
and the chat format that Groq, Cerebras and Ollama share.
"""

from __future__ import annotations

import base64
import contextlib
import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any


def text(value: str, signature: str = "c2ln") -> list[dict[str, Any]]:
    """Events for a thought followed by a text answer, split into two chunks."""
    half = max(1, len(value) // 2)
    return [
        {"event_type": "step.start", "index": 0, "step": {"type": "thought"}},
        {
            "event_type": "step.delta",
            "index": 0,
            "delta": {"type": "thought_signature", "signature": signature},
        },
        {"event_type": "step.stop", "index": 0},
        {"event_type": "step.start", "index": 1, "step": {"type": "model_output", "content": []}},
        *(
            {"event_type": "step.delta", "index": 1, "delta": {"type": "text", "text": part}}
            for part in (value[:half], value[half:])
        ),
        {"event_type": "step.stop", "index": 1},
    ]


def call(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> list[dict[str, Any]]:
    """Events for a function call whose arguments arrive as a delta."""
    return [
        {"event_type": "step.start", "index": 0, "step": {"type": "thought", "signature": "dGg="}},
        {"event_type": "step.stop", "index": 0},
        {
            "event_type": "step.start",
            "index": 1,
            "step": {"type": "function_call", "id": call_id, "name": name, "arguments": {}},
        },
        {
            "event_type": "step.delta",
            "index": 1,
            "delta": {"type": "arguments_delta", "arguments": json.dumps(arguments)},
        },
        {"event_type": "step.stop", "index": 1},
    ]


def speech(*parts: bytes) -> list[dict[str, Any]]:
    """Events for a spoken reply: raw 16-bit sound in pieces of any size."""
    return [
        {"event_type": "step.start", "index": 0, "step": {"type": "model_output", "content": []}},
        *(
            {
                "event_type": "step.delta",
                "index": 0,
                "delta": {
                    "type": "audio",
                    "mime_type": "audio/l16",
                    "data": base64.b64encode(part).decode(),
                },
            }
            for part in parts
        ),
        {"event_type": "step.stop", "index": 0},
    ]


@dataclass
class Fault:
    """A reply that goes wrong."""

    status: int = 200  # 0 hangs up without a word
    body: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0  # seconds of silence first
    events: list[dict[str, Any]] = field(default_factory=list)
    drop_after: int | None = None  # events to send before hanging up


def limited(
    quota: str = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
    value: str = "15",
    retry: str = "26s",
    headers: dict[str, str] | None = None,
) -> Fault:
    """A 429 as Google words it."""
    return Fault(
        429,
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "You exceeded your current quota, please check your plan and billing "
                f"details. Quota exceeded for metric: free_tier_requests, limit: {value}",
                "details": [
                    {"violations": [{"quotaId": quota, "quotaValue": value}]},
                    {"retryDelay": retry},
                ],
            }
        },
        headers or {},
    )


def used_up() -> Fault:
    return limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "20", "26001s")


def slow(seconds: float, events: list[dict[str, Any]]) -> Fault:
    return Fault(delay=seconds, events=events)


def as_chat(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same reply in the chat format."""
    chunks: list[dict[str, Any]] = []
    calls = -1
    for item in events:
        step, delta = item.get("step") or {}, item.get("delta") or {}
        if step.get("type") == "function_call":
            calls += 1
            asked = {"name": step["name"], "arguments": ""}
            part = {"index": calls, "id": step["id"], "type": "function", "function": asked}
            chunks.append({"tool_calls": [part]})
        elif delta.get("type") == "text":
            chunks.append({"content": delta["text"]})
        elif delta.get("type") == "arguments_delta":
            part = {"index": calls, "function": {"arguments": delta["arguments"]}}
            chunks.append({"tool_calls": [part]})
    ended = "tool_calls" if calls >= 0 else "stop"
    return [
        *({"choices": [{"index": 0, "delta": c, "finish_reason": None}]} for c in chunks),
        {"choices": [{"index": 0, "delta": {}, "finish_reason": ended}]},
        {"choices": [], "usage": {"prompt_tokens": 10}},
    ]


Script = Any  # a list of events, a status code, a Fault, or a function from request to one of them


class Server(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Without looking up this computer's name, for which macOS asks the user's permission."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


class FakeGemini:
    """`replies` are used in order. `models` gives single models scripts of their own.

    A model's script can also be one Fault or function, which then applies every time.
    """

    def __init__(self, replies: list[Script] | None = None, models: dict[str, Any] | None = None):
        self.replies = list(replies or [])
        self.models = dict(models or {})
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.paths: list[str] = []
        self.times: list[float] = []
        self.connections = 0
        self.lookups: list[str] = []
        self.bad_key = False
        self.local: dict[str, list[str]] = {}  # what Ollama has: name and what it can do
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # Send small pieces at once, as real servers do. Waiting to fill a packet costs up to
            # 0.2 seconds on Windows.
            disable_nagle_algorithm = True

            def setup(self) -> None:
                super().setup()
                outer.connections += 1

            def answer(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                outer.lookups.append(self.path)
                if self.path == "/api/tags":
                    self.answer(200, {"models": [{"name": name} for name in outer.local]})
                elif outer.bad_key:
                    said = "API key not valid. Please pass a valid API key."
                    self.answer(400, {"error": {"code": 400, "message": said}})
                else:
                    self.answer(200, {"name": self.path.rsplit("/", 1)[-1]})

            def chunk(self, data: bytes) -> None:
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    self.answer(200, {"capabilities": outer.local.get(body["model"], [])})
                    return
                with outer.lock:
                    outer.requests.append(body)
                    outer.paths.append(self.path)
                    outer.times.append(time.monotonic())
                    outer.headers.append({k.lower(): v for k, v in self.headers.items()})
                    reply = outer.pick(str(body.get("model")))
                if callable(reply):
                    reply = reply(body)
                if isinstance(reply, int):
                    said = {"error": {"code": reply, "message": "no", "status": "FAILED"}}
                    reply = Fault(reply, said)
                fault = reply if isinstance(reply, Fault) else Fault(events=reply)
                if fault.delay:
                    time.sleep(fault.delay)
                if fault.status == 0:
                    self.close_connection = True
                    self.connection.close()
                    return
                if fault.status != 200:
                    self.answer(fault.status, fault.body, fault.headers)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                chat = self.path.endswith("/chat/completions")
                events = as_chat(fault.events) if chat else outer.whole(fault.events, body)
                for number, item in enumerate(events):
                    if fault.drop_after is not None and number >= fault.drop_after:
                        self.close_connection = True
                        self.connection.close()
                        return
                    name = "" if chat else f"event: {item['event_type']}\n"
                    self.chunk(f"{name}data: {json.dumps(item)}\n\n".encode())
                self.chunk(b"data: [DONE]\n\n" if chat else b"event: done\ndata: [DONE]\n\n")
                self.chunk(b"")

            # The other side moves on in the middle of several tests. That is what they test.
            def handle(self) -> None:
                with contextlib.suppress(OSError, ValueError):
                    super().handle()

            def finish(self) -> None:
                with contextlib.suppress(OSError, ValueError):
                    super().finish()

            def log_message(self, *args: Any) -> None:
                pass

        self._server = Server(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()

    def pick(self, model: str) -> Script:
        script = self.models.get(model)
        if isinstance(script, list) and script and not _is_reply(script):
            return script.pop(0) if len(script) > 1 else script[0]
        if script is not None:
            return script
        return self.replies.pop(0) if self.replies else 503

    @staticmethod
    def whole(events: list[dict[str, Any]], body: dict[str, Any]) -> list[dict[str, Any]]:
        head = {"id": "int-1", "status": "in_progress", "model": body.get("model")}
        return [
            {"event_type": "interaction.created", "interaction": head},
            *events,
            {
                "event_type": "interaction.completed",
                "interaction": {**head, "status": "completed"},
            },
        ]

    def asked(self) -> list[str]:
        """Which models were asked, in order."""
        return [str(r.get("model")) for r in self.requests]

    def __enter__(self) -> FakeGemini:
        return self

    def __exit__(self, *args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()


def _is_reply(script: list[Any]) -> bool:
    """One reply is a list of events. A list of replies is not."""
    return isinstance(script[0], dict) and "event_type" in script[0]
