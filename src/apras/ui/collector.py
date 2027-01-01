"""Garbage collection, on the interface thread only.

Python looks for unreachable cycles in whichever thread happens to allocate next. When that is a
background thread and the cycle holds a widget or a timer, Qt loses an object in the middle of using
it, and the whole app goes down. It is rare, and it looks like a random crash. So the automatic
collector is off, and this one does the same work where it is safe.
"""

from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer


class Collector(QObject):
    def __init__(self, parent: QObject):
        super().__init__(parent)
        gc.disable()
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    @staticmethod
    def settle() -> None:
        """Set aside what was loaded while starting, so that later rounds need not look at it."""
        gc.collect()
        gc.freeze()

    @staticmethod
    def check() -> None:
        """Collect what is due, by Python's own thresholds."""
        limits, counts = gc.get_threshold(), gc.get_count()
        if counts[0] > limits[0]:
            gc.collect(0)
        if counts[1] > max(limits[1], 5):
            gc.collect(1)
        if counts[2] > max(limits[2], 10):
            gc.collect(2)
