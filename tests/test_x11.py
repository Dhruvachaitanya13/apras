"""The X11 backend and the whole app, against real windows on a real display."""

from __future__ import annotations

import threading
from typing import Any

import pytest

from conftest import wait_for
from fake_gemini import FakeGemini, call, text

pytestmark = pytest.mark.x11


@pytest.fixture
def desktop(x11: Any) -> Any:
    from apras.desktop.x11 import X11Desktop

    return X11Desktop()


def color_at(frame: Any, x: int, y: int) -> str:
    from apras.core.imaging import to_image

    return to_image(frame).pixelColor(x, y).name()


def test_captures_only_the_active_window_even_when_covered(x11: Any, desktop: Any) -> None:
    x11("Behind", 100, "#ff0000")
    behind = desktop.active_window()
    assert behind.app == "Behind"
    x11("Cover", 300, "#0000ff")
    active = desktop.active_window()
    assert active.app == "Cover"
    assert color_at(desktop.capture(active), 580, 480) == "#0000ff"
    # x=400 is under the second window on screen. None of the second may leak into the first.
    for _ in range(5):
        assert color_at(desktop.capture(behind), 400, 480) == "#ff0000"


def test_click_type_and_scroll_reach_the_window(x11: Any, desktop: Any) -> None:
    from apras.desktop.executor import Executor

    app = x11("Mail", 100)
    executor, cancel = Executor(desktop), threading.Event()
    executor.begin()
    executor.run("click", {"x": 500, "y": 240}, cancel)
    executor.run("type", {"text": "Hello, café 6:30"}, cancel)
    assert [i["text"] for i in _until(app, "text", "Hello, café 6:30")][-1] == "Hello, café 6:30"
    executor.run("press_key", {"key": "Enter"}, cancel)
    assert app.wait("returned") == "Hello, café 6:30"
    executor.run("scroll", {"x": 500, "y": 700, "direction": "down"}, cancel)
    assert app.wait("scrolled") > 0


def _until(app: Any, key: str, value: str) -> list[dict[str, Any]]:
    seen = []
    while not seen or seen[-1][key] != value:
        seen.append({key: app.wait(key)})
    return seen


def test_stops_when_the_user_switches_app(x11: Any, desktop: Any) -> None:
    from apras.desktop.executor import Executor, Interrupted

    x11("Mail", 100)
    executor = Executor(desktop)
    executor.begin()
    x11("Bank", 500)
    with pytest.raises(Interrupted, match="You switched to Bank"):
        executor.run("click", {"x": 500, "y": 500}, threading.Event())


def test_whole_app_replies_to_a_mail(qt: Any, x11: Any, monkeypatch: Any) -> None:
    """Look, click, type, ask before Send, then send: through the real interface and over HTTP."""
    from functools import partial

    from apras import app as apras_app
    from apras.config import Settings
    from apras.core.router import Router
    from apras.ui.lens import State

    mail = x11("Mail", 60)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    replies = [
        call("take_screenshot", {"intent": "See the message"}),
        call("click", {"x": 500, "y": 240, "intent": "Focus the reply box"}),
        call("type", {"text": "6:30 works", "intent": "Write the reply"}),
        call("click", {"x": 800, "y": 360, "intent": "Send the reply"}),
        text("Sent. You told them 6:30 works."),
    ]
    with FakeGemini(replies) as server:
        monkeypatch.setattr(apras_app, "Router", partial(Router, bases={"google": server.url}))
        app = apras_app.Apras(qt, Settings(reduce_motion=True))
        states: list[State] = []
        original = app.panel.lens.set_state
        app.panel.lens.set_state = lambda s: (states.append(s), original(s))  # type: ignore[assignment]
        try:
            app.start()
            assert wait_for(qt, lambda: app.panel.expanded)
            app.panel.move(700, 40)
            app.panel.composer.setPlainText("Tell them 6:30 works")
            app.panel.composer.submit()
            assert wait_for(qt, lambda: app._ask_card is not None, 20), states
            assert mail.wait("text") is not None
            assert not any("sent" in item for item in mail.drain())
            app._ask_card.yes.click()
            assert wait_for(qt, lambda: not app.busy, 20)
            assert mail.wait("sent") == "6:30 works"
        finally:
            app.shutdown()
            app.panel.close()
    assert State.LOOKING in states and State.ACTING in states and State.ASKING in states
    assert all(r["store"] is False for r in server.requests)
    sent = [
        part
        for step in server.requests[-1]["input"]
        for part in step.get("result", [])
        if part.get("type") == "image"
    ]
    assert 1 <= len(sent) <= 2, "older screenshots are dropped while the task runs"


def test_the_board_and_the_markers_do_not_get_in_the_way(qt: Any, x11: Any, desktop: Any) -> None:
    """Apras looks past its own windows, and a marked button can still be clicked."""
    from apras.ui.board import Whiteboard
    from apras.ui.frame import Pointers

    app = x11("Mail", 60)
    target = desktop.active_window()
    board, marks = Whiteboard("dark", still=True), Pointers()
    board.setGeometry(1500, 100, 700, 500)
    board.present()
    marks.show_spots(target.bounds, [(target.bounds, "Everything")])
    wait_for(qt, lambda: False, 0.6)
    try:
        assert desktop.active_window().id == target.id
        desktop.activate(target)
        app.drain()
        desktop.click(target.bounds.x + 480, target.bounds.y + 180)  # its Send button
        assert app.wait("sent") == "", "the click went through the markers"
    finally:
        board.close()
        marks.close()


def test_the_lens_follows_real_words_in_a_real_window(
    qt: Any, x11: Any, desktop: Any, monkeypatch: Any
) -> None:
    """Real pixels, real text recognition and a real scroll wheel."""
    from apras.app import Apras
    from apras.config import Settings
    from apras.core.router import Router
    from apras.desktop import reading

    if not reading.available():
        pytest.skip("needs text recognition")
    x11("Mail", 100)
    monkeypatch.setattr(Apras, "_download", lambda self, *args: None)
    app = Apras(qt, Settings(reduce_motion=True), desktop)
    app.keys = {"google": ("k", "this session")}
    app.start()
    explain = app.explain
    try:
        with FakeGemini([text("This is the eighth of them. {{Line 7}}")]) as server:
            router = Router({"google": "k"}, bases={"google": server.url})
            app._models = lambda: router
            app.ask("explain this window")
            assert wait_for(qt, lambda: explain.open and bool(explain.focus.scene.boxes), 15)
        (box,) = explain.focus.scene.boxes
        assert explain.focus.scene.places[0].sure
        x = box.centre[0] * 600
        y = box.centre[1] * 500
        # The list begins at 60, 230 and has one line every 15 to 22 pixels.
        assert 60 < x < 160 and 230 + 7 * 14 < y < 230 + 8 * 23, (x, y)
        desktop.move(300, 400)
        for _ in range(2):  # the caption may be under the mouse, and then it steps aside
            desktop.scroll(0, 40)
            wait_for(qt, lambda: False, 0.3)
        assert wait_for(
            qt, lambda: bool(explain.focus.scene.boxes) and explain.focus.scene.boxes[0] != box, 10
        )
        moved = explain.focus.scene.boxes[0]
        assert abs(moved.x - box.x) < 0.02 and moved.y < box.y - 0.02
        desktop.press(["esc"])  # from the other app, which has the keyboard
        assert wait_for(qt, lambda: not explain.open, 5)
    finally:
        app.shutdown()
        app.panel.close()
