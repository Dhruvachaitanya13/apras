"""In-memory stand-ins for the desktop, the model and the interface."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from apras.core.model import Ask, FunctionCall, Reply
from apras.core.session import Step
from apras.desktop.base import Control, Element, Frame, Rect, Window
from apras.features.words import Box, Line, Page, Word


def window(app: str = "Mail", pid: int = 10, number: int = 1, title: str = "") -> Window:
    return Window(number, pid, app, title or app, Rect(100, 50, 1000, 500))


class FakeDesktop:
    def __init__(self, active: Window | None = None):
        self.active = active or window()
        self.elements: dict[tuple[int, int], Element] = {}
        self.focused: Element | None = None
        self.log: list[tuple[Any, ...]] = []
        self.captures = 0
        self.position = (0.0, 0.0)

    def active_window(self) -> Window | None:
        return self.active

    def capture(self, target: Window) -> Frame:
        self.captures += 1
        self.log.append(("capture", target.app))
        shade = bytes([self.captures % 256, 80, 120, 255])
        return Frame(20, 10, 80, shade * 200)

    def activate(self, target: Window) -> None:
        pass

    def element_at(self, x: float, y: float) -> Element | None:
        return self.elements.get((round(x), round(y)))

    def focused_element(self) -> Element | None:
        return self.focused

    def pointer(self) -> tuple[float, float]:
        return self.position

    def move(self, x: float, y: float) -> None:
        self.position = (x, y)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.position = (x, y)
        self.log.append(("click", round(x), round(y), button, count))

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        self.position = end
        self.log.append(("drag", start, end))

    def scroll(self, dx: float, dy: float) -> None:
        self.log.append(("scroll", dx, dy))

    def type_text(self, text: str) -> None:
        self.log.append(("type", text))

    def press(self, keys: list[str]) -> None:
        self.log.append(("press", *keys))

    def checks(self) -> list[Any]:
        return []

    def did(self, kind: str) -> list[tuple[Any, ...]]:
        return [entry for entry in self.log if entry[0] == kind]


class StillDesktop(FakeDesktop):
    """A window that only changes when a test says so."""

    def __init__(self, active: Window | None = None):
        super().__init__(active)
        self.look = 0
        self.pressed = 0

    def capture(self, target: Window) -> Frame:
        self.captures += 1
        self.log.append(("capture", target.app))
        rows = np.full((50, 100, 4), 250, np.uint8)
        rows[(self.look * 7) % 50 :, :, :3] = 20 + 40 * (self.look % 5)
        return Frame(100, 50, 400, rows.tobytes())

    def clicks(self) -> int:
        return self.pressed


def page(*lines: str, at: float = 0.1, column: float = 0.05) -> Page:
    """A page with one line of text under another. A bar in a line starts a second column."""
    found = []
    for number, line in enumerate(lines):
        for place, part in enumerate(line.split(" | ")):
            words, x = [], column + 0.5 * place
            for word in part.split():
                wide = 0.008 * len(word)
                words.append(Word(word, Box(x, at + 0.05 * number, wide, 0.03)))
                x += wide + 0.008
            if words:
                found.append(Line(tuple(words)))
    return Page(found)


class ReadableDesktop(FakeDesktop):
    """A desktop that can list its controls, as the macOS one does."""

    def __init__(self, active: Window | None = None, controls: list[Control] | None = None):
        super().__init__(active)
        self.listed = controls or [
            Control("button", "Reply", Rect(200, 100, 80, 30)),
            Control("field", "To", Rect(200, 150, 300, 30), "priya@example.com", editable=True),
            Control("field", "Password", Rect(200, 200, 300, 30), secure=True, editable=True),
            Control("button", "Send", Rect(200, 400, 80, 30)),
        ]

    def controls(self, target: Window) -> list[Control]:
        return self.listed

    def read_text(self, target: Window) -> str:
        return "All of the page"

    def press_control(self, control: Control) -> None:
        self.log.append(("press_control", control.label))

    def set_text(self, control: Control, text: str) -> None:
        self.log.append(("set_text", control.label, text))


class FakeHost:
    def __init__(self, answers: list[str] | None = None, page: str = "page"):
        self.answers = answers or []
        self.questions: list[tuple[str, str, bool]] = []
        self.actions: list[tuple[str, str]] = []
        self.said = ""
        self.looks = 0
        self.opened: list[tuple[str, str]] = []
        self.page = page
        self.shown: list[tuple[str, dict[str, Any]]] = []
        self.results: dict[str, dict[str, Any]] = {}
        self.views: list[Any] = []
        self.steps: list[dict[str, Any]] = []
        self.done: list[tuple[str, str]] = []
        self.before_answer: Callable[[], None] = lambda: None

    def on_text(self, text: str) -> None:
        self.said += text

    def on_thinking(self) -> None: ...

    def on_look(self, target: Window) -> None:
        self.looks += 1

    def on_view(self, view: Any) -> None:
        self.views.append(view)

    def guide(self, step: dict[str, Any]) -> tuple[str, str]:
        self.steps.append(step)
        self.before_answer()
        return self.done.pop(0) if self.done else ("next", "")

    def on_action(self, text: str, state: str) -> None:
        self.actions.append((text, state))

    def on_point(self, x: float, y: float) -> None: ...

    def on_notes(self) -> None: ...

    def confirm(self, question: str, app: str, can_remember: bool) -> str:
        self.questions.append((question, app, can_remember))
        self.before_answer()
        return self.answers.pop(0) if self.answers else "no"

    def open_browser(self, query: str, url: str) -> str:
        self.opened.append((query, url))
        return "Results"

    def read_browser(self) -> str:
        return self.page

    def show(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        self.shown.append((kind, data))
        return dict(self.results.get(kind, {"status": "ok"}))


class ScriptedModel:
    """Plays back replies and keeps a copy of what it was sent."""

    def __init__(self, *turns: str | list[tuple[str, dict[str, Any]]]):
        self.turns = list(turns)
        self.asks: list[Ask] = []
        self.seen: list[list[Step]] = []
        self.systems: list[str] = []
        self.efforts: list[str] = []
        self.count = 0

    def respond(self, ask: Ask, on_text: Callable[[str], None], cancel: threading.Event) -> Reply:
        import copy

        self.asks.append(ask)
        self.seen.append(copy.deepcopy(ask.history))
        self.systems.append(ask.system)
        self.efforts.append(ask.effort)
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            on_text(turn)
            step = {"type": "model_output", "content": [{"type": "text", "text": turn}]}
            return Reply([step], turn, [])
        reply = Reply()
        for name, arguments in turn:
            self.count += 1
            call_id = f"c{self.count}"
            reply.calls.append(FunctionCall(call_id, name, arguments))
            reply.steps.append(
                {"type": "function_call", "id": call_id, "name": name, "arguments": arguments}
            )
        return reply
