"""Pick the right desktop backend for this computer."""

from __future__ import annotations

import os
import sys

from apras.desktop.base import Desktop, DesktopError


def get_desktop() -> Desktop:
    if sys.platform == "darwin":
        from apras.desktop.macos import MacDesktop

        return MacDesktop()
    if sys.platform == "win32":
        from apras.desktop.windows import WindowsDesktop

        return WindowsDesktop()
    if os.environ.get("DISPLAY"):
        from apras.desktop.x11 import X11Desktop

        return X11Desktop()
    raise DesktopError(
        "Apras needs an X11 session on Linux. Wayland does not let apps see or control "
        "a single window."
    )
