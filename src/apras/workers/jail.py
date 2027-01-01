"""Lock down a worker process before it opens a microphone or camera.

An audit hook refuses network connections, file writes and new programs. Audit hooks cannot be
removed once installed, so this holds for the rest of the process's life. It covers Python code
and the standard library; the native libraries used here (PortAudio, OpenCV, ONNX Runtime) are
given no addresses or paths to write to.
"""

from __future__ import annotations

import os
import sys
from typing import Any

NETWORK = {
    "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname",
    "socket.sendto", "socket.sendmsg", "urllib.Request", "http.client.connect",
}  # fmt: skip
PROGRAMS = {
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
    "os.forkpty", "pty.spawn",
}  # fmt: skip
FILES = {"os.remove", "os.rename", "os.mkdir", "os.link", "os.symlink", "shutil.copyfile"}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


class JailError(PermissionError):
    pass


def _hook(event: str, args: tuple[Any, ...]) -> None:
    if event in NETWORK:
        raise JailError("Network access is off in this process.")
    if event in PROGRAMS:
        raise JailError("Starting programs is off in this process.")
    if event in FILES:
        raise JailError("Changing files is off in this process.")
    if event == "open":
        path, mode, flags = args[0], args[1], args[2]
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & WRITE_FLAGS
        )
        if writes and not isinstance(path, int) and path != os.devnull:
            raise JailError("Writing files is off in this process.")


def lock_down() -> None:
    """Irreversible for this process."""
    sys.addaudithook(_hook)
