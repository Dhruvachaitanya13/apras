"""Many requests while everything goes wrong at random. Apras must never hang or get stuck."""

from __future__ import annotations

import os
import random
import threading
import time
from typing import Any

import pytest

from apras.core import intent, router
from apras.core.agent import Agent
from apras.core.imaging import encode
from apras.core.model import Cancelled, ModelError
from apras.core.router import Router
from apras.core.session import History, SessionNotes
from apras.desktop.base import DesktopError
from fake_gemini import FakeGemini, Fault, call, limited, slow, text, used_up
from fakes import FakeHost, ReadableDesktop, page, window

ASKED = (
    "Capital of France?",
    "What does this say?",
    "Reply that Thursday works",
    "Draw the steps on the board",
    "Yes, do it",
    "Where do I change my picture?",
    "Explain this page",
    "Walk me through replying",
    "Translate this page",
)


def anything(dice: random.Random, body: dict[str, Any]) -> Any:
    """One random answer, good more often than not. Checks what it was sent."""
    check(body)
    number = f"c{dice.randrange(10**9)}"
    good = [
        text("Here is your answer, in one sentence."),
        text("Yes."),
        text("It is due on Friday. {{Reply}} And this {{never closes"),
        call("guide_step", {"say": "Click it", "do": "click", "words": "Reply"}, number),
        call("guide_step", {"do": "dance", "id": dice.choice([1, 99, None])}, number),
        call("point_at", {"places": [{"label": "Here", "words": "Reply"}]}, number),
        call("take_screenshot", {}, number),
        call("click", {"x": dice.randrange(1000), "y": 5, "intent": "Open"}, number),
        call("press_control", {"id": dice.choice([1, 2, 99])}, number),
        call("set_text", {"id": 2, "text": "Hi"}, number),
        call("type", {"text": "Thursday works"}, number),
        call("read_window", {}, number),
        call("more_tools", {"kind": dice.choice(["act", "show", "nonsense"])}, number),
        call("calculate", {"expressions": ["1+1"]}, number),
        call("no_such_tool", {"x": 1}, number),
        call("click", {"wrong": "arguments"}, number),
    ]
    bad = [
        limited(retry="0.4s"), used_up(), 500, 503, 400, 404, Fault(0), Fault(events=[]),
        Fault(events=text("A long answer that breaks off"), drop_after=dice.randrange(1, 7)),
        Fault(events=call("click", {"x": 1, "y": 1}, number), drop_after=4),
        slow(dice.random() * 0.5, text("Late, but fine.")),
        Fault(events=[{"event_type": "error", "error": {"code": "internal"}}]),
    ]  # fmt: skip
    return dice.choice(good if dice.random() < 0.62 else bad)


def check(body: dict[str, Any]) -> None:
    """What every supplier insists on: each call is answered, once, and right after it was made."""
    if "input" in body:
        waiting: list[str] = []
        for step in body["input"]:
            assert not any(key.startswith("_") for key in step)
            if step["type"] == "function_call":
                waiting.append(step["id"])
            elif step["type"] == "function_result":
                waiting.remove(step["call_id"])
            elif step["type"] == "user_input":
                assert not waiting and step["content"]
        assert not waiting
    else:
        waiting = []
        for message in body["messages"]:
            if message["role"] == "tool":
                waiting.remove(message["tool_call_id"])
            else:
                assert not waiting
                waiting = [c["id"] for c in message.get("tool_calls") or []]
        assert not waiting


@pytest.mark.parametrize("seed", range(int(os.environ.get("APRAS_STRESS", "2"))))
def test_every_request_ends(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    dice = random.Random(seed)
    lock = threading.Lock()
    problems: list[BaseException] = []

    def script(body: dict[str, Any]) -> Any:
        with lock:
            try:
                return anything(dice, body)
            except AssertionError as exc:
                problems.append(exc)
                return 500

    monkeypatch.setattr("apras.desktop.executor.time.sleep", lambda seconds: None)
    monkeypatch.setattr(router, "LONGEST_WAIT", 0.6)
    monkeypatch.setattr(router, "RECONNECT", (0.01,))
    monkeypatch.setattr(router.Router, "_patience", lambda self, brain, seen: 0.12)
    brains = {b.id for b in (*router.GEMINI, router.ON_GROQ)}
    ends: dict[str, int] = {}
    longest = 0.0
    with FakeGemini(models=dict.fromkeys(brains, script)) as server:
        history, bases = History(), {"google": server.url, "groq": server.url}
        r = Router({"google": "a", "groq": "b"}, bases=bases)
        for _ in range(60):
            r._plain.clear()  # keep sending real steps, which is where mistakes would show
            if dice.random() < 0.3:  # a minute later, most limits are over
                for state in r._states.values():
                    state.rests_until, state.per_minute = 0.0, 0
                    state.asked.clear()
            desktop = ReadableDesktop()
            if dice.random() < 0.1:
                desktop.active = window("1Password")
            answers = [dice.choice(["once", "no", "task"]) for _ in range(9)]
            host = FakeHost(answers)
            host.done = [dice.choice([("click", ""), ("said", "Which one?"), ("window", "")])] * 2
            reads = dice.choice([lambda frame: page("Reply | Forward"), lambda frame: None])
            agent = Agent(
                r, desktop, host, SessionNotes(), history, encode, max_steps=8, read=reads
            )
            cancel = threading.Event()
            if dice.random() < 0.15:
                threading.Timer(dice.random() * 0.2, cancel.set).start()
            before = [dict(step) for step in history.steps]
            began = time.monotonic()
            try:
                asked = dice.choice(ASKED)
                agent.run(asked, spoken=False, cancel=cancel, lens=intent.lens(asked))
                end = "answered"
            except ModelError as exc:
                assert str(exc).endswith((".", "?")) and len(str(exc)) < 160
                end = "explained"
            except Cancelled:
                end = "stopped"
            except DesktopError:
                end = "desktop"
            longest = max(longest, time.monotonic() - began)
            ends[end] = ends.get(end, 0) + 1
            if end != "answered":
                assert history.steps == before[-len(history.steps) :] or not history.steps
            assert all(s["type"] in ("user_input", "model_output") for s in history.steps)
            assert "image" not in str([s["type"] for s in history.steps])
            assert "{{Reply}}" not in str(history.steps)
    assert not problems, problems[0]
    assert longest < 12 and ends["answered"] > 12, (longest, ends)
