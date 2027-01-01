"""Runs approved actions, and only inside the window the user was in when they asked."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, Generic, TypeVar

import numpy as np

from apras.desktop.base import Control, Desktop, DesktopError, Element, Frame, Readable, Window
from apras.desktop.keys import normalise

# How long an action needs before the window can have reacted. Bigger changes, such as a menu
# opening, are waited for by comparing pictures until nothing moves.
SETTLE = {"type": 0.04, "press_key": 0.10, "hotkey": 0.10, "scroll": 0.12, "set_text": 0.04}
SETTLE_DEFAULT = 0.14
CHANGES = {
    "click", "double_click", "right_click", "middle_click", "drag_and_drop", "press_key", "hotkey",
    "press_control", "scroll",
}  # fmt: skip
STILL_AFTER, STILL_LIMIT = 0.08, 0.7
TAKEOVER_DISTANCE = 30.0
MAX_TYPE = 4000
FOLLOW_WITHIN = 3.0  # an app that comes up this soon after a step was probably opened by it
AWAY_LIMIT, AWAY_BRIEFLY = 6.0, 0.7  # how long the app may be behind another one
HANDS_OFF, HANDS_LIMIT = 0.9, 45.0  # the mouse has been let go after this long without moving
POLL = 0.1


def same(a: Frame, b: Frame) -> bool:
    """Whether two pictures match, give or take a blinking cursor or a small spinner."""
    if len(a.data) != len(b.data):
        return False
    if a.data == b.data:
        return True
    step = max(4, len(a.data) // 40_000)
    first = np.frombuffer(a.data, np.uint8)[::step].astype(np.int16)
    second = np.frombuffer(b.data, np.uint8)[::step].astype(np.int16)
    return float((np.abs(first - second) > 12).mean()) < 0.002


class Interrupted(DesktopError):
    """The user moved on, so Apras stopped."""


class MovedTo(DesktopError):
    """Another app came to the front right after one of Apras's own steps, such as opening a link.

    It could also have been the user, so nothing happens there until they have been asked.
    """

    def __init__(self, window: Window):
        super().__init__(f"{window.app} came to the front.")
        self.window = window


class TakenOver(DesktopError):
    """The user is using the mouse. Apras waits, and goes on when they are done."""


T = TypeVar("T")


class Background(Generic[T]):
    """One piece of work in a thread of its own. Its error, if any, comes out of `result`."""

    def __init__(self, work: Callable[[], T]):
        self._box: list[T] = []
        self._error: BaseException | None = None
        self._work = work
        self._thread = threading.Thread(target=self._run, name="reading", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._box.append(self._work())
        except BaseException as exc:  # handed over, not handled
            self._error = exc

    def result(self) -> T:
        self._thread.join()
        if self._error is not None:
            raise self._error
        return self._box[0]


class Executor:
    def __init__(
        self,
        desktop: Desktop,
        on_point: Callable[[float, float], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._desktop = desktop
        self._on_point = on_point or (lambda x, y: None)
        self._sleep = sleep
        self._last_pointer: tuple[float, float] | None = None
        self.target: Window | None = None
        self._controls: dict[int, Control] = {}
        self._moving = False
        self._acted = 0.0  # when the last step that can change something was taken
        self._seen: Frame | None = None
        self.frame: Frame | None = None  # the newest picture, for finding words in it
        self.changed = True  # whether the last look differed from the one before
        self.cancelled: Callable[[], bool] = lambda: False

    def begin(self) -> Window | None:
        """Lock on to the active window for the length of one task."""
        self._last_pointer = None
        self._controls = {}
        self._moving = False
        self._acted = 0.0
        self._seen, self.changed, self.frame = None, True, None
        self.target = self._desktop.active_window()
        return self.target

    def user_attended(self) -> None:
        """The user just answered a confirmation, so the pointer has moved for a good reason."""
        self._last_pointer = None

    def user_acted(self) -> None:
        """The user has just done a step themselves, so the window may be about to change."""
        self._last_pointer, self._moving, self._acted = None, True, time.monotonic()

    def verify(self) -> Window:
        """The window to work in. Raises if the user has moved on or is using the mouse."""
        current = self._desktop.active_window()
        if self.target is None:
            self.target = current
        if current is None or not self._ours(current):
            current = self._wait_for_return()
        self.target = current  # same app: follow it into dialogs and new windows
        if self._pointer_moved():
            raise TakenOver("You are using the mouse, so I am waiting.")
        return current

    def _ours(self, window: Window) -> bool:
        target = self.target
        return (
            target is None
            or window.id == target.id
            or (bool(window.pid) and window.pid == target.pid)
        )

    def follow(self, window: Window) -> None:
        """Go on in another app, which the user has just agreed to."""
        self.target, self._last_pointer, self._controls = window, None, {}

    def _pointer_moved(self) -> bool:
        if self._last_pointer is None:
            return False
        x, y = self._desktop.pointer()
        dx, dy = x - self._last_pointer[0], y - self._last_pointer[1]
        return bool((dx * dx + dy * dy) ** 0.5 > TAKEOVER_DISTANCE)

    def _wait_for_return(self) -> Window:
        """Give the app a moment to come back: notifications and menus take the front briefly."""
        opened = time.monotonic() - self._acted < FOLLOW_WITHIN and not self._pointer_moved()
        limit = AWAY_BRIEFLY if opened else AWAY_LIMIT
        waited, current = 0.0, None
        while waited < limit and not self.cancelled():
            self._sleep(POLL)
            waited += POLL
            current = self._desktop.active_window()
            if current is not None and self._ours(current):
                return current
        if current is None:
            raise Interrupted("There is no active window to work in.")
        if opened:
            raise MovedTo(current)
        raise Interrupted(f"You switched to {current.app}, so I stopped.")

    def wait_for_hands_off(self) -> None:
        """Return once the mouse has been still for a moment. The next step may use it again."""
        place, still, waited = self._desktop.pointer(), 0.0, 0.0
        while still < HANDS_OFF and not self.cancelled():
            if waited > HANDS_LIMIT:
                raise Interrupted("You were using the mouse for a while, so I stopped.")
            self._sleep(POLL)
            waited += POLL
            now = self._desktop.pointer()
            still = still + POLL if now == place else 0.0
            place = now
        self._last_pointer = None

    def element_for(self, name: str, args: dict[str, Any], window: Window) -> Element | None:
        """Ask the operating system what an action would really touch."""
        if name in ("press_control", "set_text"):
            control = self.control(args)
            return Element(control.kind, control.label, control.secure)
        if name in ("press_key", "hotkey", "type"):
            return self._desktop.focused_element()
        if "x" in args and "y" in args:
            return self._desktop.element_at(*window.bounds.at(float(args["x"]), float(args["y"])))
        if "start_x" in args and "start_y" in args:
            return self._desktop.element_at(
                *window.bounds.at(float(args["start_x"]), float(args["start_y"]))
            )
        return None

    def run(self, name: str, args: dict[str, Any], cancel: threading.Event) -> None:
        window = self.verify()
        self._moving = self._moving or name in CHANGES or bool(args.get("press_enter"))
        if name == "take_screenshot":
            return
        if name == "wait":
            cancel.wait(min(10.0, max(0.1, float(args.get("seconds") or 1))))
            return
        self._desktop.activate(window)
        window = self._desktop.active_window() or window
        if self.target is None or window.pid != self.target.pid:
            window = self._wait_for_return()
        bounds = window.bounds

        if name in ("press_key", "hotkey"):
            self._desktop.press(normalise(args.get("keys") or args.get("key") or []))
        elif name in ("press_control", "set_text"):
            control = self.control(args)
            self._on_point(*control.bounds.center)
            assert isinstance(self._desktop, Readable)  # noqa: S101
            if name == "press_control":
                self._desktop.press_control(control)
            else:
                text = str(args.get("text") or "")
                if len(text) > MAX_TYPE:
                    raise DesktopError("That text is too long to type in one go.")
                self._desktop.set_text(control, text)
        elif name == "type":
            text = str(args.get("text") or "")
            if len(text) > MAX_TYPE:
                raise DesktopError("That text is too long to type in one go.")
            for offset in range(0, len(text), 40):
                if cancel.is_set():
                    return
                self._desktop.type_text(text[offset : offset + 40])
            if args.get("press_enter"):
                self._desktop.press(["enter"])
        elif name == "drag_and_drop":
            start = bounds.at(float(args["start_x"]), float(args["start_y"]))
            end = bounds.at(float(args["end_x"]), float(args["end_y"]))
            self._on_point(*start)
            self._desktop.drag(start, end)
            self._last_pointer = end
        else:
            point = bounds.at(float(args["x"]), float(args["y"]))
            self._on_point(*point)
            self._desktop.move(*point)
            self._last_pointer = point
            if name == "scroll":
                self._scroll(args, bounds.width, bounds.height)
            elif name != "move":
                button = {"right_click": "right", "middle_click": "middle"}.get(name, "left")
                count = {"double_click": 2, "triple_click": 3}.get(name, 1)
                self._desktop.click(*point, button=button, count=count)
        if name in CHANGES or args.get("press_enter"):
            self._acted = time.monotonic()
        self._sleep(SETTLE.get(name, SETTLE_DEFAULT))

    # Seeing

    def look(
        self, window: Window, encode: Callable[[Frame], dict[str, str]], listed: bool
    ) -> tuple[dict[str, str], list[Control]]:
        """The window's picture, and its controls when they are wanted, read at the same time."""
        if not listed or not isinstance(self._desktop, Readable):
            self._controls = {}
            return encode(self._compare(self.picture(window))), []
        if self._moving:  # what is there to read depends on when the window comes to rest
            frame = self.picture(window)
            reading = Background(lambda: self.list_controls(window))
        else:
            reading = Background(lambda: self.list_controls(window))
            frame = self.picture(window)
        return encode(self._compare(frame)), reading.result()

    def _compare(self, frame: Frame) -> Frame:
        self.changed = self._seen is None or not same(self._seen, frame)
        self._seen = frame
        return frame

    def picture(self, window: Window) -> Frame:
        """Capture the window once it has stopped changing after the last action."""
        frame = self._desktop.capture(window)
        waited = 0.0
        while self._moving and waited < STILL_LIMIT:
            self._sleep(STILL_AFTER)
            waited += STILL_AFTER
            before, frame = frame, self._desktop.capture(window)
            if same(before, frame):
                break
        self._moving = False
        self.frame = frame
        return frame

    def list_controls(self, window: Window) -> list[Control]:
        """Number the window's controls, so the model can name one instead of aiming at it."""
        self._controls = {}
        if isinstance(self._desktop, Readable):
            self._controls = dict(enumerate(self._desktop.controls(window), start=1))
        return list(self._controls.values())

    def control(self, args: dict[str, Any]) -> Control:
        found = self._controls.get(int(args["id"]))
        if found is None:
            raise DesktopError("That control is not in the list. Look at the window again.")
        return found

    def _scroll(self, args: dict[str, Any], width: float, height: float) -> None:
        amount = min(999.0, max(1.0, float(args.get("magnitude_in_pixels") or 300))) / 1000
        dx, dy = {
            "up": (0.0, -amount * height),
            "down": (0.0, amount * height),
            "left": (-amount * width, 0.0),
            "right": (amount * width, 0.0),
        }.get(str(args.get("direction", "down")).lower(), (0.0, amount * height))
        self._desktop.scroll(dx, dy)
