"""The focus lens inside the running app: what it shows, when, and what leaves the computer."""

from __future__ import annotations

import base64
import json
import threading
import time
from typing import Any

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from apras.desktop.base import DesktopError, Frame
from apras.features.words import Box
from conftest import wait_for
from fake_gemini import FakeGemini, Fault, call, text
from fakes import StillDesktop, page, window
from test_ui import answer_with, app, settle, talking  # noqa: F401

LINES = (
    "December electricity bill",
    "Energy, 412 kWh | $146.20",
    "Late payment fee | $25.00",
    "Amount due | $171.20",
    "",
    "You can avoid the late fee by turning on automatic",
    "payments. The fee is removed if you ask within",
    "thirty days of the bill date.",
)
ANSWER = (
    "Your bill is higher than usual. {{Amount due}} "
    "The reason is a late payment fee. {{Late payment fee}} "
    "Automatic payments prevent it. {{turning on automatic payments}}"
)


@pytest.fixture
def lens(qt: Any, app: Any, monkeypatch: Any) -> Any:  # noqa: F811
    """The app in front of a bill. What can be read there is up to the test."""
    desktop = StillDesktop(window("Bills"))
    app.keys = {"google": ("k", "this session")}
    app.desktop = app.explain.desktop = app.desk.desktop = desktop
    app.now = page(*LINES)
    app.reads = 0

    def read(frame: Frame) -> Any:
        app.reads += 1
        return app.now

    monkeypatch.setattr("apras.app.read_text", read)
    app.explain.read = read
    monkeypatch.setattr("apras.desktop.reading.available", lambda: True)
    app.new_conversation()
    return app


def lit(app: Any) -> list[str]:  # noqa: F811
    """The words that are lit now."""
    return [app.now.within(box) for box in app.explain.focus.scene.boxes]


def notices(app: Any) -> str:  # noqa: F811
    from apras.ui.conversation import ActionLine

    return "\n".join(
        line._label.text() for line in app.panel.conversation.widget().findChildren(ActionLine)
    )


def shown(app: Any) -> bool:  # noqa: F811
    return bool(app.explain.now is not None and app.explain.now.at >= 0)


def ask(qt: Any, app: Any, question: str, *script: Any) -> list[dict[str, Any]]:  # noqa: F811
    """Ask, wait for the end of the answer, and return the requests that were sent."""
    with FakeGemini(list(script)) as server:
        answer_with(app, server)
        app.ask(question)
        assert wait_for(qt, lambda: not app.busy, 10)
        settle(qt, 0.1)
        return server.requests


# Explaining


def test_an_explanation_goes_from_place_to_place(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    explain, seen = lens.explain, []
    for _ in range(3):
        seen.append((explain.caption.text, lit(lens)))
        explain.step(1)
    assert seen == [
        ("Your bill is higher than usual.", ["Amount due"]),
        ("The reason is a late payment fee.", ["Late payment fee"]),
        ("Automatic payments prevent it.", ["turning on automatic", "payments."]),
    ]
    explain.close_lens()
    assert not explain.focus.isVisible() or explain.focus.scene.dark == 0
    assert not explain.caption.isVisible()


def test_marks_are_never_shown_said_or_kept(qt: Any, talking: Any, lens: Any) -> None:  # noqa: F811
    first = ask(qt, lens, "explain this bill", text(ANSWER))
    assert "double braces" in json.dumps(first[0]["system_instruction"])
    answer = lens.panel.conversation._reply.answer
    assert "{{" not in answer.text and answer.text.startswith("Your bill is higher than usual. The")
    assert wait_for(qt, lambda: len(talking.engine.asked) == 3, 5)
    assert not any("{" in said for said in talking.engine.asked)
    second = ask(qt, lens, "and why?", text("Because it was late."))
    assert "{{" not in json.dumps(second[0]["input"])


def test_a_plain_question_leaves_the_window_alone(qt: Any, lens: Any) -> None:
    ask(qt, lens, "what does this page say?", text(ANSWER))
    settle(qt)
    assert not lens.explain.open
    assert sorted(lens.panel.conversation._reply.answer._ranges) == [0, 1, 2]


def test_a_sentence_of_an_answer_shows_where_it_came_from(qt: Any, lens: Any) -> None:
    ask(qt, lens, "what does this page say?", text(ANSWER))
    answer = lens.panel.conversation._reply.answer
    answer.looked_up.emit(1)
    assert wait_for(qt, lambda: lit(lens) == ["Late payment fee"], 3)
    assert not lens.explain.caption.isVisible()  # the words are in the answer already
    assert answer.extraSelections()
    answer.looked_up.emit(1)  # the same one again puts it away
    assert not lens.explain.open and not answer.extraSelections()
    lens.desktop.active = window("Mail", 11, 5)
    answer.looked_up.emit(1)
    settle(qt)
    assert not lens.explain.open and "That was in Bills" in notices(lens)


def test_the_light_follows_words_that_move_and_says_when_they_are_gone(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    explain = lens.explain
    explain.toggle()  # hold it on the first sentence
    before = explain.focus.scene.boxes[0]
    lens.now, lens.desktop.look = page(*LINES, at=0.4), 1
    assert wait_for(
        qt, lambda: explain.focus.scene.boxes and explain.focus.scene.boxes[0] != before
    )
    assert lit(lens) == ["Amount due"]
    lens.now, lens.desktop.look = page("Something else"), 2
    assert wait_for(qt, lambda: explain.caption._hint.startswith("This is out of view"), 4)
    assert explain.focus.scene.dark == 0  # nothing is lit, so nothing may be dark
    lens.now, lens.desktop.look = page(*LINES), 3
    assert wait_for(qt, lambda: lit(lens) == ["Amount due"], 4)


def test_moving_the_window_moves_the_light(qt: Any, lens: Any) -> None:
    from dataclasses import replace

    from apras.desktop.base import Rect

    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    reads = lens.reads
    lens.desktop.active = replace(lens.desktop.active, bounds=Rect(140, 90, 1000, 500))
    assert wait_for(qt, lambda: lens.explain.focus.geometry().x() == 140, 3)
    assert lens.reads == reads  # the same picture is not read again


def test_switching_apps_hides_it_and_coming_back_brings_it_back(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    bill = lens.desktop.active
    lens.desktop.active = window("Mail", 11, 5)
    captures = len([entry for entry in lens.desktop.did("capture") if entry[1] == "Mail"])
    assert wait_for(qt, lambda: not lens.explain.caption.isVisible(), 3)
    assert lens.explain.focus.scene.dark == 0
    settle(qt, 0.6)
    assert captures == len([e for e in lens.desktop.did("capture") if e[1] == "Mail"]) == 0
    lens.desktop.active = bill
    assert wait_for(qt, lambda: lens.explain.caption.isVisible() and bool(lit(lens)), 3)


def test_the_lens_and_the_voice_keep_step(qt: Any, talking: Any, lens: Any) -> None:  # noqa: F811
    order: list[Any] = []
    lens.speaker.saying.connect(lambda at: order.append(("said", at)))
    lens.explain.lit.connect(lambda story, n: order.append(("lit", n)))
    with FakeGemini([text(ANSWER)]) as server:
        answer_with(lens, server)
        lens.ask("explain this bill")
        assert wait_for(qt, lambda: ("lit", 2) in order, 8)
    starts = [beat.start for beat in lens.explain.answer.story.beats]
    for number in (1, 2):
        said, moved = order.index(("said", starts[number])), order.index(("lit", number))
        assert abs(said - moved) == 1  # one signal, two listeners
    assert [n for kind, n in order if kind == "lit" and n >= 0] == [0, 1, 2]


def test_stepping_back_says_that_sentence_again(qt: Any, talking: Any, lens: Any) -> None:  # noqa: F811
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens) and lens.explain.now.at == 2, 5)
    talking.engine.asked.clear()
    lens.explain.step(-1)
    assert lit(lens) == ["Late payment fee"]
    assert wait_for(qt, lambda: len(talking.engine.asked) == 2, 3)
    assert talking.engine.asked[0] == "The reason is a late payment fee."
    lens.explain.close_lens()
    assert not lens.speaker.busy


def test_without_text_recognition_places_are_shown_as_guesses(
    qt: Any, lens: Any, monkeypatch: Any
) -> None:
    lens.now = None
    ask(qt, lens, "explain this bill", text("The total is here. {{Amount due @700,300}}"))
    assert wait_for(qt, lambda: shown(lens), 3)
    assert not lens.explain.focus.scene.places[0].sure
    assert "not sure" in lens.explain.caption._hint


def test_a_failed_request_leaves_nothing_on_the_screen(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", *[Fault(400, "bad")] * 8)
    assert not lens.explain.open and lens.explain.answer is None
    lens.explain.close_lens()


def test_stopping_closes_the_lens(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    lens.stop()
    assert not lens.explain.open


def test_keys_step_and_close_from_the_panel(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens), 3)
    box = lens.panel.composer
    QTest.keyClick(box, Qt.Key.Key_Right)
    assert lens.explain.now.at == 1
    QTest.keyClick(box, Qt.Key.Key_Left)
    assert lens.explain.now.at == 0
    QTest.keyClick(box, Qt.Key.Key_Escape)
    assert not lens.explain.open and lens.panel.expanded
    QTest.keyClick(box, Qt.Key.Key_Escape)
    settle(qt)
    assert not lens.panel.expanded


# Marks that stay


def test_what_matters_is_gathered_at_the_end(qt: Any, lens: Any) -> None:
    answer = (
        "Pay on time from now on. {{Late payment fee :: saves $25}} "
        "You can still ask for it back. {{thirty days :: deadline}}"
    )
    ask(qt, lens, "/important", text(answer))
    assert wait_for(qt, lambda: shown(lens), 3)
    for _ in range(4):
        lens.explain.step(1)  # past the end, where there is nowhere further to go
    places = lens.explain.focus.scene.places
    assert [(p.number, p.note) for p in places] == [(1, "saves $25"), (2, "deadline")]
    assert lens.explain.caption.text == "2 places"
    settle(qt, 0.3)
    assert lens.explain.open  # and it stays until it is closed


def test_problems_and_drafts_are_marked_as_such(qt: Any, lens: Any) -> None:
    for question in ("find the problems here", "check my message before I send it"):
        sent = ask(qt, lens, question, text("That is misspelled. {{!automatic :: automated}}"))
        assert "exclamation" in json.dumps(sent[0]["system_instruction"])
        assert wait_for(qt, lambda: shown(lens), 3)
        assert lens.explain.focus.scene.places[0].problem
        lens.explain.close_lens()


def test_connected_things_get_a_line(qt: Any, lens: Any) -> None:
    answer = text("The two add up to the total. {{$146.20 | $25.00 -> $171.20}}")
    ask(qt, lens, "how do these numbers connect here?", answer)
    assert wait_for(qt, lambda: shown(lens), 3)
    scene = lens.explain.focus.scene
    assert [lens.now.within(b) for b in scene.joins] == ["$171.20"]
    assert [lens.now.within(p.boxes[0]) for p in scene.places] == ["$146.20"] or len(
        scene.boxes
    ) == 3


# Translating and quizzing in place


def test_translations_are_laid_beside_the_words(qt: Any, talking: Any, lens: Any) -> None:  # noqa: F811
    answer = (
        "Stromrechnung für Dezember {{December electricity bill}}\nOffener Betrag {{Amount due}}"
    )
    ask(qt, lens, "/translate German", text(answer))
    assert wait_for(qt, lambda: lens.explain.open, 3)
    cards = {lens.now.within(p.boxes[0]): p.card for p in lens.explain.focus.scene.places}
    assert cards == {
        "December electricity bill": "Stromrechnung für Dezember",
        "Amount due": "Offener Betrag",
    }
    assert talking.engine.asked == []  # nobody wants a page of translations read out
    caption = lens.explain.caption
    caption.choice_keys[0].click()
    assert not lens.explain.focus.scene.places
    caption.choice_keys[0].click()
    assert len(lens.explain.focus.scene.places) == 2


def test_a_quiz_keeps_its_answers_covered(qt: Any, lens: Any) -> None:
    answer = (
        "How much is the late fee? {{$25.00}}\nWhat is owed? {{$171.20}}\nHow long? {{thirty days}}"
    )
    ask(qt, lens, "quiz me here", text(answer))
    explain, caption = lens.explain, lens.explain.caption
    assert wait_for(qt, lambda: explain.open and explain.caption._count == "1 of 3", 3)
    said = lens.panel.conversation._reply.answer.text
    assert "How much is the late fee?" in said and "$25" not in said and "171" not in said
    assert explain.focus.scene.places[0].covered and len(explain.focus.scene.veils) == 2

    def press(words: str) -> None:
        next(k for k in caption.choice_keys if k.text() == words and not k.isHidden()).click()

    for knew in ("I knew it", "Not yet", "I knew it"):
        press("Show answer")
        assert not explain.focus.scene.places[0].covered
        press(knew)
    assert caption.text == "You knew 2 of 3." and lit(lens) == ["$171.20"]
    press("Try those again")
    assert caption.text == "What is owed?" and explain.focus.scene.places[0].covered
    press("Show answer")
    press("I knew it")
    assert caption.text == "You knew all 1."
    press("Done")
    assert not explain.open


# Without a model


@pytest.fixture
def offline(lens: Any, monkeypatch: Any) -> Any:
    def refuse() -> None:
        raise AssertionError("This must not ask a model")

    monkeypatch.setattr(lens, "_models", refuse)
    return lens


def test_finds_words_by_itself(qt: Any, offline: Any) -> None:
    offline.ask('find "fee" here')
    assert wait_for(qt, lambda: offline.explain.open, 3)
    assert lit(offline) == ["fee", "fee", "fee"] and offline.explain.caption.text == "3 places"
    offline.explain.step(1)
    assert lit(offline) == ["fee"] and offline.explain.caption.text == "Late payment fee"
    offline.now, offline.desktop.look = page("No more of it"), 1
    assert wait_for(qt, lambda: offline.explain.focus.scene.dark == 0, 4)
    offline.now, offline.desktop.look = page("Here is a fee again"), 2
    assert wait_for(qt, lambda: lit(offline) == ["fee"], 4)
    offline.explain.close_lens()
    offline.ask("/find pumpkin")
    assert wait_for(qt, lambda: "“pumpkin” is not in the part" in notices(offline), 3)


def test_shows_what_changed_since_a_window_was_kept(qt: Any, offline: Any) -> None:
    offline.ask("/changed")
    assert wait_for(qt, lambda: "nothing to compare with yet" in notices(offline), 3)
    offline.shelf.clear()
    offline.explain._recent.clear()
    offline.ask("/keep")
    assert wait_for(qt, lambda: offline.shelf.latest(offline.desktop.active) is not None, 3)
    offline.now = page(*[line.replace("$171.20", "$0.00") for line in LINES])
    offline.desktop.look = 1
    offline.ask("what changed?")
    assert wait_for(qt, lambda: offline.explain.open, 3)
    assert offline.explain.caption.text == "Amount due: “$171.20” is now “$0.00”."
    assert lit(offline) == ["$0.00"]


def test_reads_aloud_and_goes_on_after_scrolling(qt: Any, talking: Any, offline: Any) -> None:  # noqa: F811
    offline.ask("read this to me")
    asked = talking.engine.asked
    assert wait_for(qt, lambda: len(asked) == 2 and not offline.speaker.busy, 5)
    assert asked[0].startswith("You can avoid the late fee by turning")
    assert wait_for(qt, lambda: "Scroll down" in offline.explain.caption._hint, 3)
    more = ("This sentence has just come into view, and nobody has read it out.",)
    offline.now, offline.desktop.look = page(*LINES[-3:], *more), 1
    assert wait_for(qt, lambda: len(asked) == 3, 4)
    assert asked[2] == more[0]


# A part of the window


def test_only_the_circled_part_is_sent(qt: Any, lens: Any) -> None:
    lens.pick()
    picker = lens.explain.picker
    assert picker.isVisible() and wait_for(qt, lambda: picker.page is not None, 3)
    wide, tall = picker.width(), picker.height()
    corners = [(0.04, 0.19), (0.3, 0.19), (0.3, 0.24), (0.04, 0.24), (0.04, 0.2)]
    picker.picked.emit(picker.choose([QPointF(x * wide, y * tall) for x, y in corners]))
    picker.hide()
    assert lens.panel.look_chip.text() == "This part" and lens.explain.part is not None
    box = lens.explain.part.box
    with FakeGemini([text("That is a fee. {{Late payment fee}}")]) as server:
        answer_with(lens, server)
        lens.panel.composer.submit()  # Enter alone asks what it is
        assert wait_for(qt, lambda: not lens.busy, 8)
    (sent,) = server.requests
    content = sent["input"][-1]["content"]
    assert [part["text"] for part in content if part["type"] == "text"] == ["What is this?"]
    (picture,) = [part for part in content if part["type"] == "image"]
    image = QImage.fromData(base64.b64decode(picture["data"]))
    assert image.width() == round(box.w * 100) and image.height() == max(8, round(box.h * 50))
    assert "only that part was sent" in json.dumps(sent["system_instruction"])
    assert wait_for(qt, lambda: lit(lens) == ["Late payment fee"], 3)
    lens.panel.look_chip.click()
    assert lens.explain.part is None and lens.panel.look_chip.text() == "Bills"
    assert lens.settings.look_first  # clicking the chip did not switch that off


def test_a_circle_takes_in_whole_words_and_a_click_takes_the_paragraph(lens: Any) -> None:
    picker = lens.explain.picker
    picker.resize(1000, 500)
    picker.page = lens.now
    line = lens.now.lines[1]  # "Energy, 412 kWh"
    middle = line.box.centre[1] * 500
    start = line.words[0].box.x * 1000
    box = picker.choose([QPointF(start + 20, middle - 12), QPointF(start + 60, middle + 12)])
    assert box.x <= line.words[0].box.x
    paragraph = picker.choose([QPointF(100, lens.now.lines[-2].box.centre[1] * 500)])
    assert "You can avoid" in lens.now.within(paragraph)
    assert "thirty days" in lens.now.within(paragraph)
    empty = picker.choose([QPointF(900, 450)])
    assert 0 < empty.w <= 0.16


def test_the_part_is_forgotten_with_its_window(qt: Any, lens: Any) -> None:
    lens.explain.set_part(
        lens.desktop.active, lens.desktop.capture(lens.desktop.active), Box(0, 0, 0.5, 0.5)
    )
    lens.explain.close_lens()
    assert lens.explain.part is not None
    lens.desktop.active = window("Mail", 11, 5)
    lens._refresh_front()
    assert lens.explain.part is None and lens.panel.look_chip.text() == "Mail"


def test_saying_this_means_what_the_mouse_is_on(qt: Any, lens: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(lens, "_mouse_is_free", lambda: True)
    lens.desktop.position = (600.0, 300.0)  # the middle of the window
    for by_voice, told in ((True, True), (False, False)):
        lens._by_voice = by_voice
        (sent,) = ask(qt, lens, "what is this?", text("A fee. {{Late payment fee}}"))
        words = json.dumps(sent["input"][-1]["content"], ensure_ascii=False)
        assert ("mouse is at 500,500" in words) is told
        lens.explain.close_lens()
    lens._by_voice = True  # "click this" is something to do, and not a question
    (sent,) = ask(qt, lens, "click this", text("Done."))
    tools = json.dumps(sent["tools"])
    assert "computer_use" in tools or '"click"' in tools
    (sent,) = ask(qt, lens, "what is under my mouse?", text("A fee."))
    assert "mouse is at 500,500" in json.dumps(sent["input"][-1]["content"])


# Walking the user through something


def test_a_guide_waits_for_each_step(qt: Any, lens: Any) -> None:
    script = [
        call("guide_step", {"say": "Click the amount.", "do": "click", "words": "Amount due"}),
        call(
            "guide_step",
            {"say": "Look at the fee.", "do": "look", "words": "Late payment fee"},
            "c2",
        ),
        text("That is all."),
    ]
    explain = lens.explain
    with FakeGemini(script) as server:
        answer_with(lens, server)
        lens.ask("walk me through paying this")
        assert wait_for(qt, lambda: explain.guiding, 8)
        assert lens.panel.status.text() == "Your turn" and lit(lens) == ["Amount due"]
        bounds = lens.desktop.active.bounds
        settle(qt, 0.4)
        lens.desktop.position = (bounds.x + 900, bounds.y + 400)
        lens.desktop.pressed += 1  # somewhere else
        settle(qt, 0.6)
        assert explain.guiding and len(server.requests) == 1
        spot = lens.now.find("Amount due").boxes[0].centre
        lens.desktop.position = (bounds.x + spot[0] * 1000, bounds.y + spot[1] * 500)
        settle(qt, 0.1)
        lens.desktop.pressed += 1
        assert wait_for(qt, lambda: explain.caption.text == "Look at the fee.", 6)
        lens.ask("which fee?")  # a question instead of the step
        assert wait_for(qt, lambda: not lens.busy, 6)
    first, second = (r["input"][-1]["result"] for r in server.requests[1:])
    assert "They clicked there" in first[0]["text"] and first[1]["type"] == "image"
    assert "which fee?" in second[0]["text"]
    assert lens.desktop.did("click") == []  # Apras never clicked for them
    assert not explain.open


def test_closing_a_guide_stops_the_task(qt: Any, lens: Any) -> None:
    step = call("guide_step", {"say": "Click the amount.", "do": "click", "words": "Amount due"})
    with FakeGemini([step, text("Never sent.")]) as server:
        answer_with(lens, server)
        lens.ask("guide me through this")
        assert wait_for(qt, lambda: lens.explain.guiding, 8)
        lens.explain.caption.close_key.click()
        assert wait_for(qt, lambda: not lens.busy, 5)
    assert len(server.requests) == 1 and not lens.explain.open


# Privacy


def test_password_managers_are_never_read(qt: Any, lens: Any) -> None:
    lens.desktop.active = window("1Password", 12, 6)
    for ask_for in ("/this", "/find fee", "/read", "/changed", "/keep"):
        lens.ask(ask_for)
    settle(qt, 0.5)
    assert lens.desktop.captures == 0 and lens.reads == 0
    assert not lens.explain.picker.isVisible() and not lens.explain.open


def test_nothing_that_was_read_outlives_the_conversation(qt: Any, lens: Any) -> None:
    ask(qt, lens, "explain this bill", text(ANSWER))
    lens.explain.set_part(
        lens.desktop.active, lens.desktop.capture(lens.desktop.active), Box(0, 0, 1, 1)
    )
    lens.new_conversation()
    explain = lens.explain
    assert not explain._recent and explain.part is None and explain.now is None
    assert explain.answer is None and explain._before is None and explain._watcher is None


def test_no_watcher_is_left_behind(qt: Any, lens: Any) -> None:
    def watchers() -> int:
        return sum(thread.name == "watcher" for thread in threading.enumerate())

    for _ in range(3):
        ask(qt, lens, "explain this bill", text(ANSWER))
        assert wait_for(qt, lambda: shown(lens), 3)
        lens.explain.close_lens()
    assert wait_for(qt, lambda: watchers() == 0, 3)
    captures = lens.desktop.captures
    settle(qt, 0.6)
    assert lens.desktop.captures == captures  # with nothing lit, nothing is looked at


# Drawing


def test_the_caption_never_covers_what_is_lit(qt: Any) -> None:
    from apras.ui.focus import Caption

    caption = Caption()
    screen = QRectF(qt.primaryScreen().availableGeometry())
    area = QRectF(
        screen.x() + 20,
        screen.y() + 20,
        min(1100, screen.width() - 40),
        min(700, screen.height() - 40),
    )
    caption.say("A sentence of an ordinary length, which goes on to a second line.", "1 of 3")
    for x in (0.0, 0.3, 0.6):
        for y in (0.02, 0.4, 0.9):
            spot = QRectF(area.x() + x * area.width(), area.y() + y * area.height(), 220, 24)
            caption.stand_by(spot, area, [spot])
            s = caption.SHADOW
            body = QRectF(caption.geometry()).adjusted(s, s, -s, -s)
            assert not body.intersects(spot), (x, y)
            assert screen.contains(body), (x, y)
    caption.close()


def test_translation_cards_stay_inside_and_apart() -> None:
    from apras.ui.focus import lay_cards

    room = QRectF(0, 0, 1000, 600)
    wanted = [
        (QRectF(40, 40 + 30 * n, 260, 20), f"Translated line number {n}", 15.0) for n in range(15)
    ]
    cards = [card for card, _, _ in lay_cards(room, wanted)]
    assert all(room.contains(card) for card in cards)
    assert not any(a.intersects(b) for n, a in enumerate(cards) for b in cards[n + 1 :])
    # A column that fills the width has no room beside it, so the cards go over the words.
    full = [(QRectF(10, 40 + 30 * n, 960, 20), "Words " * 12, 15.0) for n in range(5)]
    assert all(card.x() == 10 for card, _, _ in lay_cards(room, full))


def test_a_watcher_survives_a_window_that_cannot_be_captured(lens: Any) -> None:
    from apras.desktop.watcher import Watcher

    heard: list[str] = []

    class Closed(StillDesktop):
        def capture(self, target: Any) -> Any:
            raise DesktopError("That window closed.")

    desktop = Closed(window())
    watcher = Watcher(
        desktop, desktop.active, lambda kind, data: heard.append(kind), lambda f: lens.now
    )
    time.sleep(0.6)
    desktop.active = None
    time.sleep(0.8)
    watcher.stop()
    assert heard == ["away"]


@pytest.mark.parametrize(
    ("asked", "kind"),
    [
        ("Explain this page", "explain"),
        ("What does the second paragraph mean?", "explain"),
        ("Explain how planes fly", ""),
        ("What matters here?", "important"),
        ("Highlight the deadlines", "important"),
        ("What were the main points of the French Revolution?", ""),
        ("Find the problems", "problems"),
        ("Proofread this", "problems"),
        ("Check these totals", "problems"),
        ("How do these parts fit together?", "connect"),
        ("Explain the hard words here", "terms"),
        ("Show me around", "tour"),
        ("Walk me through adding a filter", "guide"),
        ("Guide me step by step", "guide"),
        ("Is this ok to send?", "draft"),
        ("Check my reply before I send it", "draft"),
        ("Translate this page", "translate"),
        ("Translate this into German: good morning", ""),
        ("Translate this and send it", ""),
        ("Quiz me here", "quiz"),
        ("Cover the key facts", "quiz"),
        ("Quiz me on photosynthesis", ""),
        ("Summarize this page", ""),
        ("Reply that Thursday works", ""),
        ("What is the capital of France?", ""),
    ],
)
def test_guesses_how_the_lens_should_help(asked: str, kind: str) -> None:
    from apras.core import intent

    assert intent.lens(asked) == kind


def test_knows_what_it_can_do_without_a_model() -> None:
    from apras.core import intent

    assert intent.find_words('Find "late fee" on this page') == "late fee"
    assert intent.find_words("find the refund policy") == ""
    assert intent.read_aloud("Read this to me.") and intent.read_aloud("read the page out loud")
    assert not intent.read_aloud("read this and reply")
    assert intent.what_changed("What changed here?") and intent.what_changed(
        "what is different now"
    )
    assert not intent.what_changed("what is new in Python 3.14")
