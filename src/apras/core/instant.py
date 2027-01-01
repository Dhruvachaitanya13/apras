"""Questions this computer can answer by itself, in no time and with nothing sent anywhere.

The patterns are strict on purpose. A question that is only similar goes to a model as usual,
because a quick wrong answer is worse than one that takes a second.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from apras.features import timers
from apras.features.calc import CalcError, calculate

_POLITE = r"^(?:hey |ok(?:ay)? |so |please |can you |could you |quickly )*"
_NOW = r"(?: (?:right )?now| today| please| here)?[?.! ]*$"
_TIME = re.compile(
    rf"{_POLITE}(?:what(?:'s|’s| is) the (?:current )?time|what time is it|"
    rf"(?:tell me|do you have) the time){_NOW}",
    re.I,
)
_DATE = re.compile(
    rf"{_POLITE}(?:what(?:'s|’s| is) (?:the |today(?:'s|’s) )?date|what day is it|"
    rf"what(?:'s|’s| is) today){_NOW}",
    re.I,
)
_SUM = re.compile(
    rf"{_POLITE}(?P<asked>what(?:'s|’s| is)|how much is|calculate|work out|compute)?\s*"
    r"(?P<sum>[-+(]*[$€£₹]?\d[\d,.\s()+\-*/×÷x^%$€£₹a-z]*?)\s*[=?.! ]*$",
    re.I,
)
_WORDS = (
    (r"\bdivided by\b|\bover\b", "/"),
    (r"\btimes\b|\bmultiplied by\b|(?<=[\d)%\s])x(?=[\s\d($])", "*"),
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
    (r"\bper ?cent\b", "%"),
)
_TIMER = (
    # set a timer for 10 minutes, start a 10 minute timer for the tea
    re.compile(
        rf"{_POLITE}(?:set|start|run|give me)(?: me)?(?: an?| the)? (?:timer|countdown|alarm)"
        r"(?: for| of| at)? (?P<rest>.+)$",
        re.I,
    ),
    re.compile(
        rf"{_POLITE}(?:(?:set|start|run|give me)(?: me)? )?(?:an? )?"
        r"(?P<rest>\d+(?:\.\d+)?[ -]?(?:s|sec|seconds?|m|min|minutes?|h|hours?))[ -]"
        r"(?:timer|countdown)(?P<more>.*)$",
        re.I,
    ),
    re.compile(
        rf"{_POLITE}remind me (?P<rest>(?:in|at) \d.+)$",
        re.I,
    ),
)


@dataclass(frozen=True)
class Instant:
    text: str
    timer: dict[str, Any] = field(default_factory=dict)  # seconds and label, when one is wanted


def answer(message: str, now: datetime) -> Instant | None:
    """The answer, or None if this needs a model."""
    message = " ".join(message.split())
    if len(message) > 120:
        return None
    if _TIME.match(message):
        return Instant(f"It’s {_clock(now)}.")
    if _DATE.match(message):
        return Instant(f"It’s {now:%A}, {now:%B} {now.day}, {now.year}.")
    for pattern in _TIMER:
        if (match := pattern.match(message)) is not None:
            return _timer(match, now)
    return _sum(message)


def _clock(now: datetime) -> str:
    return now.strftime("%I:%M %p").lstrip("0")


def _timer(match: re.Match[str], now: datetime) -> Instant | None:
    rest = match["rest"].strip(" ?.!").replace("-", " ")
    more = (match.groupdict().get("more") or "").strip(" ?.!")
    try:
        seconds, label = timers.understand(f"{rest} {more}".strip(), now)
    except timers.TimerError:
        return None
    # Words that were not understood may have been part of the time: "10 minutes before noon".
    if re.match(r"(?:before|after|and|or|from|past|to \d|half)\b", label, re.I):
        return None
    if re.match(r"at |\d{1,2}(?::\d\d)? ?[ap]m|\d{1,2}:\d\d", rest, re.I):
        then = datetime.fromtimestamp(now.timestamp() + seconds, now.tzinfo)
        text = f"Timer set until {_clock(then)}"
    else:
        text = f"Timer set for {_length(seconds)}"
    text = f"{text}: {label}." if label else f"{text}."
    return Instant(text, {"seconds": seconds, "label": label})


def _length(seconds: float) -> str:
    """1 hour 30 minutes"""
    minutes, left = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    parts = ((hours, "hour"), (minutes, "minute"), (left, "second"))
    return " ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in parts if n)


def _sum(message: str) -> Instant | None:
    match = _SUM.match(message)
    if match is None:
        return None
    sum_, asked = match["sum"].strip(), (match["asked"] or "").lower()
    text = sum_
    for pattern, sign in _WORDS:
        text = re.sub(pattern, sign, text, flags=re.I)
    if re.search(r"[a-z]", re.sub(r"\bof\b", "", text), re.I):
        return None
    numbers = re.findall(r"\d[\d,.]*", text)
    if len(numbers) < 2 and "%" not in text:
        return None
    # 24/7, 9/11, 12/31/2026 and 2020-2024 are names and dates far more often than sums.
    if re.fullmatch(r"[\d.,]+(?:\s?[-/]\s?[\d.,]+)+", text) and asked not in (
        "calculate", "work out", "compute", "how much is",
    ) and " " not in text.strip():  # fmt: skip
        return None
    try:
        result = calculate(text)
    except CalcError:
        return None
    money = next((c for c in sum_ if c in "$€£₹"), "")
    return Instant(f"{sum_} = {_grouped(result, money)}")


def _grouped(number: str, money: str = "") -> str:
    """36000.5 as 36,000.5"""
    sign, digits = ("-", number[1:]) if number.startswith("-") else ("", number)
    whole, dot, rest = digits.partition(".")
    return f"{sign}{money}{int(whole):,}{dot}{rest}" if whole.isdigit() else number
