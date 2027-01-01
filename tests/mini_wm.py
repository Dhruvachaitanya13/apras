"""The least window manager that lets X11 tests run under a bare Xvfb: map, focus, stack."""

from __future__ import annotations

import contextlib
import os
import select

from Xlib import X, Xatom, display, error


def main() -> None:
    d = display.Display()
    root = d.screen().root
    atom = d.intern_atom
    root.change_attributes(event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    check = root.create_window(-10, -10, 1, 1, 0, X.CopyFromParent)
    for window in (root, check):
        window.change_property(atom("_NET_SUPPORTING_WM_CHECK"), Xatom.WINDOW, 32, [check.id])
    check.change_property(atom("_NET_WM_NAME"), atom("UTF8_STRING"), 8, b"mini-wm")
    root.change_property(
        atom("_NET_SUPPORTED"),
        Xatom.ATOM,
        32,
        [atom("_NET_ACTIVE_WINDOW"), atom("_NET_CLIENT_LIST_STACKING")],
    )
    stack: list[int] = []

    def publish(active: int) -> None:
        root.change_property(atom("_NET_CLIENT_LIST_STACKING"), Xatom.WINDOW, 32, stack)
        root.change_property(atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [active])
        d.flush()

    def focus(window) -> None:  # type: ignore[no-untyped-def]
        if window.id in stack:
            stack.remove(window.id)
        stack.append(window.id)
        window.configure(stack_mode=X.Above)
        d.sync()
        with contextlib.suppress(error.XError):
            if window.get_attributes().map_state == X.IsViewable:
                window.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
        for child in root.query_tree().children:  # panels and overlays stay on top
            with contextlib.suppress(error.XError, AttributeError):
                state = child.get_full_property(atom("_NET_WM_STATE"), Xatom.ATOM)
                if state is not None and atom("_NET_WM_STATE_ABOVE") in state.value:
                    child.configure(stack_mode=X.Above)
        publish(window.id)

    d.set_error_handler(lambda *_: None)
    publish(0)
    print("ready", flush=True)
    parent = os.getppid()
    while os.getppid() == parent:
        select.select([d.fileno()], [], [], 0.2)
        while d.pending_events():
            event = d.next_event()
            if event.type == X.MapRequest:
                event.window.map()
                d.sync()
                hints = event.window.get_wm_hints()
                if hints is None or hints.input != 0:
                    focus(event.window)
            elif event.type == X.ConfigureRequest:
                # Only what was asked for: the other fields hold what was true some time ago.
                wanted = {
                    name: getattr(event, name)
                    for name, bit in (
                        ("x", X.CWX), ("y", X.CWY), ("width", X.CWWidth), ("height", X.CWHeight),
                    )
                    if event.value_mask & bit
                }  # fmt: skip
                if wanted:
                    event.window.configure(**wanted)
            elif event.type in (X.UnmapNotify, X.DestroyNotify) and event.window.id in stack:
                stack.remove(event.window.id)
                publish(stack[-1] if stack else 0)
            elif event.type == X.ClientMessage and event.client_type == atom("_NET_ACTIVE_WINDOW"):
                focus(event.window)


if __name__ == "__main__":
    main()
