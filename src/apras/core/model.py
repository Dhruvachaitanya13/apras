"""What the rest of Apras knows about models: a question goes in, a reply comes out."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from apras.core.session import Step


class ModelError(Exception):
    """A failure with a message that is ready to show to the user.

    `kind` tells the interface what to offer: "key" leads to Settings, everything else to another
    try.
    """

    def __init__(self, message: str, kind: str = ""):
        super().__init__(message)
        self.kind = kind


class Cancelled(Exception):
    """The user stopped the task."""


@dataclass
class FunctionCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Reply:
    steps: list[Step] = field(default_factory=list)
    text: str = ""
    calls: list[FunctionCall] = field(default_factory=list)
    by: str = ""  # the model that answered, by the name people know
    waited: float = 0.0  # seconds until the first word or action
    cut: bool = False  # the connection dropped, and this is what had arrived


@dataclass
class Ask:
    """Everything one request needs, whichever model ends up answering it."""

    history: list[Step]
    system: str
    skills: frozenset[str] = frozenset()  # which groups of tools to offer: see core.tools
    controls: bool = False  # this desktop can list a window's buttons and fields
    effort: str = "minimal"
    hard: bool = False  # start with the strongest model instead of the quickest


class ModelClient(Protocol):
    def respond(
        self, ask: Ask, on_text: Callable[[str], None], cancel: threading.Event
    ) -> Reply: ...
