"""The desktop, as the rest of Apras sees it: one active window and nothing else."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

BROWSER_TITLE = "Apras Browser"


class DesktopError(Exception):
    """A failure with a message that is ready to show to the user."""


class PermissionNeeded(DesktopError):
    """The operating system has not granted something Apras needs."""


@dataclass(frozen=True)
class Rect:
    """Screen coordinates in the units of the input backend: points on macOS, else pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height

    def at(self, nx: float, ny: float) -> tuple[float, float]:
        """Map the models' 0-999 grid to a point that is always inside the window."""
        nx, ny = min(999.0, max(0.0, nx)), min(999.0, max(0.0, ny))
        return self.x + (nx + 0.5) / 1000 * self.width, self.y + (ny + 0.5) / 1000 * self.height


@dataclass(frozen=True)
class Window:
    id: int
    pid: int
    app: str
    title: str
    bounds: Rect


@dataclass(frozen=True)
class Element:
    """What the accessibility API says is really under a point."""

    role: str = ""
    label: str = ""
    secure: bool = False


@dataclass(frozen=True)
class Control:
    """One button, link or field in the active window, as the operating system describes it."""

    kind: str
    label: str
    bounds: Rect
    value: str = ""
    secure: bool = False
    editable: bool = False
    handle: Any = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Frame:
    """One window's pixels, held in memory only."""

    width: int
    height: int
    stride: int
    data: bytes
    encoding: str = "bgra"  # raw 32-bit pixels, or "bmp" for a complete bitmap file in memory


@dataclass(frozen=True)
class Check:
    """One line of `apras doctor`."""

    name: str
    ok: bool
    detail: str
    required: bool = True


class Desktop(Protocol):
    def active_window(self) -> Window | None: ...
    def capture(self, window: Window) -> Frame: ...
    def activate(self, window: Window) -> None: ...
    def element_at(self, x: float, y: float) -> Element | None: ...
    def focused_element(self) -> Element | None: ...
    def pointer(self) -> tuple[float, float]: ...
    def move(self, x: float, y: float) -> None: ...
    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None: ...
    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None: ...
    def scroll(self, dx: float, dy: float) -> None:
        """Scroll at the pointer. Positive dy reveals content further down."""
        ...

    def type_text(self, text: str) -> None: ...
    def press(self, keys: list[str]) -> None: ...
    def checks(self) -> list[Check]: ...


@runtime_checkable
class Readable(Protocol):
    """A desktop that can also list a window's controls and use them directly.

    Pressing a button by reference takes milliseconds and cannot miss, so models are offered these
    tools wherever the operating system supports them.
    """

    def controls(self, window: Window) -> list[Control]: ...
    def read_text(self, window: Window) -> str: ...
    def press_control(self, control: Control) -> None: ...
    def set_text(self, control: Control, text: str) -> None: ...


def pick_active(
    stack: Iterable[Window], own_pid: int, front_pid: int | None = None
) -> Window | None:
    """Choose the active window from a front-to-back list.

    Apras's own panel is skipped, so asking a question does not make Apras look at itself. Its
    browser window is the exception, because the user may want help with the page in it.
    """
    first: Window | None = None
    for window in stack:
        if window.bounds.width < 60 or window.bounds.height < 60:
            continue
        if window.pid == own_pid:
            if not window.title.endswith(BROWSER_TITLE):
                continue
            return window
        if front_pid is None or front_pid == own_pid or window.pid == front_pid:
            return window
        first = first or window
    return first
