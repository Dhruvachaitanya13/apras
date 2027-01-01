"""The hearing worker's loop, with a microphone that misbehaves."""

from __future__ import annotations

import multiprocessing as mp
import queue
import threading
import time
from typing import Any

import pytest

from apras.workers import ears
from apras.workers.ears import finished, serve
from conftest import wait_for


class Mic:
    def __init__(self) -> None:
        self.open = self.lost = False
        self.broken = False
        self.refreshed = 0
        self.blocks: queue.Queue[Any] = queue.Queue()

    def start(self) -> None:
        if self.broken:
            raise RuntimeError("no device")
        self.open, self.lost = True, False

    def stop(self) -> None:
        self.open = False

    def refresh(self) -> None:
        self.refreshed += 1
        self.open = self.lost = False


class Engine:
    def __init__(self) -> None:
        self.wake_enabled = self.capturing = False
        self.fed: list[Any] = []

    def begin(self) -> None:
        self.capturing = True

    dictate = begin

    def cancel(self) -> None:
        self.capturing = False

    def feed(self, block: Any) -> list[Any]:
        self.fed.append(block)
        return [("level", block)]


@pytest.fixture
def loop(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(ears, "RETRY_DEVICE", 0.05)
    inbox, commands = mp.Pipe(duplex=False)
    sent: list[Any] = []
    engine, mic = Engine(), Mic()
    args = (inbox, sent.append, engine, mic)
    thread = threading.Thread(target=serve, args=args, daemon=True)
    thread.start()
    yield commands.send, sent, engine, mic
    commands.send(("quit",))
    thread.join(3)
    assert not thread.is_alive() and not mic.open


def until(ready: Any, seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if ready():
            return True
        time.sleep(0.01)
    return False


def test_an_unplugged_microphone_is_picked_up_again(loop: Any) -> None:
    send, sent, engine, mic = loop
    send(("wake", True))
    assert until(lambda: mic.open)
    mic.broken = mic.lost = True
    assert until(lambda: ("microphone-lost",) in sent)
    assert until(lambda: mic.refreshed > 2), "it keeps looking"
    assert ("no-microphone",) not in sent and engine.wake_enabled
    mic.broken = False
    assert until(lambda: ("microphone-back",) in sent) and mic.open
    mic.blocks.put("sound")
    assert until(lambda: engine.fed == ["sound"])


def test_pressing_the_button_without_a_microphone_says_so(loop: Any) -> None:
    send, sent, engine, mic = loop
    mic.broken = True
    send(("listen",))
    assert until(lambda: ("no-microphone",) in sent) and not engine.capturing


def test_losing_the_microphone_ends_the_question_being_asked(loop: Any) -> None:
    send, sent, engine, mic = loop
    send(("listen",))
    assert until(lambda: mic.open)
    mic.lost = True
    assert until(lambda: ("nothing",) in sent) and not engine.capturing


@pytest.mark.parametrize(
    ("said", "done"),
    [
        ("What does this error message mean?", True),
        ("Reply that Thursday works.", True),
        ("Stop.", True),
        ("Reply to her and.", False),
        ("Write an email to.", False),
        ("Okay.", False),
        ("", False),
    ],
)
def test_a_complete_request_does_not_need_the_full_pause(said: str, done: bool) -> None:
    assert finished(said) is done


def test_hearing_starts_again_after_a_crash(qt: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from apras.app import Apras
    from apras.config import Settings
    from fakes import FakeDesktop

    app = Apras(qt, Settings(reduce_motion=True), FakeDesktop())
    app._register_hotkey = lambda: None  # type: ignore[method-assign]
    started: list[bool] = []
    app._start_ears = lambda then="": started.append(True)  # type: ignore[method-assign]
    app.settings.wake_word_enabled = True
    for _ in range(3):
        app._on_ears(("stopped",))
    assert wait_for(qt, lambda: len(started) == 3, 4) and app.settings.wake_word_enabled
    app._on_ears(("error", "RuntimeError"))
    assert not app.settings.wake_word_enabled, "it does not try forever"
    app.shutdown()
    app.panel.close()
