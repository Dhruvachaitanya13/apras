"""Small AppKit touches that Qt does not cover. Every function is a no-op elsewhere."""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

log = logging.getLogger(__name__)
MAC = sys.platform == "darwin"
JOIN_ALL_SPACES, FULL_SCREEN_AUXILIARY = 1 << 0, 1 << 8


def before_app() -> None:
    """Prepare Qt. Call before QApplication exists."""
    if MAC:
        # Stop Qt from turning a menu bar app into a Dock app.
        os.environ.setdefault("QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM", "1")
        show_qt_plugins()


def show_qt_plugins() -> int:
    """Clear the "hidden" flag from Qt's plugins, and return how many files had it.

    macOS hides everything inside a dot-folder such as .venv when it is on the Desktop or in
    Documents. Qt skips hidden files when it looks for plugins, so it fails to start with
    'Could not find the Qt platform plugin "cocoa"'. macOS can set the flag again at any time, so
    this runs at every start.
    """
    if not MAC:
        return 0
    import PySide6

    return clear_hidden(Path(PySide6.__file__).parent / "Qt" / "plugins")


def clear_hidden(root: Path) -> int:
    changed = 0
    for path in (root, *root.rglob("*")):
        try:
            flags = getattr(path.lstat(), "st_flags", 0)
            if flags & stat.UF_HIDDEN:
                os.chflags(path, flags & ~stat.UF_HIDDEN, follow_symlinks=False)  # type: ignore[attr-defined, unused-ignore]
                changed += 1
        except OSError as exc:
            log.info("Could not unhide a Qt plugin: %s", type(exc).__name__)
    return changed


def after_app() -> None:
    if MAC:
        import AppKit

        AppKit.NSApplication.sharedApplication().setActivationPolicy_(
            AppKit.NSApplicationActivationPolicyAccessory
        )


def _real_windows() -> bool:
    """Whether a widget's id is the address of an AppKit view.

    It is only with Qt's "cocoa" plugin. Offscreen it is a plain number, and following it as an
    address ends the process.
    """
    return MAC and QGuiApplication.platformName() == "cocoa"


def float_everywhere(widget: QWidget) -> None:
    """Keep a window visible on every Space and over full-screen apps."""
    if not _real_windows():
        return
    try:
        import objc

        window = objc.objc_object(c_void_p=int(widget.winId())).window()
        window.setCollectionBehavior_(JOIN_ALL_SPACES | FULL_SCREEN_AUXILIARY)
        window.setHidesOnDeactivate_(False)
    except Exception as exc:  # cosmetic: never worth failing over
        log.info("Window behaviour was not changed: %s", type(exc).__name__)


def keep_app_in_front(widget: QWidget) -> None:
    """Let a small window take clicks without bringing Apras in front of the app being used."""
    if not _real_windows():
        return
    try:
        import AppKit
        import objc

        panel = objc.objc_object(c_void_p=int(widget.winId())).window()
        if panel.isKindOfClass_(AppKit.NSPanel):
            panel.setStyleMask_(panel.styleMask() | AppKit.NSWindowStyleMaskNonactivatingPanel)
            panel.setBecomesKeyOnlyIfNeeded_(True)
    except Exception as exc:  # cosmetic: the active window is found either way
        log.info("The caption may take the focus: %s", type(exc).__name__)


def take_focus() -> None:
    """Make Apras the active app so that its text field receives typing."""
    if MAC:
        import AppKit

        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
