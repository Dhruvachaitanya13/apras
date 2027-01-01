"""The first thing a new user runs: main.py, and the commands in the README."""

from __future__ import annotations

import ast
import re
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "main.py"


def test_an_old_python_is_told_what_to_do(monkeypatch: Any) -> None:
    ast.parse(MAIN.read_text("utf-8"), feature_version=(3, 7))
    start = runpy.run_path(str(MAIN))["start"]
    monkeypatch.setattr(sys, "version_info", (3, 9, 6, "final", 0))
    with pytest.raises(SystemExit) as stopped:
        start()
    assert "needs Python 3.11" in str(stopped.value) and "3.9.6" in str(stopped.value)


def test_missing_packages_are_explained_without_a_traceback() -> None:
    done = subprocess.run(
        [sys.executable, "-S", str(MAIN), "doctor"], capture_output=True, text=True, cwd=ROOT
    )
    assert done.returncode == 1
    assert "not installed in this Python yet" in done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script")
def test_the_start_script_runs_from_anywhere_and_installs_once(tmp_path: Path) -> None:
    """Every new copy of the folder has to start, without an environment of its own."""
    import os
    import shutil

    copy = tmp_path / "a new copy"
    copy.mkdir()
    for name in ("start.sh", "main.py", "pyproject.toml"):
        shutil.copy(ROOT / name, copy / name)
    (copy / "src").symlink_to(ROOT / "src")
    tools, log = tmp_path / "tools", tmp_path / "log"
    tools.mkdir()
    fake = tools / "uv"  # makes an environment out of the Python that runs this test
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$1" >> "{log}"\n'
        'if [ "$1" = venv ]; then for last; do :; done; mkdir -p "$last/bin"\n'
        f'printf \'#!/bin/sh\\nexec "{sys.executable}" "$@"\\n\' > "$last/bin/python"\n'
        'chmod +x "$last/bin/python"; fi\n'
    )
    fake.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "APRAS_ENV": str(tmp_path / "with a space" / "environment"),
    }
    for _ in range(2):
        done = subprocess.run(
            ["sh", str(copy / "start.sh"), "--version"],
            capture_output=True, text=True, cwd=tmp_path, env=env, check=False,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        assert re.search(r"\d+\.\d+\.\d+", done.stdout)
    assert log.read_text().split() == ["venv", "pip"], "the second start installs nothing"


def test_readme_commands_can_be_pasted() -> None:
    """Interactive zsh runs # as an argument, and setup reads whatever is pasted after it."""
    blocks = re.findall(r"```bash\n(.*?)```", (ROOT / "README.md").read_text("utf-8"), re.S)
    assert len(blocks) >= 5
    for block in blocks:
        assert "#" not in block, block
        lines = block.strip().splitlines()
        for index, line in enumerate(lines):
            if line in ("python main.py setup", "sh start.sh setup"):
                assert index == len(lines) - 1, "setup asks a question, so it must come last"


def test_hidden_qt_plugins_are_made_visible(tmp_path: Path, monkeypatch: Any) -> None:
    """The .venv-on-the-Desktop problem: hidden plugins stop Qt from starting on a Mac."""
    import os
    import stat
    import types

    from apras.ui import mac

    plugin = tmp_path / "platforms" / "libqcocoa.dylib"
    plugin.parent.mkdir()
    plugin.write_bytes(b"")
    if sys.platform == "darwin":
        for path in (tmp_path, plugin.parent, plugin):
            os.chflags(path, stat.UF_HIDDEN)
        assert mac.clear_hidden(tmp_path) == 3
        assert not plugin.stat().st_flags & stat.UF_HIDDEN
    else:
        flags = {tmp_path: 0, plugin.parent: stat.UF_HIDDEN, plugin: stat.UF_HIDDEN | 0x40}
        monkeypatch.setattr(Path, "lstat", lambda p: types.SimpleNamespace(st_flags=flags[p]))
        monkeypatch.setattr(
            os, "chflags", lambda p, value, follow_symlinks: flags.update({p: value}), raising=False
        )
        assert mac.clear_hidden(tmp_path) == 2
        assert flags == {tmp_path: 0, plugin.parent: 0, plugin: 0x40}, "other flags are kept"
    assert mac.clear_hidden(tmp_path) == 0


def test_doctor_reports_a_broken_interface_instead_of_crashing(monkeypatch: Any) -> None:
    from apras import cli

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    assert cli._interface_check() == (True, "Qt starts (offscreen)")
    monkeypatch.setenv("QT_QPA_PLATFORM", "nonsense")
    ok, detail = cli._interface_check()
    # On Windows, Qt says it in a message box when there is no console, and waits for a click.
    expected = "Could not find the Qt platform plugin"
    assert not ok and (expected in detail or "did not start in time" in detail)


def test_doctor_looks_once_and_explains_failures() -> None:
    from apras import cli
    from fakes import FakeDesktop, window

    desktop = FakeDesktop()
    checks = cli._sight_check(desktop)
    assert [(c.name, c.ok) for c in checks[:2]] == [
        ("Active window", True),
        ("Window picture", True),
    ]
    assert checks[2].name == "Finding words" and not checks[2].required
    assert "20 x 10" in checks[1].detail and desktop.captures == 1
    private = FakeDesktop(window("1Password"))
    cli._sight_check(private)
    assert private.captures == 0
    desktop.capture = lambda target: 1 / 0  # type: ignore[method-assign, assignment, return-value]
    assert "ZeroDivisionError" in cli._sight_check(desktop)[0].detail


def test_speed_times_every_model_without_using_the_screen(
    qt: Any, monkeypatch: Any, capsys: Any
) -> None:
    from functools import partial

    from apras import cli
    from apras.core import router
    from fake_gemini import FakeGemini, text, used_up

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    models = {b.id: text("There are 24.") for b in router.GEMINI} | {"gemini-helium": used_up()}
    with FakeGemini(models=models) as server:
        bases = {"google": server.url}
        monkeypatch.setattr(router, "Router", partial(router.Router, bases=bases))
        assert cli.main(["speed"]) == 0
    shown = capsys.readouterr().out
    assert "Flash-Lite 3.1" in shown and "Gemma 4" in shown
    helium = next(line for line in shown.splitlines() if "Helium" in line)
    assert helium.count("used up") == 2
    assert server.requests[1]["input"][0]["content"][0]["type"] == "image"


def test_mac_window_code_leaves_stand_in_windows_alone(qt: Any, monkeypatch: Any) -> None:
    """Offscreen, a window's id is a plain number. Using it as an address ended the process."""
    from PySide6.QtWidgets import QWidget

    from apras.ui import mac

    touched: list[int] = []
    fake = type(sys)("objc")
    fake.objc_object = lambda c_void_p: touched.append(c_void_p)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "objc", fake)
    monkeypatch.setattr(mac, "MAC", True)
    widget = QWidget()
    mac.float_everywhere(widget)
    mac.keep_app_in_front(widget)
    assert touched == []
