"""Command line: run, set up, or check Apras."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from apras import __version__

if TYPE_CHECKING:
    from apras.desktop.base import Check, Desktop, Frame


RUN = os.environ.get("APRAS_RUN", "python main.py")  # how this was started, for the hints below


def _setup_logging() -> None:
    """Logs go to the terminal only, and never include what was said, typed or seen."""
    level = getattr(logging, os.environ.get("APRAS_LOG", "warning").upper(), logging.WARNING)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx2", "httpcore2", "httpx", "httpcore", "asyncio", "keyring"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))


KEY_PAGES = {
    "google": ("Google", "https://aistudio.google.com/apikey", "free, no card"),
    "groq": ("Groq", "https://console.groq.com/keys", "free, no card, optional"),
    "cerebras": ("Cerebras", "https://cloud.cerebras.ai", "paid after a trial, optional"),
}


TROUBLE = {  # what a model's failure is called in the table that `speed` prints
    "day": "used up", "limit": "limit hit", "busy": "overloaded", "never": "no access",
    "key": "bad key", "credit": "no credit", "network": "offline", "timeout": "too slow",
    "rejected": "refused",
}  # fmt: skip


def _ask_for_key(supplier: str) -> int:
    from apras import config
    from apras.core.brains import check_key
    from apras.core.net import KEY, Failure, Net

    name, page, terms = KEY_PAGES[supplier]
    print(f"Get a {name} key ({terms}) at {page}")
    key = getpass.getpass("Paste it here (it stays hidden), or press Return to skip: ").strip()
    if not key:
        return 0
    print("Checking the key…")
    try:
        check_key(Net(), supplier, key)
    except Failure as exc:
        wrong = "That key was not accepted. Copy it again and paste all of it."
        print(wrong if exc.kind == KEY else "The key could not be checked. Are you online?")
        return 1
    try:
        config.store_key(supplier, key)
        print("Saved in your system keychain.")
    except Exception:  # keyring backends raise many unrelated types
        print("No system keychain was found. Put the key in a .env file instead:")
        print("  cp .env.example .env")
    return 0


def _setup(args: argparse.Namespace) -> int:
    from apras import config, models

    settings = config.load_settings()
    if args.key:
        return _ask_for_key(args.key)
    if not args.no_key:
        keys = config.load_keys()
        for supplier, (_, source) in keys.items():
            print(f"{KEY_PAGES[supplier][0]} key: found in your {source}.")
        if not keys and _ask_for_key("google"):
            return 1
    if args.no_models:
        return 0
    wanted = models.needed(voice=True, gestures=True, speech=True, stt=settings.stt_model)
    absent = models.missing(wanted)
    if not absent:
        print("Speech and hand models: ready.")
        return 0
    print(f"Downloading {len(absent)} models ({sum(m.size for m in absent) / 1e6:.0f} MB)")

    def progress(name: str, done: int, size: int) -> None:
        filled = int(28 * done / max(1, size))
        bar = "█" * filled + "░" * (28 - filled)
        print(f"\r  {bar} {done / 1e6:6.1f} MB  {name[:44]:<44}", end="", flush=True)
        if done >= size:
            print()

    try:
        models.download(absent, progress)
    except Exception as exc:
        print(f"\nThe download did not finish ({type(exc).__name__}). Run setup again to resume.")
        return 1
    print(f"Done. Start Apras with: {RUN}")
    return 0


def _interface_check() -> tuple[bool, str]:
    """Start Qt in a process of its own, because a failure there aborts without an exception."""
    code = (
        "from apras.ui import mac; mac.before_app()\n"
        "from PySide6.QtWidgets import QApplication\n"
        "print('started:' + QApplication([]).platformName())"
    )
    path = os.pathsep.join(filter(None, [str(Path(__file__).parents[1]), os.getenv("PYTHONPATH")]))
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "PYTHONPATH": path},
        )
    except subprocess.TimeoutExpired:
        return False, "Qt did not start in time"
    for line in done.stdout.splitlines():
        if line.startswith("started:"):
            return True, f"Qt starts ({line.removeprefix('started:')})"
    problem = next((x for x in done.stderr.splitlines() if x.strip()), "no message")
    return False, f"Qt cannot start: {problem.strip()[:160]}"


def _sight_check(desktop: Desktop) -> list[Check]:
    """Look at the window in front once. The picture is measured, then thrown away."""
    from apras.core.imaging import to_image
    from apras.core.policy import may_look
    from apras.desktop.base import Check, DesktopError

    try:
        window = desktop.active_window()
        if window is None:
            return [Check("Active window", False, "none found", required=False)]
        checks = [Check("Active window", True, window.app, required=False)]
        if may_look(window.app):
            frame = desktop.capture(window)
            image = to_image(frame)
            size = f"{image.width()} x {image.height()} pixels, not saved or sent"
            checks.append(Check("Window picture", True, size, required=False))
            checks.append(_reading_check(frame))
        return checks
    except DesktopError as exc:
        return [Check("Window picture", False, str(exc), required=False)]
    except Exception as exc:  # a diagnosis has to survive whatever is broken
        detail = f"{type(exc).__name__}: {exc}"[:200]
        return [Check("Window picture", False, detail, required=False)]


def _reading_check(frame: Frame) -> Check:
    """Whether the words in a window can be found here, which the focus lens relies on."""
    from apras.desktop import reading
    from apras.desktop.base import Check

    if not reading.available():
        return Check("Finding words", False, reading.MISSING, required=False)
    began = time.monotonic()
    try:
        count = len(reading.read(frame))
    except reading.ReadingError as exc:
        cause = type(exc.__cause__).__name__ if exc.__cause__ else "no result"
        return Check("Finding words", False, f"failed: {cause}", required=False)
    took = time.monotonic() - began
    return Check("Finding words", True, f"{count} words in {took:.1f} s", required=False)


def _speed(args: argparse.Namespace) -> int:
    """Time every model there is a key for, to see where any waiting comes from.

    The picture that is sent is drawn here for the purpose. Nothing on the screen is used.
    """
    import threading
    import time

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter

    from apras import config
    from apras.core.imaging import encode
    from apras.core.model import Ask, ModelError
    from apras.core.router import Router
    from apras.desktop.base import Frame
    from apras.ui import mac

    settings = config.load_settings()
    keys = {supplier: key for supplier, (key, _) in config.load_keys().items()}
    if not keys and not settings.use_local and settings.model != "local":
        print(f"  Add a key first: {RUN} setup")
        return 1

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    mac.before_app()
    app = QGuiApplication.instance() or QGuiApplication([])
    page = QImage(1400, 900, QImage.Format.Format_RGB32)
    page.fill(Qt.GlobalColor.white)
    painter = QPainter(page)
    for row in range(24):
        painter.drawText(60, 60 + row * 34, f"Line {row + 1} of a page used to measure speed.")
    painter.end()
    began = time.monotonic()
    picture = encode(Frame(1400, 900, page.bytesPerLine(), bytes(page.constBits())))
    took = (time.monotonic() - began) * 1000
    print(f"  Preparing a picture takes {took:.0f} ms ({len(picture['data']) * 3 // 4096} KB)\n")
    del app

    router = Router(keys, settings.model, settings.thinking, local=settings.use_local)
    question = {"type": "text", "text": "How many lines are there? Answer in one short sentence."}
    asks = (
        [{"type": "text", "text": "Say hello in five words."}],
        [picture, question],
    )
    print(f"  {'Seconds to the first word':<30} {'Question':>9} {'Picture':>9}")
    worked = 0
    for brain in router.lineup():
        cells = []
        for content in asks:
            ask = Ask([{"type": "user_input", "content": content}], "Be brief.")
            try:
                reply = router.only(brain, ask, threading.Event())
                cells.append(f"{reply.waited:.2f}")
                worked += 1
            except ModelError as exc:
                cells.append(TROUBLE.get(exc.kind, "no answer"))
        print(f"  {brain.name:<30} {cells[0]:>9} {cells[1]:>9}")
    print("\n  Apras asks them in this order, and moves on as soon as one is slow or unavailable.")
    return 0 if worked else 1


def _doctor(args: argparse.Namespace) -> int:
    from apras import config, models
    from apras.desktop import get_desktop
    from apras.desktop.base import Check, DesktopError

    checks: list[Check] = []
    settings = config.load_settings()
    keys = config.load_keys()
    local = settings.use_local or settings.model == "local"
    for supplier, (name, _, _) in KEY_PAGES.items():
        if supplier in keys:
            checks.append(Check(f"{name} key", True, f"from your {keys[supplier][1]}"))
    if not keys:
        checks.append(Check("A key", local, f"run: {RUN} setup"))
    checks.append(Check("Interface", *_interface_check()))
    try:
        desktop = get_desktop()
        system = desktop.checks()
        checks += system
        if all(c.ok for c in system if c.required):
            checks += _sight_check(desktop)
    except (DesktopError, ImportError, OSError) as exc:
        detail = str(exc) if isinstance(exc, DesktopError) else type(exc).__name__
        checks.append(Check("Desktop access", False, detail))
    try:
        import sounddevice

        name = str(sounddevice.query_devices(kind="input")["name"])
        checks.append(Check("Microphone", True, name, required=False))
    except Exception:
        checks.append(Check("Microphone", False, "none found", required=False))
    for label, wanted in (
        ("Hearing", models.needed(voice=True, stt=settings.stt_model)),
        ("Speaking", models.needed(speech=True)),
        ("Hand tracking", models.needed(gestures=True)),
    ):
        ready = not models.missing(wanted)
        detail = "ready" if ready else f"download with: {RUN} setup"
        checks.append(Check(label, ready, detail, required=False))
    for check in checks:
        mark = "ok  " if check.ok else ("MISS" if check.required else "off ")
        print(f"  {mark}  {check.name:<18} {check.detail}")
    return 0 if all(c.ok for c in checks if c.required) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="apras", description="A desktop assistant that sees only your active window."
    )
    parser.add_argument("--version", action="version", version=f"Apras {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="start Apras (the default)")
    setup = commands.add_parser("setup", help="store a key and download the local models")
    setup.add_argument("--key", choices=list(KEY_PAGES), help="only store a key for this service")
    setup.add_argument("--no-key", action="store_true", help="only download the models")
    setup.add_argument("--no-models", action="store_true", help="only set up the key")
    commands.add_parser("doctor", help="check the key, permissions, devices and models")
    commands.add_parser("speed", help="time every model you have a key for")
    args = parser.parse_args(argv)
    _setup_logging()
    if args.command == "setup":
        return _setup(args)
    if args.command == "doctor":
        return _doctor(args)
    if args.command == "speed":
        return _speed(args)
    from apras.app import run

    return run()


if __name__ == "__main__":
    sys.exit(main())
