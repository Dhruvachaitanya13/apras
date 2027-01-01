"""Everything Apras remembers. It lives in RAM and disappears when the process ends."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field, replace
from typing import Any

from apras.desktop.base import Window
from apras.features.marks import strip
from apras.features.words import Page

Step = dict[str, Any]

MAX_NOTES = 24
MAX_NOTE_LENGTH = 280
MAX_TURNS = 12
MAX_KEPT = 4
CONTROLS = "[Controls in this window]"
SCREENSHOT_GONE = "[This screenshot was discarded. Take a new one if you need to look again.]"
READ_KEPT = 1500  # how much of a page or window that was read is worth keeping for a follow-up


class SessionNotes:
    """Small facts the user asked Apras to keep for this session."""

    def __init__(self) -> None:
        self._notes: dict[str, str] = {}
        self._lock = threading.Lock()

    def remember(self, key: str, value: str) -> str:
        key = " ".join(key.split())[:60].lower()
        value = " ".join(value.split())[:MAX_NOTE_LENGTH]
        if not key or not value:
            raise ValueError("A note needs a name and a value.")
        with self._lock:
            if key not in self._notes and len(self._notes) >= MAX_NOTES:
                self._notes.pop(next(iter(self._notes)))
            self._notes[key] = value
        return key

    def forget(self, key: str) -> bool:
        with self._lock:
            return self._notes.pop(" ".join(key.split()).lower(), None) is not None

    def clear(self) -> None:
        with self._lock:
            self._notes.clear()

    def items(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._notes.items())

    def __len__(self) -> int:
        return len(self._notes)


@dataclass(frozen=True)
class Kept:
    """One window the user asked Apras to hold on to."""

    app: str
    parts: list[dict[str, Any]] = field(repr=False)
    window: int = 0
    page: Page | None = field(default=None, repr=False)  # its text, once that has been read here


class Shelf:
    """What outlives a single request: windows kept for comparing, and what is on the board."""

    def __init__(self) -> None:
        self._kept: dict[str, Kept] = {}
        self._lock = threading.Lock()
        self.board = 0  # how many things are on the whiteboard
        self.board_in_front = False  # it is what the user is looking at, so "this" means the board

    def keep(self, name: str, app: str, parts: list[dict[str, Any]], window: int = 0) -> str:
        name = " ".join(name.split())[:40].lower() or app.lower()
        with self._lock:
            self._kept.pop(name, None)
            while len(self._kept) >= MAX_KEPT:
                self._kept.pop(next(iter(self._kept)))
            self._kept[name] = Kept(app, parts, window)
        return name

    def add_page(self, name: str, page: Page) -> None:
        with self._lock:
            if name in self._kept:
                self._kept[name] = replace(self._kept[name], page=page)

    def latest(self, window: Window) -> tuple[str, Page] | None:
        """The name and text of what was last kept from a window, or failing that from its app."""
        with self._lock:
            kept = [(n, k, k.page) for n, k in reversed(self._kept.items()) if k.page is not None]
        for mine in (lambda k: k.window == window.id, lambda k: k.app == window.app):
            for name, one, page in kept:
                if mine(one):
                    return name, page
        return None

    def get(self, name: str) -> Kept | None:
        with self._lock:
            found = self._kept.get(" ".join(name.split()).lower())
            return found or (next(iter(self._kept.values())) if len(self._kept) == 1 else None)

    def forget(self, name: str) -> None:
        with self._lock:
            self._kept.pop(name, None)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()

    def items(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(name, kept.app) for name, kept in self._kept.items()]

    def __len__(self) -> int:
        return len(self._kept)


def _words(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(p["text"] for p in content or [] if p.get("type") == "text")


def transcript(history: list[Step], pictures: int = 0) -> Step:
    """Any stretch of conversation as one plain message, with its newest pictures.

    Models disagree about how earlier steps must be sent back. All of them accept text, so this is
    how a conversation moves between suppliers, and what is tried when a request is refused.
    """
    lines: list[str] = []
    seen: list[dict[str, Any]] = []
    whole = any(step.get("type") == "user_input" for step in history)
    for step in history:
        kind = step.get("type")
        if kind == "user_input":
            lines.append(f"User: {_words(step.get('content'))}")
        elif kind == "model_output":
            lines.append(f"You: {_words(step.get('content'))}")
        elif kind == "function_call":
            given = {k: v for k, v in (step.get("arguments") or {}).items() if k != "intent"}
            lines.append(f"You used {step.get('name')} {json.dumps(given, ensure_ascii=False)}")
        elif kind == "function_result":
            lines.append(f"Result: {_words(step.get('result'))[:12_000]}")
        for part in step.get("result") or step.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "image":
                seen.append(part)
    if whole and len(lines) == 1:
        text = lines[0].removeprefix("User: ")
    elif whole:
        text = "[The conversation so far. Go on from here.]\n" + "\n".join(lines)
    else:
        text = "[The steps you have already taken for this request]\n" + "\n".join(lines)
    newest = [dict(part) for part in seen[-pictures:]] if pictures else []
    return {"type": "user_input", "content": [*newest, {"type": "text", "text": text}]}


class History:
    """The conversation, as the steps the Interactions API expects.

    Requests are sent with `store=false`, so the client resends history each time. Screenshots are
    stripped as soon as they are stale: at most `keep` stay while a task runs, none once it ends.
    A finished exchange is shortened to what was said, so that later questions stay quick.
    """

    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.skills: frozenset[str] = frozenset()  # what the last request needed

    def add_user(self, text: str, view: list[dict[str, Any]] | None = None) -> None:
        """Add a message. `view` is the active window, when it is sent with the question."""
        content = [*(view or []), {"type": "text", "text": text}]
        self.steps.append({"type": "user_input", "content": content})
        self._trim()

    def extend(self, steps: list[Step]) -> None:
        self.steps.extend(steps)

    def drop_screenshots(self, keep: int = 0) -> None:
        """Replace pictures and lists of controls with a note, newest `keep` pictures excepted."""
        groups_seen = 0
        previous_payload: str | None = None
        for step in reversed(self.steps):
            holder = {"function_result": "result", "user_input": "content"}.get(step["type"], "")
            result = step.get(holder)
            if not isinstance(result, list):
                continue
            for part in result:
                if part.get("type") == "image" and part.get("data") != previous_payload:
                    groups_seen += 1
                    previous_payload = part.get("data")
            if groups_seen <= keep:
                continue
            step[holder] = [
                {"type": "text", "text": SCREENSHOT_GONE} if part.get("type") == "image" else part
                for part in result
                if not str(part.get("text", "")).startswith(CONTROLS)
            ]

    def settle(self, start: int, done: list[str]) -> None:
        """Shorten a finished exchange to the question, the answer and what was done.

        Lists of controls, page texts and the back and forth with tools can be a hundred times
        longer than the answer. Sent again with every later question, they would slow all of them.
        """
        turn = self.steps[start:]
        if not turn or turn[0].get("type") != "user_input":
            return
        asked = _words(
            [p for p in turn[0]["content"] if not str(p.get("text", "")).startswith(CONTROLS)]
        )
        said = "\n\n".join(
            text
            for s in turn
            if s.get("type") == "model_output" and (text := strip(_words(s["content"])))
        )
        read = [
            text[:READ_KEPT]
            for s in turn
            if s.get("type") == "function_result"
            and s.get("name") in ("open_browser", "read_browser_page", "read_window")
            and (text := _words(s.get("result")))
        ]
        notes = []
        if done:
            notes.append("Done for this request: " + "; ".join(done[-12:]) + ".")
        if read:
            notes.append("Read for this request, shortened: " + "\n".join(read[-2:]))
        question = "\n\n".join([asked, *(f"[{note}]" for note in notes)])
        self.steps[start:] = [
            {"type": "user_input", "content": [{"type": "text", "text": question}]},
            {
                "type": "model_output",
                "content": [{"type": "text", "text": said.strip() or "Done."}],
            },
        ]

    def rollback(self, length: int) -> None:
        """Forget a turn that failed half way, so the next request is still well formed."""
        del self.steps[length:]

    def clear(self) -> None:
        self.steps.clear()
        self.skills = frozenset()

    def _trim(self) -> None:
        starts = [i for i, step in enumerate(self.steps) if step["type"] == "user_input"]
        if len(starts) > MAX_TURNS:
            del self.steps[: starts[-MAX_TURNS]]
