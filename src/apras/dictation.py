"""Types what the user says into the app they are in, and stops the moment that is not right."""

from __future__ import annotations

import logging
import queue
import re
import threading
from collections.abc import Callable

from apras.core.policy import may_look
from apras.desktop.base import Desktop, DesktopError, Window

log = logging.getLogger(__name__)

QUIET_ROUNDS = 5  # about half a minute without a word


class Typist:
    """One dictation. Text goes from the microphone process to the keyboard, never to a server.

    This is deliberately not a Qt object. Its thread can be the last to let go of it, and Qt
    objects must not be deleted from a background thread.

    `on_typed` gets each piece of text. `on_stopped` gets this object and the reason, when the end
    was not the user's doing. Both are called from the thread.
    """

    def __init__(
        self,
        desktop: Desktop,
        window: Window,
        on_typed: Callable[[str], None],
        on_stopped: Callable[[Typist, str], None],
    ):
        self._desktop, self.window = desktop, window
        self._on_typed, self._on_stopped = on_typed, on_stopped
        self._waiting: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._over = threading.Event()
        self._quiet = 0
        self._begun = False
        threading.Thread(target=self._work, name="dictation", daemon=True).start()

    @staticmethod
    def refusal(desktop: Desktop, window: Window | None) -> str:
        """Why dictation cannot start here, or nothing."""
        if window is None:
            return "Click in the app you want to dictate into, then try again."
        if not may_look(window.app):
            return f"Apras never types into {window.app}."
        focused = desktop.focused_element()
        if focused is not None and focused.secure:
            return "Apras never types into password fields."
        return ""

    def add(self, text: str) -> None:
        self._quiet = 0
        self._waiting.put(text)

    def quiet(self) -> bool:
        """Count a silent round. True when it is time to give up."""
        self._quiet += 1
        return self._quiet >= QUIET_ROUNDS

    def end(self) -> None:
        self._waiting.put(None)

    def _work(self) -> None:
        while (text := self._waiting.get()) is not None and not self._over.is_set():
            try:
                self._type(text)
            except DesktopError as exc:
                self._over.set()
                self._on_stopped(self, str(exc))
            except Exception as exc:
                log.warning("Dictation failed: %s", type(exc).__name__)
                self._over.set()
                self._on_stopped(self, "Dictation stopped working. Try again.")

    def _type(self, text: str) -> None:
        now = self._desktop.active_window()
        if now is None or now.pid != self.window.pid:
            raise DesktopError(f"You left {self.window.app}, so dictation stopped.")
        self._desktop.activate(now)
        problem = self.refusal(self._desktop, now)
        if problem:
            raise DesktopError(problem)
        # Sound recognition can produce line breaks, and Return would send a chat message.
        text = re.sub(r"\s+", " ", text).strip()
        piece = f" {text}" if self._begun else text
        for start in range(0, len(piece), 40):
            self._desktop.type_text(piece[start : start + 40])
        self._begun = True
        self._on_typed(text)
