"""The models Apras can use, and how to talk to each.

There are two dialects. Google's Interactions API serves Gemini and Gemma. Everyone else,
including Ollama on this computer, speaks the chat format that OpenAI made common. Both turn the
same `Ask` into one HTTP request and read the answer back as the same few events.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from apras.core.model import Ask, FunctionCall, Reply
from apras.core.net import BUSY, EMPTY, KEY, NEVER, Failure, Net, event_failure
from apras.core.session import Step, transcript
from apras.core.tools import tools_for

log = logging.getLogger(__name__)

GOOGLE = "https://generativelanguage.googleapis.com"
GROQ = "https://api.groq.com/openai/v1"
CEREBRAS = "https://api.cerebras.ai/v1"
OLLAMA = "http://127.0.0.1:11434"

# What a brain reports while it works: ("text", words), ("call", name), ("alive", ""), and in the
# end ("done", Reply).
Event = tuple[str, Any]


@dataclass(frozen=True)
class Brain:
    """One model."""

    id: str
    supplier: str
    name: str
    efforts: tuple[str, ...] = ("minimal", "low", "medium", "high")
    strong: bool = False  # better at long tasks, slower, and scarce on a free key
    computer: bool = False  # has Google's own computer use tool, which also spots injected text
    per_minute: int = 15  # where the free plan starts. The real limit is learned from the server
    tokens: int = 250_000  # per minute
    pictures: int = 3
    patience: float = 1.6  # seconds of silence before a second model is asked as well

    def level(self, effort: str) -> str:
        """The nearest thinking level this model has. Never a deeper one than asked for."""
        order = ("minimal", "low", "medium", "high")
        allowed = [e for e in self.efforts if order.index(e) <= order.index(effort)]
        return allowed[-1] if allowed else self.efforts[0]


# On one free Google key, each of these has a limit of its own. Free limits as seen in Google AI
# Studio in December 2026, per day: Flash-Lite 500 each, Gemma 14,400, the others 20 each.
GEMINI = (
    Brain("gemini-3.5-flash-lite", "google", "Flash-Lite", computer=True),
    Brain("gemini-3.1-flash-lite", "google", "Flash-Lite 3.1"),
    Brain(
        "gemma-4-26b-a4b-it", "google", "Gemma 4", ("minimal", "high"),
        per_minute=30, tokens=16_000, pictures=1, patience=3.0,
    ),
    Brain(
        "gemini-helium", "google", "Helium", strong=True, computer=True, per_minute=5, patience=3.5
    ),
    Brain(
        "gemini-3.8-flash", "google", "3.8 Flash", ("low", "medium", "high"),
        strong=True, computer=True, per_minute=5, patience=3.5,
    ),
    Brain(
        # Strong too, but it has taken 40 seconds to read a picture. So it is the last resort.
        "gemini-4-hydrogen", "google", "Hydrogen", ("low", "medium", "high"),
        per_minute=5, patience=7.0,
    ),
)  # fmt: skip
# Not on the free plan. Used only when chosen by name.
PAID = (
    Brain(
        "gemini-4-neon", "google", "Neon", ("low", "medium", "high"),
        strong=True, computer=True, per_minute=60, patience=8.0,
    ),
    Brain(
        "gemini-4-carbon", "google", "Carbon", ("low", "medium", "high"),
        strong=True, computer=True, per_minute=60, patience=12.0,
    ),
)  # fmt: skip
ON_GROQ = Brain(
    "qwen/qwen3.8-27b", "groq", "Qwen on Groq", ("minimal",),
    per_minute=10, tokens=8_000, pictures=1,
)  # fmt: skip
ON_CEREBRAS = Brain(
    "qwen-3.8-27b", "cerebras", "Qwen on Cerebras", per_minute=300, tokens=150_000, pictures=2
)
LOCAL = "local"


def on_this_computer(model: str) -> Brain:
    return Brain(
        model, LOCAL, f"{model.split(':')[0]} on this computer", ("minimal",),
        per_minute=10_000, tokens=10_000_000, pictures=1, patience=90.0,
    )  # fmt: skip


class Dialect(Protocol):
    def stream(
        self, brain: Brain, ask: Ask, *, plain: bool = False, fresh: bool = False
    ) -> Iterator[Event]:
        """Send one request. `plain` sends the conversation as text, which nothing can object to."""
        ...

    def warm(self, brain: Brain) -> None:
        """Open the connection and prove the key, without sending or using up anything."""
        ...


def _without_marks(step: Step) -> Step:
    return {key: value for key, value in step.items() if not key.startswith("_")}


# Google


class StepAssembler:
    """Rebuild complete steps from stream events.

    A stateless client has to send the model's own steps back exactly as they were generated,
    thought signatures included, or the next request may be rejected.
    """

    def __init__(self) -> None:
        self._steps: dict[int, Step] = {}
        self._arguments: dict[int, str] = {}

    def start(self, index: int, step: Any) -> str:
        data = dict(step or {})
        if data.get("type") == "function_call" and not isinstance(data.get("arguments"), dict):
            self._arguments[index] = data.get("arguments") or ""
            data["arguments"] = {}
        self._steps[index] = data
        if data.get("type") == "model_output":
            return "".join(p.get("text", "") for p in data.get("content") or [])
        return ""

    def delta(self, index: int, delta: Any) -> str:
        """Apply one delta and return any new visible text."""
        data, step = dict(delta or {}), self._steps.get(index)
        if step is None:
            return ""
        kind = data.get("type")
        if kind == "text":
            text = data.get("text") or ""
            content = step.setdefault("content", [])
            if content and content[-1].get("type") == "text":
                content[-1]["text"] = content[-1].get("text", "") + text
            else:
                content.append({"type": "text", "text": text})
            return str(text)
        if kind == "thought_signature":
            step["signature"] = (step.get("signature") or "") + (data.get("signature") or "")
        elif kind == "thought_summary" and data.get("content"):
            step.setdefault("summary", []).append(data["content"])
        elif kind == "arguments_delta":
            self._arguments[index] = self._arguments.get(index, "") + (data.get("arguments") or "")
        return ""

    def finish(self) -> Reply:
        reply = Reply()
        for index in sorted(self._steps):
            step = self._steps[index]
            if self._arguments.get(index):
                step["arguments"] = _arguments(self._arguments[index])
            reply.steps.append(step)
            if step.get("type") == "function_call":
                arguments = step.get("arguments")
                reply.calls.append(
                    FunctionCall(
                        str(step.get("id") or ""),
                        str(step.get("name") or ""),
                        dict(arguments) if isinstance(arguments, dict) else {},
                    )
                )
            elif step.get("type") == "model_output":
                reply.text += "".join(p.get("text", "") for p in step.get("content") or [])
        return reply


def _arguments(text: str) -> dict[str, Any]:
    try:
        found = json.loads(text or "{}")
    except ValueError as exc:
        raise Failure(EMPTY) from exc  # half an action is no action
    if not isinstance(found, dict):
        raise Failure(EMPTY)
    return found


class Google:
    """The Interactions API. Always stateless: `store` is false in every request."""

    def __init__(self, net: Net, key: str, base: str = GOOGLE):
        self._net, self._base = net, base
        self._headers = {"x-goog-api-key": key}

    def body(self, brain: Brain, ask: Ask, plain: bool) -> dict[str, Any]:
        return {
            "model": brain.id,
            "input": self._input(brain, ask.history, plain),
            "system_instruction": ask.system,
            "tools": tools_for(ask.skills, ask.controls, computer=brain.computer),
            "generation_config": {"thinking_level": brain.level(ask.effort)},
            "store": False,
            "stream": True,
        }

    @staticmethod
    def _input(brain: Brain, history: list[Step], plain: bool) -> list[Step]:
        if plain:
            return [transcript(history, pictures=1)]
        # A step made by another supplier has none of the signatures Google expects to find next
        # to it. Those exchanges are told as text instead.
        others = {
            s.get("id")
            for s in history
            if s.get("type") == "function_call" and s.get("_by", "google") != "google"
        }
        steps: list[Step] = []
        foreign: list[Step] = []
        for step in history:
            kind = step.get("type")
            if (kind == "function_call" and step.get("id") in others) or (
                kind == "function_result" and step.get("call_id") in others
            ):
                foreign.append(step)
                continue
            if foreign:
                steps.append(transcript(foreign, pictures=1))
                foreign = []
            steps.append(_without_marks(step))
        if foreign:
            steps.append(transcript(foreign, pictures=1))
        return steps

    def stream(
        self, brain: Brain, ask: Ask, *, plain: bool = False, fresh: bool = False
    ) -> Iterator[Event]:
        assembler = StepAssembler()
        complete = False
        url = f"{self._base}/v1/interactions"
        for event in self._net.events(
            url, self._headers, self.body(brain, ask, plain), fresh=fresh
        ):
            kind = event.get("event_type")
            text = ""
            if kind == "step.start":
                step = event.get("step") or {}
                text = assembler.start(event.get("index", 0), step)
                if step.get("type") == "function_call":
                    yield "call", step.get("name", "")
            elif kind == "step.delta":
                text = assembler.delta(event.get("index", 0), event.get("delta"))
            elif kind == "error":
                raise event_failure(event.get("error"))
            elif kind == "interaction.completed" and not complete:
                status = str((event.get("interaction") or {}).get("status") or "")
                if status in ("failed", "cancelled", "budget_exceeded"):
                    raise Failure(BUSY)
                complete = True
                yield "done", _signed(assembler.finish(), "google")
                continue
            if not complete:
                yield ("text", text) if text else ("alive", "")
        if not complete:
            raise Failure(BUSY)

    def warm(self, brain: Brain) -> None:
        self._net.get(f"{self._base}/v1/models/{brain.id}", self._headers)


def _signed(reply: Reply, supplier: str) -> Reply:
    for step in reply.steps:
        step["_by"] = supplier
    return reply


# Everyone else


class Chat:
    """The chat completions format: Groq, Cerebras, and Ollama on this computer."""

    def __init__(self, net: Net, supplier: str, key: str, base: str):
        self._net, self._supplier, self._base = net, supplier, base
        self._headers = {"Authorization": f"Bearer {key}"} if key else {}

    def body(self, brain: Brain, ask: Ask, plain: bool) -> dict[str, Any]:
        history = [transcript(ask.history, pictures=1)] if plain else ask.history
        body: dict[str, Any] = {
            "model": brain.id,
            "messages": messages(history, ask.system, brain.pictures),
            "stream": True,
        }
        tools = tools_for(ask.skills, ask.controls, computer=False)
        if tools:
            body["tools"] = [
                {"type": "function", "function": {k: v for k, v in t.items() if k != "type"}}
                for t in tools
            ]
        level = brain.level(ask.effort)
        body["reasoning_effort"] = "none" if level == "minimal" else level
        return body

    def stream(
        self, brain: Brain, ask: Ask, *, plain: bool = False, fresh: bool = False
    ) -> Iterator[Event]:
        text = ""
        calls: dict[int, dict[str, str]] = {}
        ended = False
        for event in self._net.events(
            f"{self._base}/chat/completions",
            self._headers,
            self.body(brain, ask, plain),
            fresh=fresh,
            silence=brain.patience if brain.supplier == LOCAL else 45.0,
        ):
            if event.get("error"):
                raise event_failure(event["error"])
            choice = next(iter(event.get("choices") or []), None)
            if not isinstance(choice, dict):
                continue  # usage figures come in a last event without choices
            delta = choice.get("delta") or {}
            words = delta.get("content") or ""
            for part in delta.get("tool_calls") or []:
                index = int(part.get("index") or 0)
                asked = part.get("function") or {}
                if index not in calls:
                    calls[index] = {"id": "", "name": "", "arguments": ""}
                    yield "call", asked.get("name") or ""
                call = calls[index]
                call["id"] = call["id"] or str(part.get("id") or "")
                call["name"] = call["name"] or str(asked.get("name") or "")
                more = asked.get("arguments")
                call["arguments"] += more if isinstance(more, str) else json.dumps(more or {})
            if words:
                text += words
                yield "text", words
            else:
                yield "alive", ""
            ended = ended or bool(choice.get("finish_reason"))
        if not ended and not text and not calls:
            raise Failure(BUSY)
        yield "done", self._reply(text, calls)

    def _reply(self, text: str, calls: dict[int, dict[str, str]]) -> Reply:
        reply = Reply(text=text)
        if text:
            reply.steps.append(
                {"type": "model_output", "content": [{"type": "text", "text": text}]}
            )
        for _, call in sorted(calls.items()):
            made = FunctionCall(
                call["id"] or f"call-{uuid.uuid4().hex[:12]}",
                call["name"],
                _arguments(call["arguments"]),
            )
            reply.calls.append(made)
            reply.steps.append(
                {
                    "type": "function_call",
                    "id": made.id,
                    "name": made.name,
                    "arguments": made.arguments,
                }
            )
        return _signed(reply, self._supplier)

    def warm(self, brain: Brain) -> None:
        self._net.get(f"{self._base}/models", self._headers)


def messages(history: list[Step], system: str, pictures: int) -> list[dict[str, Any]]:
    """The conversation as chat messages. Only the newest pictures are kept, up to the limit."""
    left = pictures
    keep: set[int] = set()
    for step in reversed(history):
        for part in reversed(step.get("result") or step.get("content") or []):
            if part.get("type") == "image" and left > 0:
                keep.add(id(part))
                left -= 1

    def parts(content: Any) -> tuple[str, list[dict[str, Any]]]:
        if isinstance(content, str):
            return content, []
        words = "\n".join(p["text"] for p in content or [] if p.get("type") == "text")
        seen = [
            {
                "type": "image_url",
                "image_url": {"url": f"data:{p['mime_type']};base64,{p['data']}"},
            }
            for p in content or []
            if p.get("type") == "image" and id(p) in keep
        ]
        return words, seen

    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    views: list[dict[str, Any]] = []

    def flush() -> None:
        """Pictures cannot be part of a tool's answer here, so they follow it."""
        if views:
            note = {"type": "text", "text": "[The active window after those steps]"}
            out.append({"role": "user", "content": [*views, note]})
            views.clear()

    for step in history:
        kind = step.get("type")
        if kind != "function_result":
            flush()
        if kind == "user_input":
            words, seen = parts(step.get("content"))
            content: Any = [*seen, {"type": "text", "text": words}] if seen else words
            out.append({"role": "user", "content": content})
        elif kind == "model_output":
            words, _ = parts(step.get("content"))
            out.append({"role": "assistant", "content": words})
        elif kind == "function_call":
            call = {
                "id": step["id"],
                "type": "function",
                "function": {
                    "name": step["name"],
                    "arguments": json.dumps(step.get("arguments") or {}, ensure_ascii=False),
                },
            }
            if out[-1]["role"] == "assistant":
                out[-1].setdefault("tool_calls", []).append(call)
            else:
                out.append({"role": "assistant", "content": "", "tool_calls": [call]})
        elif kind == "function_result":
            words, seen = parts(step.get("result"))
            out.append({"role": "tool", "tool_call_id": step["call_id"], "content": words})
            views.extend(seen)
    flush()
    return out


# Models on this computer


def find_local(net: Net, base: str = OLLAMA) -> str:
    """The best model Ollama has here that can both see and use tools. Raises Failure."""
    names = [str(m.get("name")) for m in net.get(f"{base}/api/tags", {}, 1.5).get("models") or []]
    if not names:
        raise Failure(NEVER)
    able = []
    for name in names:
        try:
            answer = net.client().post(f"{base}/api/show", json={"model": name}, timeout=3.0)
            skills = answer.json().get("capabilities") or []
        except Exception as exc:
            log.info("Could not ask about a local model: %s", type(exc).__name__)
            continue
        if "tools" in skills and "vision" in skills:
            able.append(name)
    if not able:
        raise Failure(NEVER)
    # Small ones answer in seconds on a laptop. Large ones do not.
    liked = ("qwen3.5:4b", "gemma4:e4b", "qwen3.5", "gemma4", "qwen", "gemma")
    rank = {name: next((i for i, p in enumerate(liked) if name.startswith(p)), 9) for name in able}
    return min(able, key=lambda name: rank[name])


def check_key(net: Net, supplier: str, key: str, base: str = "") -> None:
    """Prove a key without spending a request on it. Raises Failure."""
    if not key.strip():
        raise Failure(KEY)
    if supplier == "google":
        Google(net, key, base or GOOGLE).warm(GEMINI[0])
    else:
        home = base or {"groq": GROQ, "cerebras": CEREBRAS}[supplier]
        Chat(net, supplier, key, home).warm(ON_GROQ)
