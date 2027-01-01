"""The macOS backend and the whole app, against another real app on a real Mac.

Needs QT_QPA_PLATFORM=cocoa, a screen, and the Screen Recording and Accessibility permissions.
GitHub's Macs have all of them.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

import pytest

from conftest import OtherApp, wait_for
from fake_gemini import FakeGemini, call, text

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") != "cocoa",
    reason="needs a Mac with a screen and QT_QPA_PLATFORM=cocoa",
)
HEIGHT = 500  # of the other app's content, below its title bar


@pytest.fixture
def desktop(qt: Any) -> Any:
    from apras.desktop.macos import MacDesktop

    made = MacDesktop()
    if not all(check.ok for check in made.checks() if check.required):
        pytest.skip("needs the Screen Recording and Accessibility permissions")
    return made


@pytest.fixture
def launch(qt: Any, desktop: Any) -> Iterator[Callable[..., Any]]:
    """Open another app, bring it to the front, and return it with its window."""
    apps: list[OtherApp] = []

    def start(title: str, x: int, color: str = "#ffffff") -> tuple[OtherApp, Any]:
        other = OtherApp(title, x, color)
        apps.append(other)
        found: list[Any] = []

        def on_screen() -> bool:
            found[:] = [w for w in desktop._stack() if w.pid == other.process.pid]
            return bool(found)

        assert wait_for(qt, on_screen, 10), "its window never appeared"
        window = found[0]
        away(qt, lambda: desktop.activate(window))
        assert wait_for(
            qt, lambda: (front := desktop.active_window()) and front.id == window.id, 5
        ), f"{desktop.active_window()} is in front"
        return other, desktop.active_window()

    yield start
    for other in apps:
        other.close()


def away(qt: Any, work: Callable[[], Any]) -> Any:
    """Do something in the background while the interface keeps running, as in the app."""
    result: list[Any] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            result.append(work())
        except BaseException as exc:
            failed.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert wait_for(qt, lambda: not thread.is_alive(), 30)
    if failed:
        raise failed[0]
    return result[0]


def color_at(frame: Any, x: float, y: float) -> tuple[int, int, int]:
    """The colour at a fraction of the picture."""
    from apras.core.imaging import to_image

    image = to_image(frame)
    color = image.pixelColor(int(x * image.width()), int(y * image.height()))
    return color.red(), color.green(), color.blue()


def on_top() -> list[str]:
    """What is on the screen above ordinary windows. A dialog of macOS could take a click."""
    import Quartz

    shown = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
    return [
        f"{one.get('kCGWindowOwnerName')}: {dict(one['kCGWindowBounds'])}"
        for one in shown
        if 0 < one["kCGWindowLayer"] < 20
    ]


def last(other: OtherApp, key: str, value: str, seconds: float = 8.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if other.wait(key, seconds) == value:
            return True
    return False


def test_captures_only_the_active_window_even_when_covered(
    qt: Any, launch: Any, desktop: Any
) -> None:
    _, behind = launch("Behind", 60, "#ff0000")
    _, cover = launch("Cover", 200, "#0000ff")
    red, _, blue = color_at(away(qt, lambda: desktop.capture(cover)), 0.95, 0.5)
    assert blue > 180 and red < 80
    for _ in range(3):  # this spot is under the second window on the screen
        red, _, blue = color_at(away(qt, lambda: desktop.capture(behind)), 0.95, 0.5)
        assert red > 180 and blue < 80


@pytest.mark.parametrize("side", [2200, 300])
def test_the_window_fills_the_picture(
    qt: Any, launch: Any, desktop: Any, monkeypatch: Any, side: int
) -> None:
    """Enlarged on an ordinary screen and made smaller for a large window, edge to edge."""
    monkeypatch.setattr("apras.desktop.macos.MAX_SIDE", side)
    _, window = launch("Mail", 60, "#ff0000")
    frame = away(qt, lambda: desktop.capture(window))
    assert abs(frame.width / frame.height - window.bounds.width / window.bounds.height) < 0.02
    assert frame.width == min(side, round(window.bounds.width * 2))
    for x, y in ((0.02, 0.5), (0.98, 0.5), (0.5, 0.98)):
        red, green, _ = color_at(frame, x, y)
        assert red > 180 and green < 80, (x, y)


def test_click_type_and_scroll_reach_the_window(qt: Any, launch: Any, desktop: Any) -> None:
    other, window = launch("Mail", 60)
    left, top = window.bounds.x, window.bounds.y + window.bounds.height - HEIGHT
    away(qt, lambda: desktop.click(left + 300, top + 120))
    away(qt, lambda: desktop.type_text("Hello, caf\u00e9 6:30"))
    assert last(other, "text", "Hello, caf\u00e9 6:30")
    away(qt, lambda: desktop.press(["enter"]))
    assert other.wait("returned") == "Hello, caf\u00e9 6:30"
    away(qt, lambda: (desktop.move(left + 300, top + 340), desktop.scroll(0, 200)))
    assert other.wait("scrolled") > 0


def test_buttons_are_found_and_pressed_by_name(qt: Any, launch: Any, desktop: Any) -> None:
    other, window = launch("Mail", 60)
    controls = away(qt, lambda: desktop.controls(window))
    send = next(c for c in controls if c.label == "Send")
    away(qt, lambda: desktop.press_control(send))
    assert other.wait("sent") == ""


def test_apple_text_recognition_says_where_words_are(qt: Any, launch: Any, desktop: Any) -> None:
    from apras.desktop import reading

    _, window = launch("Mail", 60)
    page = away(qt, lambda: reading.read(desktop.capture(window)))
    found = page.find("Line 7")
    assert found is not None and found.sure, page.text[:400]
    (box,) = found.boxes
    title = window.bounds.height - HEIGHT
    x, y = box.centre[0] * window.bounds.width, box.centre[1] * window.bounds.height - title
    assert 60 < x < 170 and 230 + 7 * 14 < y < 230 + 8 * 23, (x, y)


@pytest.fixture
def running(qt: Any, desktop: Any, monkeypatch: Any) -> Iterator[Callable[..., Any]]:
    """The whole app, talking to a stand-in for the models."""
    from apras import app as module
    from apras.config import Settings
    from apras.core.router import Router

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(module.Apras, "_download", lambda self, *args: None)
    monkeypatch.setattr(module.Apras, "_hold_key", lambda self, *args, **more: True)
    apps: list[Any] = []

    def start(server: FakeGemini) -> Any:
        monkeypatch.setattr(module, "Router", partial(Router, bases={"google": server.url}))
        apps.append(module.Apras(qt, Settings(reduce_motion=True), desktop))
        apps[-1].start()
        assert wait_for(qt, lambda: apps[-1].panel.expanded)
        return apps[-1]

    yield start
    for app in apps:
        app.shutdown()
        app.panel.close()


def test_the_lens_follows_real_words(qt: Any, launch: Any, desktop: Any, running: Any) -> None:
    _, window = launch("Mail", 60)
    with FakeGemini([text("This is the eighth of them. {{Line 7}}")]) as server:
        app = running(server)
        away(qt, lambda: desktop.activate(window))
        app.ask("explain this window")
        lens = app.explain.focus
        assert wait_for(qt, lambda: app.explain.open and bool(lens.scene.boxes), 20)
    (box,) = lens.scene.boxes
    assert lens.scene.places[0].sure
    left, top = window.bounds.x, window.bounds.y + window.bounds.height - HEIGHT
    away(qt, lambda: desktop.move(left + 240, top + 420))
    for _ in range(2):  # the caption may be under the mouse, and then it steps aside
        away(qt, lambda: desktop.scroll(0, 40))
        wait_for(qt, lambda: False, 0.4)
    assert wait_for(qt, lambda: bool(lens.scene.boxes) and lens.scene.boxes[0] != box, 10)
    moved = lens.scene.boxes[0]
    assert abs(moved.x - box.x) < 0.02 and moved.y < box.y - 0.02


def test_whole_app_replies_to_a_mail(qt: Any, launch: Any, desktop: Any, running: Any) -> None:
    """Look, click, type, ask before Send, then send: through the real interface and over HTTP."""
    mail, window = launch("Mail", 60)
    title, tall = window.bounds.height - HEIGHT, window.bounds.height
    field, button = (round((y + title) / tall * 1000) for y in (120, 180))
    replies = [
        call("take_screenshot", {"intent": "See the message"}),
        call("click", {"x": 500, "y": field, "intent": "Focus the reply box"}),
        call("type", {"text": "6:30 works", "intent": "Write the reply"}),
        call("click", {"x": 800, "y": button, "intent": "Send the reply"}),
        text("Sent. You told them 6:30 works."),
    ]
    with FakeGemini(replies) as server:
        app = running(server)
        app.panel.move(round(window.bounds.x + window.bounds.width) + 20, 40)
        away(qt, lambda: desktop.activate(window))
        app.ask("Tell them 6:30 works")
        assert wait_for(qt, lambda: app._ask_card is not None, 30)
        assert mail.wait("text") is not None
        assert not any("sent" in item for item in mail.drain())
        app._ask_card.yes.click()
        assert wait_for(qt, lambda: not app.busy, 30)
        try:
            assert mail.wait("sent") == "6:30 works"
        except AssertionError as exc:
            raise AssertionError(f"{desktop.pointer()} is under one of {on_top()}") from exc
