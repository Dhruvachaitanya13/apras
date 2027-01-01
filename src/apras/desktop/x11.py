"""Linux on X11: the Composite extension for one window, XTest (through pynput) for input."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pynput import keyboard, mouse
from Xlib import X, Xatom, display, error
from Xlib.ext import composite
from Xlib.protocol import event

from apras.desktop.base import Check, DesktopError, Element, Frame, Rect, Window, pick_active
from apras.desktop.pynput_input import PynputInput


class X11Desktop(PynputInput):
    def __init__(self) -> None:
        super().__init__(mouse, keyboard)
        self._display = display.Display()
        self._root = self._display.screen().root
        self._pid = os.getpid()
        self._lock = threading.RLock()
        self._carry_x = self._carry_y = 0.0
        self._clicks, self._held = 0, False

    def clicks(self) -> int:
        """How many presses of the mouse button have been noticed. Ask often to notice them all."""
        with self._lock:
            held = bool(self._root.query_pointer().mask & X.Button1Mask)
        self._clicks += held and not self._held
        self._held = held
        return self._clicks

    def _atom(self, name: str) -> int:
        return self._display.intern_atom(name)

    def _property(self, window: Any, name: str, kind: int = X.AnyPropertyType) -> Any:
        try:
            found = window.get_full_property(self._atom(name), kind)
        except error.XError:
            return None
        return found.value if found is not None else None

    def active_window(self) -> Window | None:
        with self._lock:
            return pick_active(self._stack(), self._pid)

    def _stack(self) -> Iterator[Window]:
        """The active window first, then the rest from front to back."""
        ids: list[int] = []
        active = self._property(self._root, "_NET_ACTIVE_WINDOW", Xatom.WINDOW)
        if active is not None and len(active) and active[0]:
            ids.append(int(active[0]))
        stacking = self._property(self._root, "_NET_CLIENT_LIST_STACKING", Xatom.WINDOW)
        ids += [int(i) for i in reversed(stacking if stacking is not None else [])]
        for window_id in dict.fromkeys(ids):
            window = self._describe(window_id)
            if window is not None:
                yield window

    def _describe(self, window_id: int) -> Window | None:
        window = self._display.create_resource_object("window", window_id)
        try:
            if window.get_attributes().map_state != X.IsViewable:
                return None
            shape = window.get_geometry()
            origin = window.translate_coords(self._root, 0, 0)
            names = window.get_wm_class()
        except error.XError:
            return None
        pid = self._property(window, "_NET_WM_PID")
        title = self._property(window, "_NET_WM_NAME") or b""
        if isinstance(title, bytes):
            title = title.decode("utf-8", "replace")
        app = names[1] if names else self._command(pid) or "Unknown app"
        return Window(
            id=window_id,
            pid=int(pid[0]) if pid is not None and len(pid) else 0,
            app=app,
            title=str(title),
            bounds=Rect(-origin.x, -origin.y, shape.width, shape.height),
        )

    @staticmethod
    def _command(pid: Any) -> str:
        try:
            return Path(f"/proc/{int(pid[0])}/comm").read_text().strip()
        except (OSError, TypeError, IndexError, ValueError):
            return ""

    def capture(self, window: Window) -> Frame:
        with self._lock:
            target = self._display.create_resource_object("window", window.id)
            try:
                shape = target.get_geometry()
                # The redirected pixmap holds this window alone, even where others cover it.
                target.composite_redirect_window(composite.RedirectAutomatic)
                self._display.sync()
                pixmap = target.composite_name_window_pixmap()
                if self._covered(target, window.bounds):
                    pixmap = self._repaint(target, pixmap, shape)
                image = pixmap.get_image(0, 0, shape.width, shape.height, X.ZPixmap, 0xFFFFFFFF)
                pixmap.free()
                target.composite_unredirect_window(composite.RedirectAutomatic)
                self._display.sync()
            except error.XError as exc:
                raise DesktopError("That window closed before Apras could look at it.") from exc
        data = image.data if isinstance(image.data, bytes) else image.data.encode("latin-1")
        return Frame(shape.width, shape.height, len(data) // shape.height, data)

    def _covered(self, target: Any, bounds: Rect) -> bool:
        """Whether a fresh redirect could have picked up another window's pixels.

        A running compositor keeps every window redirected already, so it never can.
        """
        if self._display.get_selection_owner(self._atom("_NET_WM_CM_S0")) != X.NONE:
            return False
        above = False
        for child in self._root.query_tree().children:
            if child.id == target.id:
                above = True
            elif above:
                try:
                    if child.get_attributes().map_state != X.IsViewable:
                        continue
                    box = child.get_geometry()
                except error.XError:
                    continue
                if (
                    box.x < bounds.x + bounds.width
                    and box.x + box.width > bounds.x
                    and box.y < bounds.y + bounds.height
                    and box.y + box.height > bounds.y
                ):
                    return True
        return False

    def _repaint(self, target: Any, pixmap: Any, shape: Any) -> Any:
        """Black out whatever was there, then have the app draw itself again.

        Anything it does not redraw stays black, so another window can never show through.
        """
        brush = pixmap.create_gc(foreground=0)
        pixmap.fill_rectangle(brush, 0, 0, shape.width, shape.height)
        brush.free()
        queue = [target]
        while queue:
            window = queue.pop()
            window.clear_area(0, 0, 0, 0, True)
            queue += window.query_tree().children
        self._display.sync()
        time.sleep(0.2)
        pixmap.free()
        return target.composite_name_window_pixmap()

    def activate(self, window: Window) -> None:
        if window.pid == self._pid:
            return
        with self._lock:
            target = self._display.create_resource_object("window", window.id)
            message = event.ClientMessage(
                window=target,
                client_type=self._atom("_NET_ACTIVE_WINDOW"),
                data=(32, [2, X.CurrentTime, 0, 0, 0]),
            )
            mask = X.SubstructureRedirectMask | X.SubstructureNotifyMask
            self._root.send_event(message, event_mask=mask)
            self._display.flush()
        for _ in range(12):
            with self._lock:
                active = self._property(self._root, "_NET_ACTIVE_WINDOW", Xatom.WINDOW)
            if active is not None and len(active) and active[0] == window.id:
                break
            time.sleep(0.03)

    def element_at(self, x: float, y: float) -> Element | None:
        return None  # AT-SPI has no pip-installable binding, so the guard uses the model's intent.

    def focused_element(self) -> Element | None:
        return None

    def scroll(self, dx: float, dy: float) -> None:
        # X11 only has whole wheel notches of about 100 pixels, so carry the remainder over.
        self._carry_x += dx / 100
        self._carry_y += dy / 100
        across, down = round(self._carry_x), round(self._carry_y)
        self._carry_x -= across
        self._carry_y -= down
        if across or down:
            self._mouse.scroll(across, -down)

    def checks(self) -> list[Check]:
        ready = self._display.has_extension("Composite") and self._display.has_extension("XTEST")
        detail = "Composite and XTest are available" if ready else "Composite or XTest is missing"
        return [
            Check("X11 session", bool(ready), detail),
            Check(
                "Control labels",
                False,
                "not available on Linux, so confirmations rely on the model's own description",
                required=False,
            ),
        ]
