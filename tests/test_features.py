"""The parts that need neither an interface nor a model."""

from __future__ import annotations

import math
import random
from datetime import datetime
from typing import Any

import numpy as np
import pytest

from apras.features import chart, colour, shortcuts, timers
from apras.features.board import LAYOUTS, Board, BoardError, Stroke
from apras.features.calc import CalcError, calculate


@pytest.mark.parametrize(
    ("sum_", "answer"),
    [
        ("0.1 + 0.2", "0.3"),
        ("(1,240.50 + 99) * 8%", "107.16"),
        ("20% of 50", "10"),
        ("10 % 3", "1"),
        ("$1,200 / 4", "300"),
        ("2^10", "1024"),
        ("round(2.345, 2)", "2.35"),
        ("avg(3, 4, 8)", "5"),
        ("sum([12.99, 4.50, 3])", "20.49"),
        ("median(9, 1, 4, 6)", "5"),
        ("-3 × (2 − 5) =", "9"),
        ("sqrt(144)", "12"),
    ],
)
def test_sums_are_exact(sum_: str, answer: str) -> None:
    assert calculate(sum_) == answer


@pytest.mark.parametrize(
    "bad",
    [
        "1/0",
        "",
        "9**9**9",
        "__import__('os')",
        "a + 1",
        "(1).real",
        "[x for x in (1,)]",
        "1" * 3000,
    ],
)
def test_anything_but_a_sum_is_refused(bad: str) -> None:
    with pytest.raises(CalcError):
        calculate(bad)


def _measure(text: str, kind: str) -> tuple[float, float]:
    return max(80.0, 8.0 * len(text) + 36), 48.0


def _overlaps(board: Board) -> int:
    items = list(board.items.values())
    return sum(
        abs(a.x - b.x) < (a.width + b.width) / 2 - 0.5
        and abs(a.y - b.y) < (a.height + b.height) / 2 - 0.5
        for index, a in enumerate(items)
        for b in items[index + 1 :]
    )


@pytest.mark.parametrize("layout", LAYOUTS)
def test_nothing_on_the_board_ever_overlaps(layout: str) -> None:
    for seed in range(60):
        pick = random.Random(seed)
        count = pick.randint(1, 26)
        items = [{"id": str(i), "text": "x" * pick.randint(2, 22)} for i in range(count)]
        links = [
            {"from": str(pick.randrange(count)), "to": str(pick.randrange(count))}
            for _ in range(pick.randint(0, count + 8))
        ]
        board = Board()
        board.draw({"items": items, "links": links, "layout": layout}, _measure)
        assert _overlaps(board) == 0, seed


def test_a_flow_chart_runs_one_way_with_its_main_path_in_a_line() -> None:
    board = Board()
    board.draw(
        {
            "layout": "down",
            "items": [{"id": n, "text": n} for n in ("start", "test", "ok", "ship", "fix")],
            "links": [
                {"from": "start", "to": "test"},
                {"from": "test", "to": "ok"},
                {"from": "ok", "to": "ship"},
                {"from": "ok", "to": "fix"},
                {"from": "fix", "to": "test"},
            ],
        },
        _measure,
    )
    path = [board.items[name] for name in ("start", "test", "ok", "ship")]
    assert [i.y for i in path] == sorted(i.y for i in path)
    assert len({round(i.x) for i in path}) == 1, "the first link from each step leads straight on"
    assert board.items["fix"].y > board.items["ok"].y, "a loop does not turn the chart round"


def test_drawing_again_changes_items_and_leaves_hand_made_places_alone() -> None:
    board = Board()
    board.draw({"items": [{"id": "a", "text": "Old"}, {"id": "b", "text": "B"}]}, _measure)
    board.items["a"].x, board.touched = 900.0, True
    board.draw({"items": [{"id": "a", "text": "New"}, {"id": "c", "text": "C"}]}, _measure)
    assert (board.items["a"].text, board.items["a"].x) == ("New", 900.0)
    assert board.items["c"].x > 900 and _overlaps(board) == 0
    board.draw({"items": [], "remove": ["b"]}, _measure)
    assert set(board.items) == {"a", "c"}


def test_a_step_can_go_in_between_and_a_circled_item_keeps_its_circle() -> None:
    board = Board()
    names = [{"id": n, "text": n} for n in ("build", "live")]
    board.draw({"items": names, "links": [{"from": "build", "to": "live"}]}, _measure)
    before = board.items["live"].x, board.items["live"].y
    ring = [(before[0] + 60 * math.cos(a), before[1] + 36 * math.sin(a)) for a in range(7)]
    board.strokes.append(Stroke(list(ring)))
    board.draw(
        {
            "items": [{"id": "check", "text": "check"}],
            "unlink": [{"from": "build", "to": "live"}],
            "links": [{"from": "build", "to": "check"}, {"from": "check", "to": "live"}],
        },
        _measure,
    )
    assert [(k.start, k.end) for k in board.links] == [("build", "check"), ("check", "live")]
    build, check, live = (board.items[n] for n in ("build", "check", "live"))
    assert build.y < check.y < live.y
    dx, dy = live.x - before[0], live.y - before[1]
    assert dy > 0
    assert board.strokes[0].points == [(x + dx, y + dy) for x, y in ring]


def test_a_link_to_nowhere_is_explained() -> None:
    with pytest.raises(BoardError, match="ghost"):
        Board().draw(
            {"items": [{"id": "a", "text": "A"}], "links": [{"from": "a", "to": "ghost"}]}, _measure
        )


def test_reading_colours_finds_the_text_and_what_is_behind_it() -> None:
    page: Any = np.full((400, 600, 3), (244, 246, 246), np.uint8)
    page[195:205, 280:320:4] = (138, 155, 160)  # thin strokes on a pale ground
    page[195:205, 281:321:4] = (190, 200, 203)  # and their soft edges
    reading = colour.read_spot(page, 0.5, 0.5)
    assert (reading.text, reading.background) == ("#8A9BA0", "#F4F6F6")
    found = reading.as_dict()
    assert found["contrast"] == pytest.approx(2.62, abs=0.05)
    assert found["normal_text"] == found["large_text"] == "fail"
    better = [int(found["passes_instead"][i : i + 2], 16) for i in (1, 3, 5)]
    assert 4.5 <= colour.contrast(better, (244, 246, 246)) < 4.8


def test_contrast_matches_the_wcag_definition() -> None:
    assert colour.contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21)
    assert colour.contrast((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.01)


NOW = datetime(2026, 12, 31, 11, 30)


@pytest.mark.parametrize(
    ("said", "seconds", "label"),
    [
        ("10m tea", 600, "tea"),
        ("1h30", 5400, ""),
        ("90s", 90, ""),
        ("25", 1500, ""),
        ("1h 5m for laundry", 3900, "laundry"),
        ("at 15:00 call mum", 12600, "call mum"),
        ("3pm standup", 12600, "standup"),
        ("at 9:00", 77400, ""),
    ],
)
def test_times_are_understood(said: str, seconds: float, label: str) -> None:
    assert timers.understand(said, NOW) == (seconds, label)


@pytest.mark.parametrize("said", ["soon", "", "30h", "at 27:00", "0s"])
def test_times_that_make_no_sense_are_explained(said: str) -> None:
    with pytest.raises(timers.TimerError):
        timers.understand(said, NOW)


def test_axis_steps_are_round_and_bars_start_at_zero() -> None:
    assert chart.ticks([3, 8, 12], bars=True) == [0, 5, 10, 15]
    assert chart.ticks([98, 101, 103], bars=False)[0] > 90
    assert chart.ticks([-5, 20], bars=True)[0] <= -5
    assert len(chart.ticks([0, 0], bars=True)) > 1


def test_numbers_read_the_way_people_write_them() -> None:
    assert chart.show(12650, "$") == "$12.7K"
    assert chart.show(-1200, "$") == "-$1,200"
    assert chart.show(3_200_000) == "3.2M"
    assert chart.show(12.5, "%") == "12.5%"
    assert chart.show(42, "km") == "42 km"


def test_a_chart_with_gaps_is_refused() -> None:
    rows = {"kind": "bar", "labels": ["a", "b"], "series": [{"values": [1]}]}
    with pytest.raises(chart.ChartError):
        chart.parse(rows)
    with pytest.raises(chart.ChartError):
        chart.parse({**rows, "series": [{"values": [1, float("nan")]}]})


def test_slash_commands() -> None:
    own = shortcuts.clean(
        {"Formal!": "Rewrite this more formally: {}", "board": "taken", "": "x", "bad": 3}
    )
    assert own == {"formal": "Rewrite this more formally: {}"}
    offered = [s.name for s in shortcuts.matching("/c", own)]
    assert {"connect", "changed", "cover", "chart", "checklist", "calc"} <= set(offered)
    assert all(name.startswith("c") for name in offered[:6])
    assert shortcuts.matching("/chart ", own) == [] and shortcuts.matching("hi /c", own) == []

    def prompt(text: str) -> str:
        command = shortcuts.parse(text, own)
        assert command is not None
        return command.prompt

    assert prompt("/formal see you at 5") == "Rewrite this more formally: see you at 5"
    assert prompt("/chart") == "Make a chart of the numbers in this window."
    for here in ("/timer 10m", "/find fee", "/read", "/changed", "/this", "/keep"):
        assert prompt(here) == "", "runs here, without asking anyone"
    lens = shortcuts.parse("/translate German", own)
    assert lens is not None and lens.shortcut.lens == "translate"
    assert shortcuts.parse("/nonsense", own) is None
    assert shortcuts.parse("/usr/bin is what?", own) is None


def test_saying_dictation_starts_and_stops_it() -> None:
    assert shortcuts.wants_dictation("Start dictation.")
    assert shortcuts.wants_dictation("take dictation")
    assert not shortcuts.wants_dictation("what is dictation?")
    assert shortcuts.ends_dictation("Stop dictating.")
    assert not shortcuts.ends_dictation("Please stop dictating to me what to do")


def test_the_chime_is_short_and_not_clipped() -> None:
    sound = timers.chime()
    assert 2 < len(sound) / 24_000 < 5 and 5_000 < int(np.abs(sound).max()) < 16_000
