"""Global shortcuts, registered with the operating system one at a time.

This is not a keyboard hook. macOS, Windows and X11 each deliver only the registered combination,
so Apras never sees any other key press.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

from apras.desktop.keys import normalise

log = logging.getLogger(__name__)


class HotkeyError(Exception):
    pass


class _MacHotkey:
    """Carbon's RegisterEventHotKey. It needs no permission and arrives on the main thread."""

    MODIFIERS = {"cmd": 0x0100, "shift": 0x0200, "alt": 0x0800, "ctrl": 0x1000}
    made = 0

    def __init__(self, keys: list[str], callback: Callable[[], None]):
        from apras.desktop.macos import KEYCODES

        class EventTypeSpec(ctypes.Structure):
            _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

        class EventHotKeyID(ctypes.Structure):
            _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

        path = ctypes.util.find_library("Carbon")
        if not path:
            raise HotkeyError("Carbon is not available.")
        carbon = self._carbon = ctypes.CDLL(path)
        handler_type = ctypes.CFUNCTYPE(
            ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )
        carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
        carbon.GetApplicationEventTarget.argtypes = []
        carbon.InstallEventHandler.argtypes = [
            ctypes.c_void_p, handler_type, ctypes.c_ulong, ctypes.POINTER(EventTypeSpec),
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ]  # fmt: skip
        carbon.RegisterEventHotKey.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p,
            ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
        ]  # fmt: skip
        carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        carbon.RemoveEventHandler.argtypes = [ctypes.c_void_p]

        carbon.GetEventParameter.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_ulong,
            ctypes.c_void_p, ctypes.c_void_p,
        ]  # fmt: skip
        carbon.GetEventParameter.restype = ctypes.c_int32
        _MacHotkey.made += 1
        number = _MacHotkey.made

        def on_event(call: Any, event: Any, data: Any) -> int:
            # Every handler hears about every shortcut, so each one has to look for its own.
            pressed = EventHotKeyID()
            direct, kind = int.from_bytes(b"----", "big"), int.from_bytes(b"hkid", "big")
            size = ctypes.sizeof(pressed)
            problem = carbon.GetEventParameter(
                event, direct, kind, None, size, None, ctypes.byref(pressed)
            )
            if problem or pressed.id != number:
                return -9874  # eventNotHandledErr: let the next handler have it
            callback()
            return 0

        self._handler = handler_type(on_event)  # keep a reference or it is collected
        self._handler_ref, self._key_ref = ctypes.c_void_p(), ctypes.c_void_p()
        main = keys[-1]
        if main not in KEYCODES:
            raise HotkeyError("That key cannot be used in a shortcut.")
        flags = sum(self.MODIFIERS[k] for k in keys[:-1])
        target = carbon.GetApplicationEventTarget()
        spec = EventTypeSpec(int.from_bytes(b"keyb", "big"), 5)  # kEventHotKeyPressed
        if carbon.InstallEventHandler(
            target, self._handler, 1, ctypes.byref(spec), None, ctypes.byref(self._handler_ref)
        ):
            raise HotkeyError("macOS refused the shortcut handler.")
        identity = EventHotKeyID(int.from_bytes(b"aprs", "big"), number)
        if carbon.RegisterEventHotKey(
            KEYCODES[main], flags, identity, target, 0, ctypes.byref(self._key_ref)
        ):
            carbon.RemoveEventHandler(self._handler_ref)
            raise HotkeyError("Another app already uses that shortcut.")

    def stop(self) -> None:
        self._carbon.UnregisterEventHotKey(self._key_ref)
        self._carbon.RemoveEventHandler(self._handler_ref)


class _WindowsHotkey:
    MODIFIERS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "cmd": 0x8}
    KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B}

    def __init__(self, keys: list[str], callback: Callable[[], None]):
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
        main = keys[-1]
        if main.startswith("f") and main[1:].isdigit():
            code = 0x6F + int(main[1:])
        elif main in self.KEYS:
            code = self.KEYS[main]
        elif len(main) == 1 and main.isalnum():
            code = ord(main.upper())
        else:
            raise HotkeyError("That key cannot be used in a shortcut.")
        flags = sum(self.MODIFIERS[k] for k in keys[:-1]) | 0x4000  # no auto-repeat
        started, self._failed, self._thread_id = threading.Event(), False, 0

        def loop() -> None:
            self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()  # type: ignore[attr-defined]
            self._failed = not user32.RegisterHotKey(None, 1, flags, code)
            started.set()
            if self._failed:
                return
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == 0x0312:  # WM_HOTKEY
                    callback()
            user32.UnregisterHotKey(None, 1)

        self._user32 = user32
        threading.Thread(target=loop, name="hotkey", daemon=True).start()
        started.wait(2)
        if self._failed:
            raise HotkeyError("Another app already uses that shortcut.")

    def stop(self) -> None:
        self._user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT


class _X11Hotkey:
    MODIFIERS = {"shift": 1, "ctrl": 4, "alt": 8, "cmd": 64}
    KEYS = {"space": "space", "enter": "Return", "tab": "Tab", "esc": "Escape"}

    def __init__(self, keys: list[str], callback: Callable[[], None]):
        from Xlib import XK, X, display, error

        self._display = display.Display()
        self._root = self._display.screen().root
        main = keys[-1]
        symbol = XK.string_to_keysym(self.KEYS.get(main, main.upper() if main[0] == "f" else main))
        self._code = self._display.keysym_to_keycode(symbol)
        flags = sum(self.MODIFIERS[k] for k in keys[:-1])
        if not self._code:
            raise HotkeyError("That key cannot be used in a shortcut.")
        refused = error.CatchError(error.BadAccess)
        # Caps Lock and Num Lock count as modifiers on X11, so grab each variant.
        for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
            self._root.grab_key(
                self._code, flags | extra, True, X.GrabModeAsync, X.GrabModeAsync, onerror=refused
            )
        self._display.sync()
        if refused.get_error():
            raise HotkeyError("Another app already uses that shortcut.")
        self._running = True

        def loop() -> None:
            import select

            while self._running:
                ready, _, _ = select.select([self._display.fileno()], [], [], 0.3)
                while ready and self._display.pending_events():
                    if self._display.next_event().type == X.KeyPress and self._running:
                        callback()
            self._display.close()  # which also gives the key back

        threading.Thread(target=loop, name="hotkey", daemon=True).start()

    def stop(self) -> None:
        from Xlib import X

        self._running = False
        self._root.ungrab_key(self._code, X.AnyModifier)
        self._display.flush()


def register(combo: str, callback: Callable[[], None], alone: bool = False) -> Any:
    """Register `combo`, for example "ctrl+alt+space". Returns an object with stop().

    `alone` allows a single key, such as Esc while the focus lens is open.
    """
    try:
        keys = normalise(combo)
    except ValueError as exc:
        raise HotkeyError(str(exc)) from exc
    if len(keys) < 2 and not alone:
        raise HotkeyError("Use at least one modifier and one normal key.")
    kinds: dict[str, Any] = {"darwin": _MacHotkey, "win32": _WindowsHotkey}
    return kinds.get(sys.platform, _X11Hotkey)(keys, callback)
