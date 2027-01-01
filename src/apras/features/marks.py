"""Where an answer points. A model writes marks into its text, and this takes them out again.

    Your bill rose because of a late fee. {{Late payment fee}}

The words in braces are copied from the window, and Apras finds them there. Marks arrive as part of
the answer, so pointing costs no extra request and works with every model.

    {{words}}                    these words
    {{words @610,420}}           the ones about here, 0-999 across and down
    {{@512,340}}                 something without words
    {{words :: a short note}}    with a note beside it
    {{!words}}                   a problem
    {{part | part -> whole}}     parts that lead to something
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from apras.features.words import Box, Page
from apras.voice.text import Sentences

LONGEST_MARK = 320
ABOUT = (0.13, 0.09)  # the size of "about here", as parts of the window

_PLACE = re.compile(r"@\s*(\d{1,4})\s*[,;]\s*(\d{1,4})\s*$")
_QUOTES = "\"'“”‘’` "
_ENDS = tuple(".!?…:;)]\"”’'")
# Words that cannot stand at the end of a phrase, so what follows them belongs to the sentence.
_HANGING = re.compile(
    r"\b(?:the|a|an|your|my|this|that|its|of|to|at|in|on|by|for|from|with|and|or|is|are|was|says|"
    r"press|click|choose|select|open|called|labelled|labeled|named)$",
    re.I,
)


@dataclass(frozen=True)
class Target:
    """One thing in the window: its words, about where it is, or both."""

    words: str = ""
    at: tuple[float, float] | None = None


@dataclass(frozen=True)
class Mark:
    targets: tuple[Target, ...]
    joins: tuple[Target, ...] = ()  # what the targets lead to
    note: str = ""
    problem: bool = False


@dataclass(frozen=True)
class Spot:
    """A mark that has been found in the window."""

    boxes: tuple[Box, ...]
    joins: tuple[Box, ...] = ()
    note: str = ""
    problem: bool = False
    sure: bool = True


def understand(body: str) -> Mark | None:
    """What one pair of braces says. None when there is nothing in it."""
    body = body.strip()
    problem = body.startswith("!")
    body, _, note = body.lstrip("!").partition(" :: ")
    left, _, right = re.sub(r"\s→\s", " -> ", body).partition(" -> ")
    targets, joins = _targets(left), _targets(right)
    if not targets:
        targets, joins = joins, ()
    return Mark(targets, joins, note.strip(_QUOTES)[:90], problem) if targets else None


def _targets(text: str) -> tuple[Target, ...]:
    found = []
    for part in text.split(" | ")[:8]:
        place = _PLACE.search(part)
        at = None
        if place is not None:
            at = (min(999, int(place[1])) / 999, min(999, int(place[2])) / 999)
            part = part[: place.start()]
        words = part.strip(_QUOTES)
        if words or at:
            found.append(Target(words, at))
    return tuple(found)


class Reader:
    """Takes marks out of an answer as it streams in."""

    def __init__(self) -> None:
        self.text = ""  # the answer without its marks
        self._raw = ""

    def feed(self, piece: str) -> tuple[str, list[tuple[int, Mark]]]:
        """New text without marks, and the marks in it with their places in `self.text`."""
        self._raw += piece
        return self._take(final=False)

    def finish(self) -> tuple[str, list[tuple[int, Mark]]]:
        return self._take(final=True)

    def _take(self, final: bool) -> tuple[str, list[tuple[int, Mark]]]:
        before = len(self.text)
        marks: list[tuple[int, Mark]] = []
        while True:
            start = self._raw.find("{{")
            if start == -1:
                # Hold back what could turn out to be the start of a mark, and the space before it.
                kept = "" if final else (re.search(r"\s*\{?$", self._raw) or [""])[0]
                self._put(self._raw[: len(self._raw) - len(kept)])
                self._raw = kept
                break
            if self._in_code(self._raw[:start]):
                end = self._raw.find("}}", start)
                cut = end + 2 if end != -1 else (len(self._raw) if final else start)
                self._put(self._raw[:cut])
                self._raw = self._raw[cut:]
                if end == -1:
                    break
                continue
            end = self._raw.find("}}", start)
            if end == -1:
                if final or len(self._raw) - start > LONGEST_MARK:  # it was never a mark
                    self._put(self._raw[: start + 2])
                    self._raw = self._raw[start + 2 :]
                    continue
                kept = (re.search(r"\s*$", self._raw[:start]) or [""])[0]
                self._put(self._raw[: start - len(kept)])
                self._raw = kept + self._raw[start:].lstrip() if kept else self._raw[start:]
                break
            rest = self._raw[end + 2 :]
            if not rest.strip() and not final:
                break  # what comes next decides whether the words belong to the sentence
            lead = self._raw[:start]
            self._raw = self._mark(lead, self._raw[start + 2 : end], rest, marks)
        return self.text[before:], marks

    def _mark(self, lead: str, body: str, rest: str, marks: list[tuple[int, Mark]]) -> str:
        """Take in one mark and the text before it. Returns what is left to read."""
        mark = understand(body)
        words = mark.targets[0].words if mark else body.strip()
        bare = lead.rstrip()
        gap = lead[len(bare) :]
        if mark is not None and self._belongs(self.text + bare, words, rest):
            self._put(lead + words)
            marks.append((len(self.text), mark))
            return rest
        self._put(bare)
        if mark is not None:
            marks.append((max(1, len(self.text)), mark))
        if (
            rest
            and not rest[0].isspace()
            and rest[0] not in ".,;:!?)…"
            and not rest.startswith("{{")
        ):
            return (gap or " ") + rest
        if rest.startswith("{{"):
            return gap + rest
        return rest

    @staticmethod
    def _belongs(before: str, words: str, rest: str) -> bool:
        """The sentence needs these words: "Press {{Save}} to keep it." reads badly without them."""
        if not words or not before or before.endswith(_ENDS) or before.endswith("\n"):
            return False
        sentence = re.split(r"[.!?\n]\s", before)[-1].lower()
        if _simple(sentence).endswith(_simple(words)):
            return False
        if _HANGING.search(before):
            return True
        gap = rest[: len(rest) - len(rest.lstrip())]
        follows = "" if "\n" in gap else rest.lstrip()[:1]  # a new line is a new thought
        return follows.isalnum() and _simple(words) not in _simple(sentence)

    def _put(self, text: str) -> None:
        self.text += text

    def _in_code(self, ahead: str) -> bool:
        text = self.text + ahead
        if text.count("```") % 2:
            return True
        return bool(text.rsplit("\n", 1)[-1].replace("```", "").count("`") % 2)


def _simple(text: str) -> str:
    return re.sub(r"[^\w]+", "", text.lower())


def strip(text: str) -> str:
    """A whole answer without its marks."""
    reader = Reader()
    reader.feed(text)
    reader.finish()
    return reader.text


@dataclass
class Beat:
    """One sentence, and what it points at."""

    text: str
    start: int  # where it begins in the answer
    end: int
    marks: list[Mark] = field(default_factory=list)
    fixed: tuple[Spot, ...] = ()  # known from the start, when Apras made this beat itself
    _found: tuple[Page | None, tuple[Spot, ...]] | None = None

    def spots(
        self, page: Page | None, scope: Box | None = None, guess: bool = False
    ) -> tuple[Spot, ...]:
        """Where this sentence points on a page. Without a mark, `guess` looks for its words."""
        if self.fixed:
            return self.fixed
        if self._found is not None and self._found[0] is page:
            return self._found[1]
        found = tuple(spot for mark in self.marks if (spot := locate(mark, page, scope)))
        if not found and guess and page is not None:
            match = page.echo(self.text)
            found = (Spot(match.boxes),) if match else ()
        self._found = (page, found)
        return found


def locate(mark: Mark, page: Page | None, scope: Box | None = None) -> Spot | None:
    """Find what a mark means. `scope` is the part of the window that the model was shown."""
    boxes: list[Box] = []
    joins: list[Box] = []
    sure = True
    for group, into in ((mark.targets, boxes), (mark.joins, joins)):
        for target in group:
            found = _one(target, page, scope)
            if found is None:
                continue
            into += found[0]
            sure = sure and found[1]
    if not boxes:
        boxes, joins = joins, []
    return Spot(tuple(boxes), tuple(joins), mark.note, mark.problem, sure) if boxes else None


def _one(
    target: Target, page: Page | None, scope: Box | None
) -> tuple[tuple[Box, ...], bool] | None:
    at = target.at
    if at is not None and scope is not None:
        at = scope.x + at[0] * scope.w, scope.y + at[1] * scope.h
    if target.words and page is not None:
        match = page.find(target.words, at, scope)
        if match is not None:
            return match.boxes, match.sure
    if at is None:
        return None
    wide, tall = ABOUT
    x, y = min(1 - wide, max(0.0, at[0] - wide / 2)), min(1 - tall, max(0.0, at[1] - tall / 2))
    return (Box(x, y, wide, tall),), False


class Story:
    """An answer as sentences, each with the places it points at."""

    def __init__(self) -> None:
        self.beats: list[Beat] = []
        self.done = False
        self._reader = Reader()
        self._sentences = Sentences()
        self._loose: list[tuple[int, Mark]] = []

    @property
    def text(self) -> str:
        return self._reader.text

    @property
    def points(self) -> bool:
        return any(beat.marks or beat.fixed for beat in self.beats)

    def feed(self, piece: str) -> str:
        """Add some of the answer. Returns the part of it that is ready to be shown."""
        clean, marks = self._reader.feed(piece)
        self._add(clean, marks, self._sentences.spans(clean))
        return clean

    def finish(self) -> str:
        clean, marks = self._reader.finish()
        self._add(clean, marks, self._sentences.spans(clean) + self._sentences.last())
        self.done = True
        return clean

    def _add(
        self, clean: str, marks: list[tuple[int, Mark]], spans: list[tuple[str, int, int]]
    ) -> None:
        self._loose += marks
        for spoken, start, end in spans:
            self.beats.append(Beat(spoken, start, end))
        waiting = []
        for at, mark in self._loose:
            beat = next((b for b in self.beats if b.start < at <= b.end), None)
            if beat is None:
                waiting.append((at, mark))
            else:
                beat.marks.append(mark)
                beat._found = None
        self._loose = waiting

    def add(self, text: str, place: Spot | Mark | None) -> None:
        """One more sentence that Apras tells by itself."""
        start = self.beats[-1].end if self.beats else 0
        self.beats.append(
            Beat(
                text,
                start,
                start + len(text) + 1,
                [place] if isinstance(place, Mark) else [],
                (place,) if isinstance(place, Spot) else (),
            )
        )

    def at(self, offset: int) -> int | None:
        """The number of the sentence that holds a place in the text."""
        return next((n for n, b in enumerate(self.beats) if b.start <= offset < b.end), None)


def told(beats: Iterable[tuple[str, Spot | Mark | None]]) -> Story:
    """A story that Apras tells by itself, without a model.

    A `Spot` stays where it is. A `Mark` is looked for again whenever the window changes.
    """
    story = Story()
    for text, place in beats:
        story.add(text, place)
    story.done = True
    return story
