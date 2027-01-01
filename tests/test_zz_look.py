import time
from typing import Any
from test_mac_desktop import *  # noqa
from test_mac_desktop import HEIGHT, away
from fake_gemini import FakeGemini, call, text

def under(x, y, tall):
    import AppKit
    main = AppKit.NSScreen.screens()[0].frame().size.height
    n = AppKit.NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_((x, main - y), 0)
    ours = [(int(w.windowNumber()), str(w.title()), bool(w.ignoresMouseEvents()), bool(w.isVisible()), int(w.level())) for w in AppKit.NSApp.windows()]
    return int(n), ours

def report(qt, mail, label, seconds=3.0):
    t = time.monotonic()
    while time.monotonic() - t < seconds:
        qt.processEvents()
        for item in mail.drain():
            print(f"@@ {label} +{time.monotonic()-t:.2f} {item}", flush=True)
        time.sleep(0.01)

def test_look(qt: Any, launch: Any, desktop: Any, running: Any) -> None:
    mail, window = launch("Mail", 60)
    left, top = window.bounds.x, window.bounds.y + window.bounds.height - HEIGHT
    print("@@ window", window)
    away(qt, lambda: desktop.click(left + 480, top + 180)); report(qt, mail, "A click, no move")
    away(qt, lambda: (desktop.move(left + 480, top + 180), desktop.click(left + 480, top + 180))); report(qt, mail, "B move+click")
    away(qt, lambda: (desktop.move(left + 480, top + 180), time.sleep(0.3), desktop.click(left + 480, top + 180))); report(qt, mail, "C move,wait,click")
    with FakeGemini([text("hi")]) as server:
        app = running(server)
        app.panel.move(round(left) + 620, 40)
        report(qt, mail, "D app started", 1)
        away(qt, lambda: desktop.activate(window))
        print("@@ under", window.id, under(left + 480, top + 180, 0), desktop.active_window())
        away(qt, lambda: (desktop.move(left + 480, top + 180), desktop.click(left + 480, top + 180))); report(qt, mail, "D click with app")
        import Quartz
        for i in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0):
            b = i["kCGWindowBounds"]
            print("@@ W", i["kCGWindowNumber"], i.get("kCGWindowOwnerName"), i.get("kCGWindowOwnerPID"), i.get("kCGWindowName"), i["kCGWindowLayer"], i.get("kCGWindowAlpha"), [int(b[k]) for k in ("X", "Y", "Width", "Height")])
        app.frame.show_around(window.bounds)
        wait_for(qt, lambda: False, 0.2)
        print("@@ under", window.id, under(left + 480, top + 180, 0))
        away(qt, lambda: (desktop.move(left + 480, top + 180), desktop.click(left + 480, top + 180))); report(qt, mail, "E click with frame")
        away(qt, lambda: desktop.click(left + 300, top + 120)); report(qt, mail, "F field", 1)
        away(qt, lambda: desktop.type_text("abc")); report(qt, mail, "G type")
        away(qt, lambda: (desktop.move(left + 480, top + 180), desktop.click(left + 480, top + 180))); report(qt, mail, "H click after typing")
