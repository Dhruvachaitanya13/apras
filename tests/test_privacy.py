"""The promises in PRIVACY.md, checked by running the code rather than by reading it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from apras.core.agent import Agent
from apras.core.imaging import encode
from apras.core.router import Router
from apras.core.session import History, SessionNotes
from fake_gemini import FakeGemini, call, text
from fakes import FakeDesktop, FakeHost

SOURCE = Path(__file__).resolve().parents[1] / "src" / "apras"
_watching: list[tuple[str, tuple[Any, ...]]] | None = None


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if _watching is None:
        return
    if event == "open":
        mode, flags = args[1], args[2]
        written = isinstance(mode, str) and any(c in mode for c in "wax+")
        if written or (isinstance(flags, int) and flags & 0o3):
            _watching.append((event, args))
    elif event == "socket.connect":
        _watching.append((event, args))


sys.addaudithook(_audit)


def test_a_whole_task_writes_no_files_and_talks_only_to_gemini(monkeypatch: Any) -> None:
    global _watching
    monkeypatch.setattr("apras.desktop.executor.time.sleep", lambda seconds: None)
    replies = [
        call("take_screenshot", {}),
        call("type", {"text": "private words"}),
        call("remember", {"name": "secret", "value": "Bluebird"}),
        text("Done."),
    ]
    with FakeGemini(replies) as server:
        client = Router({"google": "k"}, bases={"google": server.url})
        notes, history = SessionNotes(), History()
        agent = Agent(client, FakeDesktop(), FakeHost(), notes, history, encode)
        _watching = []
        try:
            agent.run("private question", spoken=False, cancel=threading.Event())
        finally:
            seen, _watching = _watching, None
    port = int(server.url.rsplit(":", 1)[1])
    files = [args for event, args in seen if event == "open" and args[0] != os.devnull]
    assert files == [], "nothing may be written while a task runs"
    connections = {args[1][1] for event, args in seen if event == "socket.connect"}
    assert connections == {port}, "Gemini is the only place anything is sent"
    assert "image" not in json.dumps(history.steps)


def _in_jail(code: str) -> str:
    script = (
        f"import sys; sys.path.insert(0, {str(SOURCE.parent)!r})\n"
        "from apras.workers.jail import lock_down, JailError\nlock_down()\n"
        f"try:\n    {code}\n    print('allowed')\nexcept JailError as e:\n    print('refused')\n"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    return done.stdout.strip() or done.stderr


def test_the_sensor_jail_refuses_network_files_and_programs(tmp_path: Path) -> None:
    target = str(tmp_path / "clip.wav")
    assert _in_jail("import socket; socket.create_connection(('127.0.0.1', 9))") == "refused"
    assert _in_jail("import socket; socket.getaddrinfo('example.com', 80)") == "refused"
    assert _in_jail("import urllib.request as u; u.urlopen('http://127.0.0.1:9')") == "refused"
    assert _in_jail(f"open({target!r}, 'wb').write(b'x')") == "refused"
    assert _in_jail(f"import os; os.open({target!r}, os.O_CREAT | os.O_WRONLY)") == "refused"
    assert _in_jail("import subprocess; subprocess.run(['true'])") == "refused"
    assert _in_jail("import os; os.system('true')") == "refused"
    assert not Path(target).exists()
    assert _in_jail("open(__import__('os').devnull).read()") == "allowed"


def test_both_sensor_workers_lock_down_before_opening_their_device() -> None:
    for name, device in (("ears", "Microphone(sounddevice)"), ("hands", "cv2.VideoCapture(")):
        source = (SOURCE / "workers" / f"{name}.py").read_text("utf-8")
        body = source[source.index("def run(") :]
        assert body.index("lock_down()") < body.index(device)


def test_sensor_workers_cannot_send_audio_or_video() -> None:
    """Every message a worker sends is text, a number or a short list of points."""
    import re

    for name in ("ears", "hands"):
        source = (SOURCE / "workers" / f"{name}.py").read_text("utf-8")
        for sent in re.findall(r"\bsend\((.*)\)", source):
            assert not re.search(r"\b(frame|block|audio|samples|data)\b", sent), sent


def test_sensor_processes_do_not_load_the_interface_or_anything_that_can_go_online() -> None:
    code = (
        f"import sys; sys.path.insert(0, {str(SOURCE.parent)!r})\n"
        "import apras.workers.host, apras.workers.ears, apras.workers.hands\n"
        "heavy = {'PySide6', 'httpx2', 'apras.app', 'keyring'}\n"
        "print(sorted(heavy & set(sys.modules)))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip() == "[]", done.stdout + done.stderr


def test_no_keyboard_listener_exists_anywhere() -> None:
    for path in SOURCE.rglob("*.py"):
        source = path.read_text("utf-8")
        assert "Listener(" not in source, path
        assert "GlobalHotKeys" not in source, path


def test_nothing_in_the_ui_or_core_saves_to_disk() -> None:
    allowed = {"config.py", "models.py", "ears.py"}  # settings, model files, wake word tokens
    for path in SOURCE.rglob("*.py"):
        if path.name in allowed:
            continue
        source = path.read_text("utf-8")
        for needle in ("write_text(", "write_bytes(", '.open("w', "QSettings", "shelve", "pickle"):
            assert needle not in source, f"{needle} in {path}"


def test_only_the_whiteboard_can_write_a_picture_and_only_through_its_save_dialog() -> None:
    for path in SOURCE.rglob("*.py"):
        source = path.read_text("utf-8")
        saves = any(word in source for word in ("getSaveFileName", "setFileName", ".image().save("))
        assert saves == (path.name == "board.py" and path.parent.name == "ui"), path
    board = (SOURCE / "ui" / "board.py").read_text("utf-8")
    assert board.count("self.write(") == 1 and "return bool(chosen) and self.write(chosen)" in board


def test_dictation_has_no_way_to_reach_the_network() -> None:
    source = (SOURCE / "dictation.py").read_text("utf-8")
    assert "gemini" not in source.lower() and "http" not in source and "socket" not in source


def test_no_thread_owns_an_interface_object() -> None:
    """Qt objects must die on the interface thread. One that starts a thread of its own may not."""
    import re

    lasting = {"Apras", "Speaker", "Explainer"}  # these live until Apras quits
    for path in SOURCE.rglob("*.py"):
        source = path.read_text("utf-8")
        for block in re.split(r"^(?=class )", source, flags=re.M)[1:]:
            name = re.match(r"class (\w+)", block)
            assert name is not None
            qt = re.match(r"class \w+\((?:QObject|Q[A-Z]\w+)\)", block)
            if qt and "threading.Thread(" in block:
                assert name[1] in lasting, f"{name[1]} in {path.name}"
