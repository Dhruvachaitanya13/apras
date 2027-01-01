"""Finding words in a window, and comparing two looks at it."""

from __future__ import annotations

import random

import pytest

from apras.features.words import Box, Line, Page, Word, changes, readable, union
from fakes import page

BILL = page(
    "December electricity bill",
    "Energy, 412 kWh | $146.20",
    "Late payment fee | $25.00",
    "Amount due | $214.60",
    "",
    "You can avoid the late fee by turning on automatic",
    "payments. The fee is removed if you ask within",
    "thirty days of the bill date.",
)


def words_at(found: Page, quote: str) -> str:
    match = found.find(quote)
    assert match is not None
    return " ".join(found.within(box) for box in match.boxes)


def test_finds_exact_words_whatever_their_case_and_punctuation() -> None:
    for quote in (
        "Late payment fee",
        "late payment fee.",
        "LATE  PAYMENT FEE",
        "“Late payment fee”",
    ):
        assert words_at(BILL, quote) == "Late payment fee"
        assert BILL.find(quote).sure  # type: ignore[union-attr]


def test_a_quote_can_run_over_several_lines() -> None:
    match = BILL.find("late fee by turning on automatic payments")
    assert match is not None and match.sure and len(match.boxes) == 2
    assert match.boxes[0].x > match.boxes[1].x and match.boxes[0].y < match.boxes[1].y


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ("Late paymemt fee", True),  # a slip of the model, or of the reader
        ("The fee is removed when you ask within thirty days", True),
        ("Early payment discount", False),
        ("Something that is not here at all", False),
        ("", False),
        ("!!!", False),
    ],
)
def test_close_is_good_enough_and_far_is_not(quote: str, found: bool) -> None:
    assert (BILL.find(quote) is not None) is found


def test_the_closest_match_agrees_with_a_plain_edit_distance() -> None:
    """The fast search has to give the same score as the textbook one."""

    def slow(needle: str, hay: str) -> int:
        row = [0] * (len(hay) + 1)
        for i, a in enumerate(needle, start=1):
            before, row[0] = row[0], i
            for j, b in enumerate(hay, start=1):
                before, row[j] = row[j], min(before + (a != b), row[j] + 1, row[j - 1] + 1)
        return min(row)

    rng = random.Random(5)
    stream = BILL._stream
    for _ in range(150):
        start = rng.randrange(len(stream) - 20)
        quote = list(stream[start : start + rng.randrange(8, 20)])
        for _ in range(rng.randrange(4)):
            quote[rng.randrange(len(quote))] = rng.choice("abcdefgh")
        wanted = "".join(quote)
        match = BILL._closest(wanted)
        score = 1 - slow(wanted, stream) / len(wanted)
        assert (match.score if match else 0) == pytest.approx(score if score >= 0.62 else 0)


def test_picks_the_one_that_is_nearest_when_words_repeat() -> None:
    twice = page("Total | $5.00", "Tax | $1.00", "Total | $6.00")
    assert twice.find("Total").boxes[0].y == pytest.approx(0.1)  # type: ignore[union-attr]
    assert twice.find("Total", near=(0.1, 0.25)).boxes[0].y == pytest.approx(0.2)  # type: ignore[union-attr]
    inside = Box(0, 0.18, 1, 0.1)
    assert twice.find("Total", inside=inside).boxes[0].y == pytest.approx(0.2)  # type: ignore[union-attr]
    assert twice.find("Tax", inside=inside) is None


def test_a_short_word_is_not_found_inside_longer_ones() -> None:
    art = page("start here with art", "an artist and an artwork", "more art")
    assert [round(m.boxes[0].y, 2) for m in art.every("art")] == [0.1, 0.2]
    assert len(page("restart").every("art")) == 0


def test_columns_are_read_one_after_the_other() -> None:
    left = "The left column has a sentence | The right column talks about"
    two = page(left, "that goes on below it. | something else altogether.")
    assert two.find("a sentence that goes on below it").sure  # type: ignore[union-attr]
    assert two.find("talks about something else").sure  # type: ignore[union-attr]


def test_a_sentence_without_a_mark_is_matched_by_what_it_repeats() -> None:
    assert words_of(BILL.echo("They added a late payment fee this month.")) == "Late payment fee"
    assert words_of(BILL.echo("In all you owe $214.60 by Friday.")) == "$214.60"
    assert BILL.echo("This looks like a normal month to me.") is None


def words_of(match: object) -> str:
    assert match is not None
    return BILL.within(union(match.boxes))  # type: ignore[attr-defined]


def test_what_changed_names_the_old_and_the_new() -> None:
    now = page(
        "December electricity bill",
        "Energy, 412 kWh | $146.20",
        "Late payment fee | $0.00",
        "Amount due | $189.60",
        "",
        "You can avoid the late fee by turning on automatic",
        "payments. The fee is removed if you ask within",
        "sixty days of the bill date.",
        "",
        "Paid on 4 January",
    )
    found, gone = changes(BILL, now)
    assert {(c.before, c.now) for c in found} == {
        ("$25.00", "$0.00"),
        ("$214.60", "$189.60"),
        ("thirty", "sixty"),
        ("", "Paid on 4 January"),
    }
    assert gone == []
    assert now.label(next(c for c in found if c.now == "$0.00").boxes[0]) == "Late payment fee"


def test_scrolling_is_not_a_change() -> None:
    lines = ("One line of text", "Another line", "The third of them")
    assert changes(page(*lines), page(*lines, at=0.4)) == ([], [])
    found, gone = changes(page(*lines), page(*lines[1:], at=0.1))
    assert found == [] and gone == ["One line of text"]


def test_reads_sentences_and_leaves_labels_out() -> None:
    said = [text for text, _ in readable(BILL)]
    assert said == [
        "You can avoid the late fee by turning on automatic payments.",
        "The fee is removed if you ask within thirty days of the bill date.",
    ]
    assert [len(boxes) for _, boxes in readable(BILL)] == [2, 2]


def test_an_empty_window_is_no_trouble() -> None:
    empty = Page([])
    assert empty.find("anything") is None and empty.every("x") == [] and empty.echo("hello") is None
    assert (
        empty.block(0.5, 0.5) is None
        and readable(empty) == []
        and changes(empty, empty) == ([], [])
    )
    assert len(Page([Line((Word("", Box(0, 0, 0, 0)),))])) == 1


def test_reads_a_real_picture_of_text(qt: object) -> None:
    """The whole way, with a real reader: pixels in, words and their places out."""
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    from apras.desktop import reading
    from apras.desktop.base import Frame

    if not reading.available():
        pytest.skip("needs text recognition")
    image = QImage(900, 400, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    face = QFont("DejaVu Sans")
    face.setPixelSize(17)
    painter.setFont(face)
    painter.drawText(40, 60, "Late payment fee")
    painter.drawText(500, 60, "$25.00")
    painter.drawText(40, 200, "Turn on automatic payments")
    painter.end()
    frame = Frame(900, 400, image.bytesPerLine(), bytes(image.constBits()))
    found = reading.read(frame)
    fee = found.find("late payment fee")
    assert fee is not None and fee.sure
    box = fee.boxes[0]
    assert abs(box.x * 900 - 40) < 6 and abs(box.bottom * 400 - 64) < 8
    amount = found.find("$25.00")
    assert amount is not None and abs(amount.boxes[0].x * 900 - 500) < 6
    assert found.find("late payment fee $25.00") is None or len(found.lines) >= 3


def test_words_of_one_row_that_were_read_apart_are_joined() -> None:
    from apras.desktop.reading import _together

    def piece(said: str, x: float, y: float, w: float) -> Line:
        return Line((Word(said, Box(x, y, w, 0.03)),))

    pieces = [
        piece("7", 0.155, 0.501, 0.01),  # "Line 7", in the wrong order and filed as two lines
        piece("Line", 0.10, 0.50, 0.045),
        piece("8", 0.155, 0.56, 0.01),
        piece("Line", 0.10, 0.56, 0.045),
        piece("$25.00", 0.60, 0.50, 0.06),  # another column stays another column
    ]
    assert sorted(line.text for line in _together(pieces, 1.2)) == ["$25.00", "Line 7", "Line 8"]


@pytest.mark.parametrize("number", [5, 7, 12])
def test_a_lost_letter_does_not_pull_in_the_line_above_or_below(number: int) -> None:
    seen = page(*(f"ine {n}" for n in range(4, 15)))  # the L was hidden by a frame
    found = seen.find(f"Line {number}")
    assert found is not None and not found.sure
    assert [seen.within(box) for box in found.boxes] == [f"ine {number}"]


def test_an_inexact_quote_over_two_lines_keeps_both() -> None:
    seen = page("You can avoid it by turninq on automatic", "payments. The fee is removed.")
    found = seen.find("turning on automatic payments")
    assert found is not None and found.sure and len(found.boxes) == 2
