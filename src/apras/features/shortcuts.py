"""What "/" offers in the message box: Apras's own commands, and the user's."""

from __future__ import annotations

import re
from dataclasses import dataclass

MOST_OWN, LONGEST_NAME, LONGEST_PROMPT = 40, 24, 2000


@dataclass(frozen=True)
class Shortcut:
    name: str
    about: str
    icon: str = "square-slash"
    prompt: str = ""  # sent on its own; empty for commands that run on this computer
    asks: str = ""  # sent when something was typed after the name, in place of {}
    needs: str = ""  # what to type after it, when it does nothing without that
    lens: str = ""  # how the focus lens helps with it


BUILT_IN: tuple[Shortcut, ...] = (
    Shortcut("explain", "Explain this window, place by place", "scan-search",
             "Explain what is in this window.", "Explain in this window: {}", lens="explain"),
    Shortcut("this", "Circle something and ask about it", "lasso"),
    Shortcut("find", "Light up words in this window", "search", needs="the words to find"),
    Shortcut("important", "Mark what is worth reading", "highlighter",
             "What matters in this window?", "Mark what matters in this window for: {}",
             lens="important"),
    Shortcut("problems", "Mark mistakes and risky lines", "spell-check",
             "Find the problems in this window.", "Find problems in this window: {}",
             lens="problems"),
    Shortcut("draft", "Check my message before I send it", "circle-alert",
             "Check the message I have written in this window before I send it.",
             "Check the message I have written before I send it. {}", lens="draft"),
    Shortcut("guide", "Walk me through it, step by step", "footprints",
             asks="Walk me through this, one step at a time: {}", needs="what you want to do",
             lens="guide"),
    Shortcut("connect", "Show how things here are linked", "waypoints",
             "How are the parts of this window connected?",
             "Show how these are connected in this window: {}", lens="connect"),
    Shortcut("changed", "Show what is new in this window", "git-compare"),
    Shortcut("translate", "Translate this window in place", "languages",
             "Translate what is in this window into English.",
             "Translate what is in this window into {}.", lens="translate"),
    Shortcut("terms", "Explain the hard words here", "book-a",
             "Explain the hard words in this window.", "Explain these words in this window: {}",
             lens="terms"),
    Shortcut("tour", "Show me around this app", "compass",
             "Show me around this window.", "Show me around this window. I want to {}",
             lens="tour"),
    Shortcut("read", "Read this window to me", "book-open-text"),
    Shortcut("cover", "Cover the key facts and quiz me", "eye-off",
             "Cover the key facts in this window and quiz me.",
             "Cover the key facts in this window and quiz me on {}.", lens="quiz"),
    Shortcut("show", "Point out where to click", "map-pin",
             asks="Show me where to click in this window to {}", needs="what you want to do"),
    Shortcut("summarize", "The short version of this window", "file-text",
             "Summarize what is in this window.", "Summarize what is in this window: {}"),
    Shortcut("board", "Open the whiteboard, or say what to draw", "presentation",
             asks="Draw this on the whiteboard: {}"),
    Shortcut("chart", "Chart the numbers in this window", "chart-column",
             "Make a chart of the numbers in this window.", "Make a chart: {}"),
    Shortcut("checklist", "Turn this into steps to tick off", "list-checks",
             "Turn what is in this window into a checklist.", "Make a checklist: {}"),
    Shortcut("quiz", "Multiple choice questions on this", "circle-question-mark",
             "Quiz me on what is in this window, five questions.", "Quiz me, five questions: {}"),
    Shortcut("timer", "10m tea, or at 15:00 call home", "timer", needs="how long, then a name"),
    Shortcut("keep", "Keep this window to compare later", "bookmark"),
    Shortcut("compare", "Talk through how this differs from a kept one", "columns-2",
             "Compare this window with the one I kept. What is different?",
             "Compare this window with the one I kept as “{}”. What is different?"),
    Shortcut("contrast", "Check the text contrast here", "pipette",
             "Check the contrast of the main pieces of text in this window.",
             "Check the contrast in this window: {}"),
    Shortcut("calc", "Work out a sum", "calculator", needs="a sum, such as 1240 * 8%"),
    Shortcut("dictate", "Type what you say into this app", "keyboard"),
)  # fmt: skip
NAMES = {shortcut.name for shortcut in BUILT_IN}


@dataclass(frozen=True)
class Command:
    """One line that began with a slash."""

    shortcut: Shortcut
    rest: str

    @property
    def prompt(self) -> str:
        """What to ask the model. Empty when this runs on the computer instead."""
        if self.rest and self.shortcut.asks:
            return self.shortcut.asks.replace("{}", self.rest)
        if self.rest and self.shortcut.prompt:
            return f"{self.shortcut.prompt} {self.rest}"
        return self.shortcut.prompt


def clean_name(name: str) -> str:
    return re.sub(r"[^\w-]+", "-", name.strip().lower().lstrip("/")).strip("-")[:LONGEST_NAME]


def clean(own: dict[str, object]) -> dict[str, str]:
    """The user's shortcuts, without anything a hand-edited file could have broken."""
    kept: dict[str, str] = {}
    for name, prompt in own.items():
        name = clean_name(str(name))
        if name and name not in NAMES and isinstance(prompt, str) and prompt.strip():
            kept[name] = prompt.strip()[:LONGEST_PROMPT]
        if len(kept) >= MOST_OWN:
            break
    return kept


def every(own: dict[str, str]) -> list[Shortcut]:
    """Everything on offer, the user's first."""
    mine = [
        Shortcut(name, prompt.replace("{}", "…"), asks=prompt, needs="what goes in the gap")
        if "{}" in prompt
        else Shortcut(name, prompt, prompt=prompt)
        for name, prompt in own.items()
    ]
    return [*mine, *BUILT_IN]


def matching(text: str, own: dict[str, str]) -> list[Shortcut]:
    """What fits what has been typed so far. Nothing once the name is finished."""
    if not text.startswith("/") or re.search(r"\s", text):
        return []
    typed = text[1:].lower()
    offers = every(own)
    begins = [s for s in offers if s.name.startswith(typed)]
    return begins + [s for s in offers if typed and typed in s.name and s not in begins]


def parse(text: str, own: dict[str, str]) -> Command | None:
    match = re.match(r"^/([\w-]+)(?:\s+(.*))?$", text.strip(), re.S)
    if match is None:
        return None
    found = next((s for s in every(own) if s.name == match[1].lower()), None)
    return Command(found, (match[2] or "").strip()) if found else None


_DICTATE = re.compile(
    r"^(?:please )?(?:(?:start|begin|take) )?(?:dictation|dictating|dictate|take a dictation)"
    r"(?: please)?[.!]?$",
    re.I,
)
_STOP = re.compile(r"^(?:please )?(?:stop|end|finish) (?:the )?dictat(?:ion|ing)[.!]?$", re.I)


def wants_dictation(text: str) -> bool:
    return bool(_DICTATE.match(text.strip()))


def ends_dictation(text: str) -> bool:
    return bool(_STOP.match(text.strip()))
