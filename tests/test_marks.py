"""Taking marks out of an answer while it streams in."""

from __future__ import annotations

import random

import pytest

from apras.features.marks import Reader, Story, locate, strip, understand
from apras.features.words import Box
from fakes import page

ANSWERS = [
    (
        "Your bill rose because of a late fee. {{Late payment fee}} You owe $214.60. {{$214.60}}",
        "Your bill rose because of a late fee. You owe $214.60.",
    ),
    ("Your bill rose.{{Late payment fee}}Next one.", "Your bill rose. Next one."),
    (
        "The late payment fee {{Late payment fee}} of $25 is new.",
        "The late payment fee of $25 is new.",
    ),
    # The sentence would fall apart without these words, so they stay.
    ("Press {{Save}} to keep it.", "Press Save to keep it."),
    ("Click on the {{Save}}.", "Click on the Save."),
    ("The {{Late payment fee}} is new.", "The Late payment fee is new."),
    ("Due in 14 days {{Zahlbar in 14 Tagen}}\nThank you {{Danke}}", "Due in 14 days\nThank you"),
    ("- One item {{Energy}}\n- Two {{!recieve :: receive}}", "- One item\n- Two"),
    # Code that uses the same braces is code.
    ("Write `{{ user.name }}` there. {{Name}}", "Write `{{ user.name }}` there."),
    ("```\n{{ x }}\n```\nThat is all of it. {{x}}", "```\n{{ x }}\n```\nThat is all of it."),
    ("An open {{ brace that never closes", "An open {{ brace that never closes"),
    ("Nothing here.", "Nothing here."),
    ("{{Amount due}}", ""),
    ("Empty {{}} braces.", "Empty braces."),
]


@pytest.mark.parametrize(("answer", "clean"), ANSWERS)
def test_marks_never_show_however_the_text_is_cut(answer: str, clean: str) -> None:
    whole = Reader()
    _, first = whole.feed(answer)
    _, last = whole.finish()
    assert whole.text == clean == strip(answer)
    rng = random.Random(answer)
    for _ in range(40):
        reader, given, marks, at = Reader(), "", [], 0
        while at < len(answer):
            size = rng.randint(1, 7)
            text, found = reader.feed(answer[at : at + size])
            assert "}}" not in text or "`" in clean
            given, marks, at = given + text, marks + found, at + size
        text, found = reader.finish()
        assert (given + text, marks + found) == (clean, first + last)


def test_understands_every_kind_of_mark() -> None:
    joined = understand("$146.20 | $43.40 -> $189.60")
    assert joined is not None
    assert [t.words for t in joined.targets] == ["$146.20", "$43.40"]
    assert [t.words for t in joined.joins] == ["$189.60"]
    wrong = understand("!recieve :: receive")
    assert wrong is not None and wrong.problem and wrong.note == "receive"
    there = understand("Total @610, 420")
    assert there is not None and there.targets[0].words == "Total"
    assert there.targets[0].at == pytest.approx((0.6106, 0.4204), abs=1e-3)
    place = understand("@512,340")
    assert place is not None and not place.targets[0].words
    code = understand("ptr->next")
    assert code is not None and code.targets[0].words == "ptr->next" and not code.joins
    assert understand("  ") is None and understand("!") is None


def test_says_so_when_a_place_is_only_a_guess() -> None:
    text = page("Late payment fee | $25.00", "Amount due | $214.60")
    exact = locate(understand("Late payment fee"), text)  # type: ignore[arg-type]
    assert exact is not None and exact.sure
    roughly = locate(understand("the red icon @800,300"), text)  # type: ignore[arg-type]
    assert roughly is not None and not roughly.sure
    assert roughly.boxes[0].holds(0.8, 0.3)
    assert locate(understand("not on this page"), text) is None  # type: ignore[arg-type]
    assert locate(understand("Late payment fee"), None) is None  # type: ignore[arg-type]
    # Places in a part that was circled are places in that part.
    part = Box(0.5, 0.5, 0.4, 0.2)
    inside = locate(understand("@500,500"), None, part)  # type: ignore[arg-type]
    assert inside is not None and inside.boxes[0].holds(0.7, 0.6)


def test_each_sentence_gets_the_marks_that_follow_it() -> None:
    story = Story()
    answer = (
        "It is due on Friday. {{Due: Friday}} Two lines matter here. {{one}} {{two}} "
        "Nothing to see in this one. The end of it. {{three}}"
    )
    for letter in answer:
        story.feed(letter)
    story.finish()
    marks = [[t.words for m in b.marks for t in m.targets] for b in story.beats]
    assert marks == [["Due: Friday"], ["one", "two"], [], ["three"]]
    for number, beat in enumerate(story.beats):
        assert story.at(beat.start) == number
        assert story.text[beat.start : beat.end].strip() == beat.text
