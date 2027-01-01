"""Camera worker. Frames are read, reduced to 21 points and dropped inside this process."""

from __future__ import annotations

import os
import sys
import time
from multiprocessing.connection import Connection
from typing import Any

FPS = 24.0
IDLE_FPS = 8.0


def run(inbox: Connection, outbox: Connection, options: dict[str, Any]) -> None:
    """Worker process entry point."""
    os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
    import cv2

    from apras.vision.gestures import PinchScroll
    from apras.vision.handtrack import HandTracker
    from apras.workers.jail import lock_down

    lock_down()
    cv2.setNumThreads(2)
    tracker = HandTracker(options["models"]["palm"], options["models"]["hand"])
    backend = {"darwin": cv2.CAP_AVFOUNDATION, "win32": cv2.CAP_DSHOW}.get(
        sys.platform, cv2.CAP_ANY
    )
    camera = cv2.VideoCapture(options["camera"], backend)
    try:
        if not camera.isOpened():
            outbox.send(("no-camera",))
            return
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        outbox.send(("ready",))
        scroll = PinchScroll()
        seen_at, failures, shown = 0.0, 0, False
        while True:
            started = time.monotonic()
            while inbox.poll(0):
                if inbox.recv()[0] == "quit":
                    return
            ok, frame = camera.read()
            if not ok:
                failures += 1
                if failures > 30:
                    outbox.send(("no-camera",))
                    return
                time.sleep(0.03)
                continue
            failures = 0
            frame = cv2.flip(frame, 1)  # mirror, so left and right match the user's own
            joints = tracker(frame)
            aspect = frame.shape[1] / frame.shape[0]
            del frame
            if joints is not None:
                seen_at, shown = started, True
                distance = scroll.pinch(joints, aspect)
                outbox.send(("hand", joints.round(4).tolist(), round(distance, 3)))
            elif shown:
                shown = False
                outbox.send(("hand", None, 1.0))
            for gesture in scroll.update(joints, started, aspect):
                outbox.send((gesture.kind, gesture.amount))
            # Look less often when no hand has been around, to stay light in the background.
            rate = FPS if started - seen_at < 3 else IDLE_FPS
            time.sleep(max(0.0, 1 / rate - (time.monotonic() - started)))
    finally:
        camera.release()
