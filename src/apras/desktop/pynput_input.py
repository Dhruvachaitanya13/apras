"""Mouse and keyboard output for Windows and X11.

Only pynput's controllers are used. Its listeners, which can record every key press, are never
imported or started anywhere in Apras.
"""

from __future__ import annotations

import atexit
import time
from typing import Any

SPECIAL = {
    "ctrl": "ctrl", "cmd": "cmd", "alt": "alt", "shift": "shift", "enter": "enter", "tab": "tab",
    "space": "space", "backspace": "backspace", "delete": "delete", "esc": "esc", "up": "up",
    "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
    "pageup": "page_up", "pagedown": "page_down", **{f"f{n}": f"f{n}" for n in range(1, 13)},
}  # fmt: skip


class PynputInput:
    def __init__(self, mouse: Any, keyboard: Any) -> None:
        self._mouse_module, self._keyboard_module = mouse, keyboard
        self._mouse = mouse.Controller()
        self._keyboard = keyboard.Controller()
        atexit.register(self.close)

    def close(self) -> None:
        """Let go of the controllers while Python can still close their X connections cleanly."""
        self._mouse = self._keyboard = None

    def pointer(self) -> tuple[float, float]:
        x, y = self._mouse.position
        return float(x), float(y)

    def move(self, x: float, y: float) -> None:
        self._mouse.position = (round(x), round(y))
        time.sleep(0.02)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.move(x, y)
        self._mouse.click(getattr(self._mouse_module.Button, button), count)

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        button = self._mouse_module.Button.left
        self.move(*start)
        self._mouse.press(button)
        try:
            for step in range(1, 21):
                t = step / 20
                self.move(
                    start[0] + (end[0] - start[0]) * t,
                    start[1] + (end[1] - start[1]) * t,
                )
        finally:
            self._mouse.release(button)

    def type_text(self, text: str) -> None:
        self._keyboard.type(text)

    def press(self, keys: list[str]) -> None:
        resolved = [
            getattr(self._keyboard_module.Key, SPECIAL[key]) if key in SPECIAL else key
            for key in keys
        ]
        held: list[Any] = []
        try:
            for key in resolved:
                self._keyboard.press(key)
                held.append(key)
                time.sleep(0.01)
        finally:
            for key in reversed(held):
                self._keyboard.release(key)
