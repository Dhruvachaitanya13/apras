"""Turns pinch gestures into scrolling in the active window, with a little momentum."""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from apras.config import Settings
from apras.desktop.base import Desktop, DesktopError

GAIN = 2.2  # window heights scrolled for one full frame height of hand movement
FRICTION = 3.4


class ScrollDriver(QObject):
    def __init__(self, desktop: Desktop | None, settings: Settings, failed: Callable[[str], None]):
        super().__init__()
        self._desktop, self._settings, self._failed = desktop, settings, failed
        self.held = False
        self._height = 800.0
        self._carry = 0.0
        self._speed = 0.0
        self._last = 0.0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._coast)

    def cancel(self) -> None:
        self.held = False
        self._timer.stop()

    def handle(self, kind: str, amount: float) -> None:
        if self._desktop is None:
            return
        try:
            if kind == "grab":
                self._grab()
            elif kind == "drag" and self.held:
                self._scroll(amount * self._height * GAIN)
            elif kind == "release" and self.held:
                self.held = False
                if amount:
                    self._speed = amount * self._height * GAIN
                    self._last = time.monotonic()
                    self._timer.start()
        except DesktopError as exc:
            self.cancel()
            self._failed(str(exc))

    def _grab(self) -> None:
        assert self._desktop is not None  # noqa: S101
        self._timer.stop()
        window = self._desktop.active_window()
        if window is None:
            return
        # Wheel events go to whatever is under the pointer, so keep it on the active window.
        if not window.bounds.contains(*self._desktop.pointer()):
            self._desktop.move(*window.bounds.center)
        self._height = window.bounds.height
        self._carry = 0.0
        self.held = True

    def _scroll(self, pixels: float) -> None:
        """Positive pixels means the hand moved down."""
        assert self._desktop is not None  # noqa: S101
        direction = -1.0 if self._settings.natural_scroll else 1.0
        self._carry += pixels * direction * self._settings.scroll_speed
        whole = int(self._carry)
        if whole:
            self._carry -= whole
            self._desktop.scroll(0, whole)

    def _coast(self) -> None:
        now = time.monotonic()
        dt, self._last = min(0.05, now - self._last), now
        self._speed *= max(0.0, 1 - FRICTION * dt)
        if abs(self._speed) < 24:
            self._timer.stop()
            return
        try:
            self._scroll(self._speed * dt)
        except DesktopError as exc:
            self.cancel()
            self._failed(str(exc))
