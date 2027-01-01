"""Keeps an eye on one window while something in it is lit up, so that the light stays in place.

It runs in a thread of its own and compares pictures of the active window in memory. Text is only
read again when the lit words themselves have moved or changed.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

from apras.core.imaging import to_image
from apras.desktop.base import Desktop, DesktopError, Frame, Rect, Window
from apras.desktop.executor import same
from apras.features.words import Box, Page

log = logging.getLogger(__name__)

TICK, QUICK = 0.25, 0.03
READ_AGAIN = 1.0  # while a window keeps changing, its text is read at most this often
AWAY_FOR = 90.0  # the user has moved on for good
NEAR = 26.0  # how close to a place a click has to be to count as a click on it
TYPED = 2.2  # typing has ended when nothing has changed for this long
SOMETHING = 0.12  # share of the window that changes when something has clearly happened

Gray = NDArray[np.uint8]


def gray(frame: Frame) -> Gray:
    """One channel of a picture, which is plenty to tell whether anything moved."""
    if frame.encoding == "bgra":
        flat = np.frombuffer(frame.data, np.uint8)[: frame.stride * frame.height]
        return flat.reshape(frame.height, frame.stride)[:, 1 : frame.width * 4 : 4]
    image = to_image(frame)
    image = image.convertToFormat(image.Format.Format_Grayscale8)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width()].copy()


def moved(a: Gray, b: Gray, boxes: Sequence[Box] = ()) -> float:
    """The share of pixels that differ, within some places or in the whole picture."""
    if a.shape != b.shape:
        return 1.0
    tall, wide = a.shape
    if not boxes:
        return _differ(a[::4, ::4], b[::4, ::4])
    most = 0.0
    for box in boxes:
        top, left = max(0, int(box.y * tall) - 3), max(0, int(box.x * wide) - 3)
        rows = slice(top, max(top + 1, int(box.bottom * tall) + 3))
        columns = slice(left, max(left + 1, int(box.right * wide) + 3))
        if a[rows, columns].size:
            most = max(most, _differ(a[rows, columns], b[rows, columns]))
    return most


def _differ(a: Gray, b: Gray) -> float:
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)) > 28).mean())


class Watcher:
    """Tells the interface what happens to a window. `send` is called from its own thread.

    page   the text has been read: (page, bounds)
    lost   the lit words have moved, and are being looked for
    moved  the window has a new place: bounds
    away   another window is in front
    back   this one is in front again
    gone   the user has moved on, and this watcher has ended
    did    the user has done the step they were shown: how
    """

    def __init__(
        self,
        desktop: Desktop,
        window: Window,
        send: Callable[[str, Any], None],
        read: Callable[[Frame], Page],
        frame: Frame | None = None,
        sleep: float = TICK,
    ):
        self._desktop, self.window = desktop, window
        self._send, self._read, self._tick = send, read, sleep
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._focus: tuple[Box, ...] = ()
        self._read_from = gray(frame) if frame is not None else None
        self._last = frame
        self._expected = ""
        self._since: Gray | None = None
        self._still_since = time.monotonic()
        self._read_at = 0.0
        self._told_lost = False
        threading.Thread(target=self._run, name="watcher", daemon=True).start()

    def focus(self, boxes: Sequence[Box]) -> None:
        """These places are lit now."""
        with self._lock:
            self._focus = tuple(boxes)

    def expect(self, kind: str) -> None:
        """Say when the user has done something at the lit place: "click", "type", or "" to stop."""
        with self._lock:
            self._expected = kind
            self._since = None

    def stop(self) -> None:
        self._stop.set()

    def _tell(self, kind: str, data: Any = None) -> None:
        if not self._stop.is_set():
            self._send(kind, data)

    def _run(self) -> None:
        try:
            self._watch()
        except Exception as exc:  # the light is a help, and never worth an error message
            log.warning("Stopped following the window: %s", type(exc).__name__)
            log.debug("Details", exc_info=True)
            self._tell("gone")

    def _watch(self) -> None:
        away = 0.0
        while not self._stop.is_set():
            if self._pause():
                self._settle()
                self._tell("did", "click")
                self.expect("")
                continue
            try:
                now = self._desktop.active_window()
            except DesktopError:
                now = None
            if now is None or now.id != self.window.id:
                if self._expected and now is not None and now.pid == self.window.pid:
                    self._settle()  # a dialog or a new window of the same app
                    self._tell("did", "window")
                    self.expect("")
                    return
                away += self._tick
                if away == 2 * self._tick:  # a menu or a notification may only pass through
                    self._tell("away")
                if away > AWAY_FOR:
                    self._tell("gone")
                    return
                continue
            if away >= 2 * self._tick:
                self._tell("back")
            away = 0.0
            if now.bounds != self.window.bounds:
                self.window = now
                self._tell("moved", now.bounds)
            with contextlib.suppress(DesktopError):
                self._compare(self._desktop.capture(now))

    def _pause(self) -> bool:
        """Wait for the next look. True when the user has clicked at the lit place meanwhile."""
        clicks = getattr(self._desktop, "clicks", None)
        if self._expected != "click" or clicks is None:
            self._stop.wait(self._tick)
            return False
        until, before = time.monotonic() + self._tick, clicks()
        while time.monotonic() < until and not self._stop.wait(QUICK):
            if clicks() != before and self._near():
                return True
            before = clicks()
        return False

    def _near(self) -> bool:
        x, y = self._desktop.pointer()
        with self._lock:
            boxes = self._focus
        return any(
            box.x - NEAR <= x <= box.x + box.width + NEAR
            and box.y - NEAR <= y <= box.y + box.height + NEAR
            for box in (place(b, self.window.bounds) for b in boxes)
        )

    def _settle(self) -> None:
        """Let the window finish reacting before anybody looks at it."""
        self._stop.wait(0.35)
        before = None
        for _ in range(6):
            with contextlib.suppress(DesktopError):
                active = self._desktop.active_window()
                frame = self._desktop.capture(active) if active is not None else None
                if frame is not None and before is not None and same(before, frame):
                    return
                before = frame
            self._stop.wait(0.15)

    def _compare(self, frame: Frame) -> None:
        now = time.monotonic()
        if self._last is None or not same(self._last, frame):
            self._still_since = now
        self._last = frame
        shades = gray(frame)
        if self._did(shades, now):
            return
        with self._lock:
            focus = self._focus
        if self._read_from is not None and moved(self._read_from, shades, focus) < (
            0.03 if focus else 0.004
        ):
            return
        if focus and self._read_from is not None and not self._told_lost:
            self._told_lost = True
            self._tell("lost")
        still = now - self._still_since >= self._tick * 0.9 or self._read_from is None
        if not still and now - self._read_at < READ_AGAIN:
            return
        self._read_at, self._read_from = now, shades
        page = self._read(frame)
        self._told_lost = False
        self._tell("page", (page, self.window))

    def _did(self, shades: Gray, now: float) -> bool:
        """Notice a finished step from what has changed in the window."""
        if not self._expected:
            return False
        if self._since is None:
            self._since = shades
            return False
        how = ""
        if self._expected == "type":
            with self._lock:
                focus = self._focus
            typed = moved(self._since, shades, focus) > 0.004
            if typed and now - self._still_since > TYPED:
                how = "type"
        elif moved(self._since, shades) > SOMETHING and now - self._still_since > self._tick:
            how = "changed"
        if how:
            self._tell("did", how)
            self.expect("")
        return bool(how)


def place(box: Box, bounds: Rect) -> Rect:
    """A part of a window as a place on the screen."""
    return Rect(
        bounds.x + box.x * bounds.width,
        bounds.y + box.y * bounds.height,
        box.w * bounds.width,
        box.h * bounds.height,
    )
