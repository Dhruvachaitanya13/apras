"""Find one hand and its 21 joints with OpenCV's DNN module.

The two networks are MediaPipe's palm detector and hand landmark model, in the ONNX form published
by OpenCV Zoo (Apache-2.0). Running them directly keeps the MediaPipe runtime, which reports usage
metrics to Google, out of the process that sees the camera.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

Array = np.ndarray[Any, Any]

PALM_SIZE = 192
HAND_SIZE = 224
WRIST, MIDDLE_BASE = 0, 9
STEADY = [0, 1, 2, 3, 5, 6, 9, 10, 13, 14, 17, 18]  # joints that move little when fingers curl


def _anchors() -> Array:
    """Centres of the detector's 2016 anchors: a 24x24 grid of 2, then a 12x12 grid of 6."""
    grids = []
    for cells, repeat in ((24, 2), (12, 6)):
        ys, xs = np.mgrid[0:cells, 0:cells]
        centres = np.stack([(xs + 0.5) / cells, (ys + 0.5) / cells], axis=-1).reshape(-1, 2)
        grids.append(np.repeat(centres, repeat, axis=0))
    return np.concatenate(grids).astype(np.float32)


class HandTracker:
    """Returns joints as a (21, 2) array in image-relative units, or None."""

    def __init__(self, palm_model: str, hand_model: str):
        self._palm = cv2.dnn.readNet(palm_model)
        self._hand = cv2.dnn.readNet(hand_model)
        self._anchors = _anchors()
        self._region: tuple[Array, float, float] | None = None  # centre, side, angle

    def reset(self) -> None:
        self._region = None

    def __call__(self, frame: Array) -> Array | None:
        """`frame` is BGR. The slow palm search only runs when no hand is being followed."""
        region = self._region or self._find_palm(frame)
        if region is None:
            return None
        joints = self._read_joints(frame, region)
        if joints is None and self._region is not None:
            region = self._find_palm(frame)
            joints = self._read_joints(frame, region) if region else None
        if joints is None:
            self._region = None
            return None
        self._region = self._region_from_joints(joints)
        height, width = frame.shape[:2]
        return (joints / np.array([width, height], np.float32)).astype(np.float32)

    def _find_palm(self, frame: Array) -> tuple[Array, float, float] | None:
        height, width = frame.shape[:2]
        side = max(height, width)
        canvas = np.zeros((side, side, 3), np.uint8)
        top, left = (side - height) // 2, (side - width) // 2
        canvas[top : top + height, left : left + width] = frame
        small = cv2.resize(canvas, (PALM_SIZE, PALM_SIZE), interpolation=cv2.INTER_AREA)
        blob = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)[None].astype(np.float32) / 255.0
        self._palm.setInput(blob)
        outputs = self._palm.forward(self._palm.getUnconnectedOutLayersNames())
        boxes = next(o for o in outputs if o.shape[-1] == 18)[0]
        scores = next(o for o in outputs if o.shape[-1] == 1)[0, :, 0]
        best = int(np.argmax(scores))
        if 1 / (1 + np.exp(-np.clip(scores[best], -60, 60))) < 0.6:
            return None
        points = boxes[best, 4:].reshape(7, 2) / PALM_SIZE + self._anchors[best]
        size = boxes[best, 2:4] / PALM_SIZE
        centre = boxes[best, :2] / PALM_SIZE + self._anchors[best]
        offset = np.array([left, top], np.float32)
        wrist, middle = points[0] * side - offset, points[2] * side - offset
        angle = self._angle(wrist, middle)
        reach = float(max(size)) * side
        up = np.array([np.sin(angle), -np.cos(angle)], np.float32)
        return centre * side - offset + up * reach * 0.5, reach * 2.6, angle

    @staticmethod
    def _angle(wrist: Array, middle: Array) -> float:
        """How far the hand is turned from pointing straight up, in radians."""
        dx, dy = middle - wrist
        return float(np.arctan2(dx, -dy))

    def _region_from_joints(self, joints: Array) -> tuple[Array, float, float]:
        angle = self._angle(joints[WRIST], joints[MIDDLE_BASE])
        cos, sin = np.cos(-angle), np.sin(-angle)
        turned = joints[STEADY] @ np.array([[cos, sin], [-sin, cos]], np.float32)
        low, high = turned.min(axis=0), turned.max(axis=0)
        middle = (low + high) / 2
        back = np.array([[cos, -sin], [sin, cos]], np.float32)
        side = float(max(high - low)) * 2.0
        up = np.array([np.sin(angle), -np.cos(angle)], np.float32)
        return middle @ back + up * float(high[1] - low[1]) * 0.1, side, angle

    def _read_joints(self, frame: Array, region: tuple[Array, float, float]) -> Array | None:
        centre, side, angle = region
        if side < 20:
            return None
        matrix = cv2.getRotationMatrix2D(
            (float(centre[0]), float(centre[1])), float(np.degrees(angle)), HAND_SIZE / side
        )
        matrix[:, 2] += HAND_SIZE / 2 - centre
        crop = cv2.warpAffine(frame, matrix, (HAND_SIZE, HAND_SIZE))
        blob = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)[None].astype(np.float32) / 255.0
        self._hand.setInput(blob)
        outputs = self._hand.forward(self._hand.getUnconnectedOutLayersNames())
        # Order in the published model: screen joints, confidence, handedness, world joints.
        if float(outputs[1].reshape(-1)[0]) < 0.7:
            return None
        joints = outputs[0].reshape(21, 3)[:, :2].astype(np.float32)
        inverse = cv2.invertAffineTransform(matrix).astype(np.float32)
        return joints @ inverse[:, :2].T + inverse[:, 2]
