"""Pinch to take hold of the page, move your hand to scroll it, let go to release or fling.

A pinch works as a clutch: ordinary hand movement near the camera never scrolls anything.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

THUMB_TIP, INDEX_TIP, WRIST, MIDDLE_BASE = 4, 8, 0, 9
CLOSE, OPEN = 0.24, 0.36  # thumb to index distance, in hand lengths; the gap prevents flicker
CONFIRM_FRAMES = 2
LOST_AFTER = 0.25
FLING_MIN = 0.45  # frame heights per second

Joints = np.ndarray[Any, Any]


class OneEuro:
    """Casiez et al. (2012): steady when slow, responsive when fast."""

    def __init__(self, min_cutoff: float = 1.4, beta: float = 6.0, d_cutoff: float = 1.0):
        self._min, self._beta, self._d = min_cutoff, beta, d_cutoff
        self._x: float | None = None
        self._dx = 0.0
        self._t = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        return 1.0 / (1.0 + 1.0 / (2 * math.pi * cutoff * dt))

    def reset(self) -> None:
        self._x = None
        self._dx = 0.0

    def __call__(self, x: float, t: float) -> float:
        if self._x is None:
            self._x, self._t = x, t
            return x
        dt = max(1e-3, t - self._t)
        self._t = t
        self._dx += self._alpha(self._d, dt) * ((x - self._x) / dt - self._dx)
        cutoff = self._min + self._beta * abs(self._dx)
        self._x += self._alpha(cutoff, dt) * (x - self._x)
        return self._x


@dataclass(frozen=True)
class Gesture:
    kind: str  # "grab", "drag" or "release"
    amount: float = 0.0  # drag: movement, release: speed, in frame heights, downwards positive


class PinchScroll:
    def __init__(self) -> None:
        self._filter = OneEuro()
        self._held = False
        self._streak = 0
        self._y = 0.0
        self._t = 0.0
        self._speed = 0.0

    @property
    def held(self) -> bool:
        return self._held

    @staticmethod
    def pinch(joints: Joints, aspect: float) -> float:
        """Thumb to index distance relative to the size of the hand, so range does not matter."""
        scale = np.array([aspect, 1.0])
        palm = float(np.linalg.norm((joints[WRIST] - joints[MIDDLE_BASE]) * scale))
        gap = float(np.linalg.norm((joints[THUMB_TIP] - joints[INDEX_TIP]) * scale))
        return gap / max(palm, 1e-4)

    def update(self, joints: Joints | None, t: float, aspect: float = 4 / 3) -> list[Gesture]:
        if joints is None:
            if self._held and t - self._t > LOST_AFTER:
                return self._let_go(0.0)
            return []
        distance = self.pinch(joints, aspect)
        wants_change = distance > OPEN if self._held else distance < CLOSE
        self._streak = self._streak + 1 if wants_change else 0
        y = float((joints[THUMB_TIP, 1] + joints[INDEX_TIP, 1]) / 2)
        if self._streak >= CONFIRM_FRAMES:
            self._streak = 0
            if self._held:
                return self._let_go(self._speed)
            self._held = True
            self._filter.reset()
            self._y, self._t, self._speed = self._filter(y, t), t, 0.0
            return [Gesture("grab")]
        if not self._held or wants_change:
            if self._held:
                self._t = t
            return []
        smooth = self._filter(y, t)
        moved, dt = smooth - self._y, max(1e-3, t - self._t)
        self._y, self._t = smooth, t
        self._speed += 0.35 * (moved / dt - self._speed)
        return [Gesture("drag", moved)] if abs(moved) > 4e-4 else []

    def _let_go(self, speed: float) -> list[Gesture]:
        self._held = False
        self._streak = 0
        return [Gesture("release", speed if abs(speed) > FLING_MIN else 0.0)]
