"""The words in a window and where each of them is, so that a quote can be found again.

A model is good at saying which words matter and poor at saying where they are. So it quotes, and
this finds the quote. Positions are fractions of the window, from 0 to 1, whatever its size.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

import numpy as np

SURE = 0.84  # how much of a quote has to match before its place counts as certain
CLOSE = 0.62  # below this, it is a different text
LONGEST = 240
ECHO = 13  # letters in a row that a sentence and the window share, which is no accident


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def join(self, other: Box) -> Box:
        x, y = min(self.x, other.x), min(self.y, other.y)
        return Box(x, y, max(self.right, other.right) - x, max(self.bottom, other.bottom) - y)

    def holds(self, x: float, y: float, slack: float = 0.0) -> bool:
        return (
            self.x - slack <= x <= self.right + slack and self.y - slack <= y <= self.bottom + slack
        )


@dataclass(frozen=True)
class Word:
    text: str
    box: Box


@dataclass(frozen=True)
class Line:
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def box(self) -> Box:
        return union([word.box for word in self.words])


@dataclass(frozen=True)
class Match:
    boxes: tuple[Box, ...]  # one for each line that it runs over
    score: float
    first: int = 0  # the first word's number, for ordering

    @property
    def sure(self) -> bool:
        return self.score >= SURE


def union(boxes: Sequence[Box]) -> Box:
    whole = boxes[0]
    for box in boxes[1:]:
        whole = whole.join(box)
    return whole


_SAME = str.maketrans(
    {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "…": ".", "\u00a0": " "}
)


def plain(text: str) -> str:
    """Letters and digits only, in lower case. Recognition is weakest at everything else."""
    text = unicodedata.normalize("NFKC", text.translate(_SAME)).lower()
    kept = "".join(c for c in text if c.isalnum() or c in "$€£¥%+")
    return kept or "".join(c for c in text if not c.isspace())


class Page:
    """Everything that can be read in one picture of a window."""

    def __init__(self, lines: Iterable[Line]):
        self.lines = arrange([line for line in lines if line.words])
        self._words = [
            (number, word) for number, line in enumerate(self.lines) for word in line.words
        ]
        stream: list[str] = []
        owner: list[int] = []
        for index, (_, word) in enumerate(self._words):
            letters = plain(word.text)
            stream.append(letters)
            owner += [index] * len(letters)
        self._stream = "".join(stream)
        self._owner = owner
        self._codes = np.array([ord(c) for c in self._stream], dtype=np.int32)

    def __len__(self) -> int:
        return len(self._words)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    # Finding

    def find(
        self, quote: str, near: tuple[float, float] | None = None, inside: Box | None = None
    ) -> Match | None:
        """The place that fits a quote best. With several, the one nearest to `near`."""
        wanted = plain(quote[:LONGEST])
        if not wanted or not self._stream:
            return None
        found = [m for m in self.every(quote) if inside is None or _within(m, inside)]
        if not found:
            close = self._closest(wanted)
            if close is None or (inside is not None and not _within(close, inside)):
                return None
            found = [close]
        if near is not None:
            return min(found, key=lambda m: _distance(m, near))
        return found[0]

    def every(self, quote: str) -> list[Match]:
        """Every exact occurrence, in reading order. Case, spaces and punctuation do not matter."""
        wanted = plain(quote[:LONGEST])
        found: list[Match] = []
        if not wanted:
            return found
        start = self._stream.find(wanted)
        while start != -1:
            end = start + len(wanted)
            if len(wanted) > 3 or self._whole_words(start, end):
                match = self._match(start, end, 1.0)
                if not found or match.first != found[-1].first:
                    found.append(match)
            start = self._stream.find(wanted, start + 1)
        # "art" also occurs in "start". Where it stands alone, that is what was meant.
        alone = [m for m in found if self._stands_alone(m, wanted)]
        return alone or found

    def _whole_words(self, start: int, end: int) -> bool:
        before = start == 0 or self._owner[start - 1] != self._owner[start]
        after = end == len(self._owner) or self._owner[end] != self._owner[end - 1]
        return before and after

    def _stands_alone(self, match: Match, wanted: str) -> bool:
        length, index = 0, match.first
        while length < len(wanted) and index < len(self._words):
            length += len(plain(self._words[index][1].text))
            index += 1
        return length == len(wanted)

    def _closest(self, wanted: str) -> Match | None:
        """The stretch of text with the fewest differences, by edit distance (Sellers, 1980)."""
        count, size = len(wanted), len(self._codes)
        row = np.zeros(size + 1, np.int32)
        starts = np.arange(size + 1, dtype=np.int32)
        steps = np.arange(size + 1, dtype=np.int32)
        for number, letter in enumerate(wanted, start=1):
            swap = row[:-1] + (self._codes != ord(letter))
            drop = row[1:] + 1
            best = np.empty(size + 1, np.int32)
            origin = np.empty(size + 1, np.int32)
            best[0], origin[0] = number, 0
            take = swap <= drop
            best[1:] = np.where(take, swap, drop)
            origin[1:] = np.where(take, starts[:-1], starts[1:])
            # Letters that are only in the window: carry the cheapest value along from the left.
            level = best - steps
            cheapest = np.minimum.accumulate(level)
            source = np.maximum.accumulate(np.where(level == cheapest, steps, 0))
            row, starts = cheapest + steps, origin[source]
        end = int(np.argmin(row))
        start = int(starts[end])
        score = 1 - int(row[end]) / count
        if score < CLOSE or end <= start:
            return None
        return self._match(*self._tighten(start, end, wanted), score)

    def _tighten(self, start: int, end: int, wanted: str) -> tuple[int, int]:
        """Leave out words of a neighbouring line that bring the text no closer.

        With a first letter lost, "6ine7" is as far from "line7" as "ine7" is, and the 6 belongs
        to the line above.
        """
        least = _edits(self._stream[start:end], wanted)
        while (first := self._owner[start]) != (last := self._owner[end - 1]):
            after, before = bisect_right(self._owner, first), bisect_left(self._owner, last)
            if (
                self._words[first][0] != self._words[first + 1][0]
                and _edits(self._stream[after:end], wanted) <= least
            ):
                start = after
            elif (
                self._words[last][0] != self._words[last - 1][0]
                and _edits(self._stream[start:before], wanted) <= least
            ):
                end = before
            else:
                break
        return start, end

    def echo(self, sentence: str) -> Match | None:
        """The place whose words a sentence repeats: at least two in a row, or an amount."""
        said = plain(sentence)
        run = self._matcher(said).find_longest_match(0, len(said), 0, len(self._stream))
        if run.size >= ECHO:
            match = self._match(run.b, run.b + run.size, 1.0)
            if union(match.boxes).w > 0:
                return match
        for amount in re.findall(r"[$€£¥]\s?\d[\d.,]*\d|\b\d[\d.,:/-]*\d%?", sentence):
            places = self.every(amount)
            if len(places) == 1:
                return places[0]
        return None

    def _matcher(self, said: str) -> SequenceMatcher[str]:
        matcher = SequenceMatcher(None, "", self._stream, autojunk=False)
        matcher.set_seq1(said)
        return matcher

    def _match(self, start: int, end: int, score: float) -> Match:
        indexes = range(self._owner[start], self._owner[end - 1] + 1)
        rows: dict[int, list[Box]] = {}
        for index in indexes:
            number, word = self._words[index]
            rows.setdefault(number, []).append(word.box)
        return Match(tuple(union(boxes) for boxes in rows.values()), score, indexes[0])

    # Other ways to look at it

    def around(self, match: Match) -> str:
        """The line a match is on."""
        number = self._words[match.first][0]
        return self.lines[number].text[:160]

    def at(self, x: float, y: float) -> Line | None:
        """The line under a point, or the one just beside it."""
        close = [line for line in self.lines if line.box.holds(x, y, 0.012)]
        return min(close, key=lambda line: abs(line.box.centre[1] - y)) if close else None

    def label(self, box: Box) -> str:
        """What stands to the left on the same row, such as the name of an amount."""
        middle = box.centre[1]
        left = [
            line
            for line in self.lines
            if line.box.right < box.x and line.box.y <= middle <= line.box.bottom
        ]
        nearest = max(left, key=lambda line: line.box.right, default=None)
        return nearest.text if nearest is not None and len(nearest.words) <= 6 else ""

    def block(self, x: float, y: float) -> Box | None:
        """The paragraph around a point."""
        line = self.at(x, y)
        if line is None:
            return None
        return next((union([one.box for one in b]) for b in blocks(self.lines) if line in b), None)

    def within(self, box: Box) -> str:
        """The text inside an area."""
        kept = []
        for line in self.lines:
            words = [w.text for w in line.words if box.holds(*w.box.centre)]
            if words:
                kept.append(" ".join(words))
        return "\n".join(kept)


def _edits(one: str, other: str) -> int:
    """How many letters must be added, removed or changed."""
    row = list(range(len(other) + 1))
    for number, letter in enumerate(one, start=1):
        corner, row[0] = row[0], number
        for index, wanted in enumerate(other, start=1):
            cost = min(row[index] + 1, row[index - 1] + 1, corner + (letter != wanted))
            corner, row[index] = row[index], cost
    return row[-1]


def _within(match: Match, box: Box) -> bool:
    return any(box.holds(*b.centre) for b in match.boxes)


def _distance(match: Match, near: tuple[float, float]) -> float:
    x, y = union(match.boxes).centre
    return (x - near[0]) ** 2 + (y - near[1]) ** 2


# Reading order


def blocks(lines: Sequence[Line]) -> list[list[Line]]:
    """Group lines into paragraphs and columns: close together, and one under the other."""
    groups: list[list[Line]] = []
    for line in sorted(lines, key=lambda one: (one.box.y, one.box.x)):
        box, best = line.box, None
        for group in groups:
            last = group[-1].box
            gap = box.y - last.bottom
            shared = min(box.right, last.right) - max(box.x, last.x)
            alike = 0.6 < box.h / max(1e-6, last.h) < 1.7
            if (
                -0.4 * last.h <= gap <= 0.9 * max(box.h, last.h)
                and shared > 0.4 * min(box.w, last.w)
                and alike
                and (best is None or gap < box.y - best[-1].box.bottom)
            ):
                best = group
        if best is None:
            groups.append([line])
        else:
            best.append(line)
    return groups


def arrange(lines: Sequence[Line]) -> list[Line]:
    """Lines in the order a person reads them, so that a sentence can run over several."""
    groups = blocks(lines)
    groups.sort(key=lambda g: (round(union([one.box for one in g]).y, 2), g[0].box.x))
    return [line for group in groups for line in group]


# Comparing two pictures of the same window


@dataclass(frozen=True)
class Change:
    boxes: tuple[Box, ...]
    now: str
    before: str = ""  # empty for something new


def changes(before: Page, now: Page) -> tuple[list[Change], list[str]]:
    """What is new or different in `now`, and the text that has gone."""
    old, new = [_key(line) for line in before.lines], [_key(line) for line in now.lines]
    found: list[Change] = []
    gone: list[str] = []
    for kind, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind == "equal":
            continue
        was, is_ = list(before.lines[a:b]), list(now.lines[c:d])
        # Lines that only moved are not news.
        moved = {_key(line) for line in is_} & {_key(line) for line in before.lines}
        is_ = [line for line in is_ if _key(line) not in moved]
        was = [line for line in was if _key(line) not in set(new)]
        for line in is_:
            pair = next((one for one in was if _same_place(one, line)), None) or max(
                was, key=lambda one: _alike(one, line), default=None
            )
            if pair is not None and (_same_place(pair, line) or _alike(pair, line) > 0.55):
                was.remove(pair)
                found += _inside(pair, line)
            else:
                found.append(Change((line.box,), line.text))
        gone += [line.text for line in was]
    return found, gone


def _key(line: Line) -> str:
    return plain(line.text)


def _same_place(a: Line, b: Line) -> bool:
    return abs(a.box.x - b.box.x) < 0.012 and abs(a.box.centre[1] - b.box.centre[1]) < 0.008


def _alike(a: Line, b: Line) -> float:
    return SequenceMatcher(None, _key(a), _key(b), autojunk=False).ratio()


def _inside(before: Line, now: Line) -> list[Change]:
    """Which words of a line are different."""
    old, new = [plain(w.text) for w in before.words], [plain(w.text) for w in now.words]
    found = []
    for kind, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind in ("replace", "insert") and d > c:
            words = now.words[c:d]
            was = " ".join(w.text for w in before.words[a:b])
            box = union([w.box for w in words])
            found.append(Change((box,), " ".join(w.text for w in words), was))
    return found or [Change((now.box,), now.text, before.text)]


def readable(page: Page) -> list[tuple[str, tuple[Box, ...]]]:
    """The window as sentences to read aloud, each with its place. Buttons and labels are left out.

    A block counts as prose when it has several words to the line. Everything else on a screen is
    interface, and hearing it read out is tiring.
    """
    sentences: list[tuple[str, tuple[Box, ...]]] = []
    for block in blocks(page.lines):
        words = [(number, w) for number, line in enumerate(block) for w in line.words]
        if len(words) < 7 or len(words) / len(block) < 3.5:
            continue
        start = 0
        for index, (_, word) in enumerate(words):
            last = index == len(words) - 1
            ends = re.search(r"[.!?…][\"”’')\]]*$", word.text) and index - start >= 2
            if ends or last:
                part = words[start : index + 1]
                rows: dict[int, list[Box]] = {}
                for number, w in part:
                    rows.setdefault(number, []).append(w.box)
                text = " ".join(w.text for _, w in part)
                sentences.append((text, tuple(union(b) for b in rows.values())))
                start = index + 1
    return sentences
