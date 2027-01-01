"""Checks a chart before it is drawn, and picks sensible axis steps."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

MOST_SERIES, MOST_POINTS = 4, 60


class ChartError(ValueError):
    """Why a set of numbers cannot be charted, in words that can be shown."""


@dataclass(frozen=True)
class Chart:
    kind: str  # "bar" or "line"
    title: str
    labels: tuple[str, ...]
    series: tuple[tuple[str, tuple[float, ...]], ...]
    unit: str = ""

    @property
    def values(self) -> list[float]:
        return [value for _, row in self.series for value in row]


def parse(data: dict[str, Any]) -> Chart:
    labels = tuple(str(label)[:60] for label in data.get("labels") or [])
    rows = data.get("series") or []
    if not labels or not rows:
        raise ChartError("There are no numbers to chart.")
    if len(rows) > MOST_SERIES:
        raise ChartError(f"A chart shows up to {MOST_SERIES} series. Choose the ones that matter.")
    if len(labels) > MOST_POINTS:
        raise ChartError(f"A chart shows up to {MOST_POINTS} points. Group or shorten the data.")
    series = []
    for index, row in enumerate(rows):
        values = tuple(float(value) for value in row["values"])
        if len(values) != len(labels):
            raise ChartError("Every series needs one value for each label.")
        if not all(math.isfinite(value) for value in values):
            raise ChartError("One of the values is not a number.")
        series.append((str(row.get("name") or f"Series {index + 1}")[:40], values))
    kind = "line" if data.get("kind") == "line" and len(labels) > 2 else "bar"
    return Chart(
        kind, str(data.get("title") or "")[:90], labels, tuple(series), str(data.get("unit") or "")
    )


def ticks(values: list[float], bars: bool, wanted: int = 4) -> list[float]:
    """Round axis steps that cover the values. Bars always start from zero."""
    low, high = min(values), max(values)
    if bars:
        low, high = min(0.0, low), max(0.0, high)
    if low == high:
        low, high = min(low, 0.0), max(high, 1.0) if high <= 0 else high * 1.2
    rough = (high - low) / wanted
    power = 10 ** math.floor(math.log10(rough))
    step = next(s * power for s in (1, 2, 2.5, 5, 10) if s * power >= rough * 0.999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [round(index * step, 10) for index in range(first, last + 1)]


def show(value: float, unit: str = "") -> str:
    """A number as people write it: 1,240, 12.5K or $3.2M."""
    size = abs(value)
    for limit, unit_size, letter in ((1e9, 1e9, "B"), (1e6, 1e6, "M"), (1e4, 1e3, "K")):
        if size >= limit:
            tenths = math.floor(size / unit_size * 10 + 0.5 + 1e-9) / 10  # halves round up
            text = f"{math.copysign(tenths, value):.1f}".removesuffix(".0") + letter
            break
    else:
        text = f"{value:,.2f}".rstrip("0").rstrip(".") if value % 1 else f"{value:,.0f}"
    if unit in ("$", "€", "£", "₹", "¥"):
        return f"-{unit}{text[1:]}" if text.startswith("-") else unit + text
    return text + (unit if unit in ("%", "°") else f" {unit}" if unit else "")
