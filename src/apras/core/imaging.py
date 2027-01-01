"""Encode a captured window for a model without touching the disk."""

from __future__ import annotations

import base64

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QImage

from apras.desktop.base import Frame
from apras.features.colour import Pixels
from apras.features.words import Box

MAX_SIDE = 1568
FLAT = 0.86  # share of neighbouring pixels that match, above which PNG is smaller and sharper
JPEG_QUALITY = 78


def to_image(frame: Frame) -> QImage:
    if frame.encoding != "bgra":
        image = QImage.fromData(QByteArray(frame.data))
        if image.isNull():
            raise RuntimeError("The window image could not be decoded.")
        return image
    # Format_RGB32 is BGRA in memory on little-endian machines and ignores alpha.
    return QImage(
        frame.data, frame.width, frame.height, frame.stride, QImage.Format.Format_RGB32
    ).copy()


def pixels(frame: Frame) -> Pixels:
    """The picture as rows of red, green and blue."""
    image = to_image(frame).convertToFormat(QImage.Format.Format_RGB888)
    flat = np.frombuffer(image.constBits(), np.uint8)
    rows = flat.reshape(image.height(), image.bytesPerLine())[:, : image.width() * 3]
    return rows.reshape(image.height(), image.width(), 3).copy()


def crop(frame: Frame, box: Box) -> Frame:
    """One part of a picture."""
    image = to_image(frame).convertToFormat(QImage.Format.Format_RGB32)
    x, y = round(box.x * image.width()), round(box.y * image.height())
    wide, tall = max(8, round(box.w * image.width())), max(8, round(box.h * image.height()))
    part = image.copy(QRect(x, y, wide, tall).intersected(image.rect()))
    return Frame(part.width(), part.height(), part.bytesPerLine(), bytes(part.constBits()))


def encode(frame: Frame) -> dict[str, str]:
    """Return a picture as a message part, in whichever format is quicker to make and upload.

    Flat interfaces are smaller and sharper as PNG. Photos, video and gradients are far smaller as
    JPEG, and quicker to encode.
    """
    image = to_image(frame)
    if max(image.width(), image.height()) > MAX_SIDE:
        image = image.scaled(
            MAX_SIDE,
            MAX_SIDE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    flat = _is_flat(image)
    data = _save(image, "PNG", 70) if flat else _save(image, "JPEG", JPEG_QUALITY)
    mime = "image/png" if flat else "image/jpeg"
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(data).decode("ascii")}


def _is_flat(image: QImage) -> bool:
    """Judge by every eighth row, which takes about a millisecond."""
    if image.format() != QImage.Format.Format_RGB32:
        image = image.convertToFormat(QImage.Format.Format_RGB32)
    rows = np.frombuffer(image.constBits(), np.uint32).reshape(image.height(), -1)[::8]
    return bool(np.mean(rows[:, 1:] == rows[:, :-1]) > FLAT)


def png(image: QImage) -> bytes:
    """A picture as a PNG file in memory."""
    return _save(image, "PNG", 90)


def _save(image: QImage, kind: str, quality: int) -> bytes:
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, kind, quality):  # type: ignore[call-overload]
        raise RuntimeError("The window image could not be encoded.")
    buffer.close()
    return bytes(raw.data())
