"""Colours and text contrast, measured from the picture itself."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

Pixels = npt.NDArray[np.uint8]  # height, width, then red, green and blue


@dataclass(frozen=True)
class Reading:
    """The colours of one spot: what is in front, what is behind, and how far apart they are."""

    text: str
    background: str
    contrast: float
    better: str = ""  # the closest shade of the text colour that passes, when this one does not

    def as_dict(self) -> dict[str, Any]:
        """WCAG 2.2 asks for 4.5 for normal text, 3 for large text, and 7 and 4.5 for AAA."""
        found = {
            "text": self.text,
            "background": self.background,
            "contrast": round(self.contrast, 2),
            "normal_text": _level(self.contrast, 4.5, 7.0),
            "large_text": _level(self.contrast, 3.0, 4.5),
        }
        if self.better:
            found["passes_instead"] = self.better
        return found


def _level(ratio: float, passing: float, strict: float) -> str:
    return "AAA" if ratio >= strict else ("AA" if ratio >= passing else "fail")


def luminance(rgb: Any) -> float:
    channel = np.asarray(rgb, dtype=float) / 255
    linear = np.where(channel <= 0.04045, channel / 12.92, ((channel + 0.055) / 1.055) ** 2.4)
    return float(linear @ np.array([0.2126, 0.7152, 0.0722]))


def contrast(first: Any, second: Any) -> float:
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _hex(rgb: Any) -> str:
    return "#" + "".join(f"{round(float(part)):02X}" for part in rgb)


def passing(text: Any, background: Any, wanted: float = 4.5) -> str:
    """The text colour, moved towards black or white only as far as it has to go."""
    start, options = np.asarray(text, dtype=float), []
    for end in (np.zeros(3), np.full(3, 255.0)):
        for step in range(1, 101):
            shade = np.round(start + (end - start) * step / 100)
            if contrast(shade, background) >= wanted:
                options.append((step, _hex(shade)))
                break
    return min(options)[1] if options else ""


def read_spot(pixels: Pixels, x: float, y: float) -> Reading:
    """Read the colours around a point given as fractions of the picture's width and height.

    The background is the most common colour there. The text is the colour furthest from it that
    still covers more than stray pixels, because the edges of letters are blends of the two.
    """
    height, width = pixels.shape[:2]
    across, down = max(20, round(width * 0.035)), max(9, round(height * 0.016))
    middle_x = min(width - 1, max(0, round(x * width)))
    middle_y = min(height - 1, max(0, round(y * height)))
    patch = pixels[
        max(0, middle_y - down) : middle_y + down + 1,
        max(0, middle_x - across) : middle_x + across + 1,
    ].reshape(-1, 3)
    groups, member, sizes = np.unique(patch // 12, axis=0, return_inverse=True, return_counts=True)
    member = member.reshape(-1)
    colours = [np.median(patch[member == index], axis=0) for index in range(len(groups))]
    behind = colours[int(np.argmax(sizes))]
    common = [c for c, size in zip(colours, sizes, strict=True) if size >= len(patch) * 0.006]
    front = max(common, key=lambda colour: contrast(colour, behind))
    ratio = contrast(front, behind)
    # A plain area has no text to improve.
    better = passing(front, behind) if 1.15 < ratio < 4.5 else ""
    return Reading(_hex(front), _hex(behind), ratio, better)
