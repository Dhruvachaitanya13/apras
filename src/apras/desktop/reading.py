"""Reads the text in a picture of a window, on this computer.

macOS has excellent text recognition built in. On Windows and Linux, Tesseract is used when it is
installed. Without either, spots on the screen are shown where the model believes they are, and
marked as uncertain. Pictures are passed in memory, and never as files.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from itertools import pairwise
from typing import Any

from apras.desktop.base import Frame
from apras.features.words import Box, Line, Page, Word

log = logging.getLogger(__name__)

SMALLEST = 0.004  # of the picture's height. Interfaces use far smaller type than documents
TESSERACT_SECONDS = 12.0


class ReadingError(Exception):
    """The text could not be read."""


@lru_cache(maxsize=1)
def tesseract() -> str | None:
    return shutil.which("tesseract")


def available() -> bool:
    if sys.platform == "darwin":
        return importlib.util.find_spec("Vision") is not None
    return tesseract() is not None


MISSING = (
    "one new part is missing, so places are approximate. Start it with: sh start.sh"
    if sys.platform == "darwin"
    else "places are approximate. Install Tesseract to light up exact words"
)


def read(frame: Frame) -> Page:
    """All the text in one picture. Raises ReadingError. Takes a moment, so call it off the
    interface thread."""
    try:
        if sys.platform == "darwin":
            return Page(_vision(frame))
        if tesseract() is not None:
            return Page(_tesseract(frame))
    except Exception as exc:  # recognition is a help, and never worth an error message
        log.warning("The text in the window could not be read: %s", type(exc).__name__)
        raise ReadingError from exc
    raise ReadingError


def _vision(frame: Frame) -> list[Line]:
    """Apple's Vision framework. It runs on the device and sends nothing."""
    import Foundation
    import objc
    import Vision

    from apras.core.imaging import png, to_image

    picture = png(to_image(frame)) if frame.encoding == "bgra" else frame.data
    lines: list[Line] = []
    with objc.autorelease_pool():
        data = Foundation.NSData.dataWithBytes_length_(picture, len(picture))
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        # Correction turns part numbers and names into dictionary words. Quotes must match.
        request.setUsesLanguageCorrection_(False)
        request.setMinimumTextHeight_(SMALLEST)
        if request.respondsToSelector_("setAutomaticallyDetectsLanguage:"):  # macOS 13
            request.setAutomaticallyDetectsLanguage_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
        done, _ = handler.performRequests_error_([request], None)
        if not done:
            raise ReadingError
        for observation in request.results() or []:
            best = observation.topCandidates_(1)
            if not best:
                continue
            words = _split(best[0])
            if words:
                lines.append(Line(tuple(words)))
    return lines


def _split(candidate: Any) -> list[Word]:
    """One recognised line as words with places. Apple counts in UTF-16 units from the bottom."""
    text = str(candidate.string())
    words = []
    for found in re.finditer(r"\S+", text):
        start = len(text[: found.start()].encode("utf-16-le")) // 2
        length = len(found.group().encode("utf-16-le")) // 2
        place, _ = candidate.boundingBoxForRange_error_((start, length), None)
        if place is None:
            continue
        box = place.boundingBox()
        words.append(
            Word(
                found.group(),
                Box(
                    float(box.origin.x),
                    1 - float(box.origin.y) - float(box.size.height),
                    float(box.size.width),
                    float(box.size.height),
                ),
            )
        )
    return words


def _tesseract(frame: Frame) -> list[Line]:
    from PySide6.QtCore import Qt

    from apras.core.imaging import png, to_image

    image = to_image(frame)
    # It was made for scanned pages, so it wants letters about twice as large as on a screen.
    grown = image.scaled(
        image.width() * 2,
        image.height() * 2,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    command = [tesseract() or "", "stdin", "stdout", "--psm", "11", "tsv"]
    done = subprocess.run(  # noqa: S603
        command, input=png(grown), capture_output=True, timeout=TESSERACT_SECONDS, check=True
    )
    wide, tall = grown.width(), grown.height()
    rows: dict[tuple[str, ...], list[Word]] = {}
    for row in done.stdout.decode("utf-8", "replace").splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or cells[0] != "5" or not cells[11].strip() or float(cells[10]) < 20:
            continue
        x, y, w, h = (float(value) for value in cells[6:10])
        box = Box(x / wide, y / tall, w / wide, h / tall)
        rows.setdefault(tuple(cells[1:5]), []).append(Word(cells[11].strip(), box))
    pieces = [line for words in rows.values() for line in _apart(words, wide / tall)]
    return _together(pieces, wide / tall)


def _together(pieces: list[Line], shape: float) -> list[Line]:
    """Join pieces of one row. Tesseract sometimes files the words of a short line separately."""
    lines: list[Line] = []
    for piece in sorted(pieces, key=lambda line: line.box.x):
        box = piece.box
        for index, line in enumerate(lines):
            end = line.words[-1].box
            level = min(end.bottom, box.bottom) - max(end.y, box.y)
            gap = (box.x - end.right) * shape
            small, large = sorted((end.h, box.h))
            if level > 0.6 * small and large < 2 * small and -0.3 * large < gap < 0.9 * large:
                lines[index] = Line((*line.words, *piece.words))
                break
        else:
            lines.append(piece)
    return lines


def _apart(words: list[Word], shape: float) -> list[Line]:
    """Split a row at wide gaps. Two columns are two lines, even when they are level."""
    lines, current = [], [words[0]]
    for before, word in pairwise(words):
        if (word.box.x - before.box.right) * shape > 2.2 * max(before.box.h, word.box.h):
            lines.append(Line(tuple(current)))
            current = []
        current.append(word)
    return [*lines, Line(tuple(current))]
