"""Understanding "10m tea", "1h30" and "at 15:00" without asking anyone."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import numpy as np
import numpy.typing as npt

LONGEST = timedelta(hours=24)
_CLOCK = re.compile(r"^(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b\s*", re.I)
_SPAN = re.compile(
    r"^(?:in\s+|for\s+)?(?:(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hours?)\b\s*)?"
    r"(?:(\d+(?:\.\d+)?)\s*(?:m|min|mins|minutes?)?\b\s*)?"
    r"(?:(\d+)\s*(?:s|sec|secs|seconds?)\b\s*)?",
    re.I,
)
_SHORT = re.compile(r"(\d)(h|hr)(\d)", re.I)


class TimerError(ValueError):
    """A time that makes no sense, in words that can be shown."""


def until(clock: str, now: datetime) -> float:
    """Seconds until a time of day, today or tomorrow."""
    match = _CLOCK.match(clock.strip())
    if match is None:
        raise TimerError("I did not understand that time.")
    hour, minute, half = int(match[1]), int(match[2] or 0), (match[3] or "").lower()
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        raise TimerError("That is not a time of day.")
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def understand(text: str, now: datetime) -> tuple[float, str]:
    """Turn "10m tea" into 600 seconds and "tea"."""
    text = text.strip()
    if re.match(r"^(?:at\s|\d{1,2}:\d{2}|\d{1,2}\s*[ap]m\b)", text, re.I):
        match = _CLOCK.match(text)
        assert match is not None  # noqa: S101
        return until(text, now), _label(text[match.end() :])
    text = _SHORT.sub(r"\1\2 \3", text)
    match = _SPAN.match(text)
    if match is None or not any(match.groups()):
        raise TimerError("Say how long, for example “10m tea” or “at 15:00”.")
    hours, minutes, seconds = (float(part or 0) for part in match.groups())
    return check(hours * 3600 + minutes * 60 + seconds), _label(text[match.end() :])


def check(seconds: float) -> float:
    if seconds < 1:
        raise TimerError("That is too short for a timer.")
    if seconds > LONGEST.total_seconds():
        raise TimerError("Timers can run for up to 24 hours, and end when Apras quits.")
    return seconds


def _label(text: str) -> str:
    return re.sub(r"^(?:for|to|about|called)\s+", "", text.strip(" .,:"), flags=re.I)[:80]


def clock(seconds: float) -> str:
    """What is left, as people read it: 9:05 or 1:02:30."""
    whole = max(0, round(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, left = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{left:02}" if hours else f"{minutes}:{left:02}"


def chime(rate: int = 24_000) -> npt.NDArray[np.int16]:
    """Three soft notes, like a struck glass, played twice."""
    notes = []
    for pitch in (659.3, 784.0, 1046.5):
        t = np.arange(int(rate * 0.95)) / rate
        tone = np.sin(2 * np.pi * pitch * t) + 0.28 * np.sin(2 * np.pi * pitch * 2.76 * t) * np.exp(
            -t * 9
        )
        notes.append(tone * np.exp(-t * 4.2) * np.minimum(1, t / 0.004))
    phrase = np.zeros(int(rate * 1.7))
    for index, note in enumerate(notes):
        start = int(rate * 0.17 * index)
        phrase[start : start + len(note)] += note
    whole = np.concatenate([phrase, phrase])
    return np.asarray(whole / np.max(np.abs(whole)) * 11_000, dtype=np.int16)
