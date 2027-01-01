"""Runs a worker in its own process and turns its messages into callbacks."""

from __future__ import annotations

import contextlib
import logging
import multiprocessing as mp
import signal
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

log = logging.getLogger(__name__)
Message = tuple[Any, ...]
Entry = Callable[[Connection, Connection, dict[str, Any]], None]


def _bootstrap(
    entry: Entry, inbox: Connection, outbox: Connection, options: dict[str, Any]
) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with contextlib.suppress(EOFError, BrokenPipeError, KeyboardInterrupt):
        try:
            entry(inbox, outbox, options)
        except Exception as exc:
            # The type is enough to diagnose with. The message could contain a transcript.
            outbox.send(("error", type(exc).__name__))


class Worker:
    """`on_message` is called from a reader thread. Emit a Qt signal there, nothing more."""

    def __init__(self, name: str, entry: Entry, on_message: Callable[[Message], None]):
        self._name, self._entry, self._on_message = name, entry, on_message
        self._process: Any = None
        self._commands: Connection | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def start(self, options: dict[str, Any]) -> None:
        self.stop()
        context = mp.get_context("spawn")
        inbox, commands = context.Pipe(duplex=False)
        events, outbox = context.Pipe(duplex=False)
        process = context.Process(
            target=_bootstrap,
            args=(self._entry, inbox, outbox, options),
            name=f"apras-{self._name}",
            daemon=True,
        )
        process.start()
        inbox.close()
        outbox.close()
        self._process, self._commands = process, commands
        threading.Thread(
            target=self._read, args=(events, process), name=f"{self._name}-reader", daemon=True
        ).start()

    def _read(self, events: Connection, process: Any) -> None:
        with contextlib.suppress(EOFError, OSError):
            while True:
                message = events.recv()
                if process is self._process:
                    self._on_message(message)
        if process is self._process:
            self._on_message(("stopped",))

    def send(self, *message: Any) -> None:
        if self._commands is not None:
            with contextlib.suppress(BrokenPipeError, OSError):
                self._commands.send(message)

    def stop(self) -> None:
        """End the process, which also releases the microphone or camera."""
        process, self._process = self._process, None
        if process is None:
            return
        self.send("quit")
        if self._commands is not None:
            self._commands.close()
            self._commands = None
        process.join(1.5)
        if process.is_alive():
            process.terminate()
            process.join(1.0)
