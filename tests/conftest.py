from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
if not (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
if hasattr(os, "geteuid") and os.geteuid() == 0:
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never read or write the developer's own settings or key."""
    monkeypatch.setenv("APRAS_CONFIG", str(tmp_path / "settings.toml"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.setattr("keyring.get_password", lambda service, user: None)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="session")
def qt() -> Any:
    from PySide6.QtWidgets import QApplication

    from apras.ui.collector import Collector
    from apras.ui.theme import load_fonts

    app = QApplication.instance() or QApplication(["apras-tests"])
    app.setQuitOnLastWindowClosed(False)  # type: ignore[union-attr]
    load_fonts()
    Collector(app)  # as in the real app
    return app


def wait_for(qt: Any, ready: Any, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        qt.processEvents()
        if ready():
            return True
        time.sleep(0.01)
    return False


class OtherApp:
    """Another program on the same display."""

    def __init__(self, title: str, x: int, color: str = "#ffffff"):
        self.process = subprocess.Popen(
            [sys.executable, str(HERE / "other_app.py"), title, str(x), color],
            stdout=subprocess.PIPE,
            text=True,
            env={
                **os.environ,
                "QT_QPA_PLATFORM": "cocoa" if sys.platform == "darwin" else "xcb",
            },
        )
        self.lines: queue.Queue[dict[str, Any]] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.wait("ready")
        time.sleep(0.4)

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.lines.put(json.loads(line))

    def wait(self, key: str, seconds: float = 8.0) -> Any:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                item = self.lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if key in item:
                return item[key]
        raise AssertionError(f"The other app never reported {key}")

    def drain(self) -> list[dict[str, Any]]:
        items = []
        while not self.lines.empty():
            items.append(self.lines.get())
        return items

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(5)


@pytest.fixture
def x11() -> Iterator[Any]:
    """A window manager on the current display, plus a way to open other apps."""
    if not (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
        pytest.skip("needs an X11 display (run with xvfb-run)")
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        pytest.skip("Qt is running offscreen")
    if shutil.which("Xvfb") is None:
        pytest.skip("needs Xvfb")
    manager = subprocess.Popen(
        [sys.executable, str(HERE / "mini_wm.py")], stdout=subprocess.PIPE, text=True
    )
    assert manager.stdout is not None and manager.stdout.readline().strip() == "ready"
    apps: list[OtherApp] = []

    def launch(title: str, x: int, color: str = "#ffffff") -> OtherApp:
        apps.append(OtherApp(title, x, color))
        return apps[-1]

    yield launch
    for app in apps:
        app.close()
    manager.terminate()
    manager.wait(5)
