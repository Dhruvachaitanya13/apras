"""Turn a written reply into sentences worth saying out loud."""

from __future__ import annotations

import re

CODE_NOTE = "I've put the code on screen."
SHORT = (
    14  # shorter pieces are joined to the next one, because clips of a word or two sound clipped
)
_ABBREVIATION = re.compile(
    r"(?:\b(?:mr|mrs|ms|dr|prof|st|vs|etc|e\.g|i\.e|a\.m|p\.m|no|inc|ltd|approx|dept|fig)|\b[A-Z])\.$",
    re.I,
)
_END = re.compile(r"[.!?…]+[\"”’')\]]*(?=\s)|\n+")


def speakable(text: str) -> str:
    """Drop Markdown and anything that is painful to hear read out."""
    text = re.sub(r"```.*?(?:```|\Z)", f" {CODE_NOTE} ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+\.)\s+", "", text, flags=re.M)
    text = re.sub(r"[*_`~|>#]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


class Sentences:
    """Collects streamed text and hands back each sentence as soon as it is complete."""

    def __init__(self) -> None:
        self._text = ""
        self._at = 0  # how much of the reply came before what is held here

    def feed(self, text: str) -> list[str]:
        return [spoken for spoken, _, _ in self.spans(text)]

    def flush(self) -> list[str]:
        return [spoken for spoken, _, _ in self.last()]

    def spans(self, text: str) -> list[tuple[str, int, int]]:
        """Finished sentences, each with where it starts and ends in the whole reply."""
        self._text += text
        return self._take(final=False)

    def last(self) -> list[tuple[str, int, int]]:
        """Whatever is left, finished or not."""
        return self._take(final=True)

    def _take(self, final: bool) -> list[tuple[str, int, int]]:
        ready: list[tuple[int, int]] = []
        start = 0
        while True:
            # A code block is one unit: wait for its end, then say that it is on screen.
            fence = self._text.find("```", start)
            match = _END.search(self._text, start)
            while match is not None and self._joins(match, start):
                match = _END.search(self._text, match.end())
            if fence != -1 and (match is None or fence < match.start()):
                close = self._text.find("```", fence + 3)
                if close == -1:
                    break
                cut = close + 3
            elif match is None:
                break
            else:
                cut = match.end()
            ready.append((start, cut))
            start = cut
        if final:
            ready.append((start, len(self._text)))
            start = len(self._text)
        found = [
            (spoken, self._at + a, self._at + b)
            for a, b in ready
            if (spoken := speakable(self._text[a:b]))
        ]
        self._text = self._text[start:]
        self._at += start
        return found

    def _joins(self, match: re.Match[str], start: int) -> bool:
        """This is not the end of a sentence, or the sentence is too short to stand alone."""
        if match.group().startswith("\n"):
            return False
        sofar = self._text[start : match.start() + 1]
        return bool(_ABBREVIATION.search(sofar)) or len(sofar.strip()) < SHORT
