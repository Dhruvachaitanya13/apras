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

def dialogs():
    import Quartz
    return [i["kCGWindowNumber"] for i in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) if i.get("kCGWindowOwnerName") == "UserNotificationCenter"]

def words():
    import subprocess
    script = 'tell application "System Events" to tell process "UserNotificationCenter" to get value of every static text of window 1'
    done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return done.stdout.strip(), done.stderr.strip()[:200]

def test_look(qt: Any, launch: Any, desktop: Any, running: Any) -> None:
    mail, window = launch("Mail", 60)
    print("@@ before", dialogs(), words())
    with FakeGemini([text("hi")]) as server:
        app = running(server)
        for n in range(6):
            wait_for(qt, lambda: False, 1)
            print("@@ after", n, dialogs(), words())
