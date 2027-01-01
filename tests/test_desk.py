"""Cards, markers, timers, dictation and shortcuts, inside the running app."""

from __future__ import annotations

import time
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from apras.desktop.base import DesktopError, Element, Rect
from apras.ui.lens import State
from conftest import wait_for
from fakes import window
from test_ui import answer_with, app, settle  # noqa: F401


@pytest.fixture
def ready(app: Any) -> Any:  # noqa: F811
    app.keys = {"google": ("k", "this session")}
    app.new_conversation()
    return app


def cards(app: Any, kind: Any) -> list[Any]:  # noqa: F811
    return app.panel.conversation.widget().findChildren(kind)


def test_a_drawing_goes_from_gemini_to_the_whiteboard(qt: Any, ready: Any) -> None:
    from fake_gemini import FakeGemini, call, text

    drawing = {
        "title": "Tea",
        "items": [{"id": "a", "text": "Boil water"}, {"id": "b", "text": "Pour"}],
        "links": [{"from": "a", "to": "b"}],
    }
    with FakeGemini([call("draw_on_board", drawing), text("That’s the whole thing.")]) as server:
        answer_with(ready, server)
        ready.ask("/board how to make tea")
        assert wait_for(qt, lambda: not ready.busy, 8)
    asked, second = server.requests
    assert (
        asked["input"][0]["content"][-1]["text"] == "Draw this on the whiteboard: how to make tea"
    )
    assert '"items": 2' in second["input"][-1]["result"][0]["text"]
    assert [i.text for i in ready.desk.board.sheet.board.items.values()] == ["Boil water", "Pour"]
    assert ready.shelf.board == 2
    names = {tool.get("name") for tool in asked["tools"]}
    assert {"draw_on_board", "point_at", "draw_chart", "quiz", "calculate"} <= names


def test_with_the_board_in_front_this_means_the_board(qt: Any, ready: Any) -> None:
    from fake_gemini import FakeGemini, text

    ready.desk.show("board", {"items": [{"id": "a", "text": "A"}]})
    ready.desk._on_focus(ready.desk.board.windowHandle())
    ready.desk._on_focus(ready.panel.windowHandle())
    ready._refresh_front()
    assert ready.panel.look_chip.text() == "Whiteboard"
    with FakeGemini([text("Nothing."), text("A mail.")]) as server:
        answer_with(ready, server)
        ready.ask("What is missing here?")
        assert wait_for(qt, lambda: not ready.busy, 8)
        ready.desk._on_state(Qt.ApplicationState.ApplicationInactive)
        ready.ask("What is this?")
        assert wait_for(qt, lambda: not ready.busy, 8)
    first, second = server.requests
    assert len(first["input"][0]["content"]) == 1, "the window behind the board is not sent"
    assert "looking at the whiteboard" in first["system_instruction"]
    assert second["input"][-1]["content"][0]["type"] == "image"
    assert "looking at the whiteboard" not in second["system_instruction"]


def test_a_mistake_in_a_drawing_goes_back_to_gemini(qt: Any, ready: Any) -> None:
    from fake_gemini import FakeGemini, call, text

    bad = {"items": [{"id": "a", "text": "A"}], "links": [{"from": "a", "to": "zz"}]}
    with FakeGemini([call("draw_on_board", bad), text("Sorry.")]) as server:
        answer_with(ready, server)
        ready.ask("draw it")
        assert wait_for(qt, lambda: not ready.busy, 8)
    answer = server.requests[1]["input"][-1]
    assert answer["is_error"] and "no item called zz" in answer["result"][0]["text"]


def test_markers_follow_the_window_and_leave_with_it(qt: Any, ready: Any) -> None:
    here = ready.desktop.active
    spots = [(Rect(200, 100, 80, 30), "Open the menu"), (Rect(300, 200, 80, 30), "Choose Share")]
    ready.desk.show("point", {"window": here, "spots": spots})
    marks = ready.desk.pointers
    assert marks.isVisible() and len(marks._tags) == 2
    assert not marks._tags[0].intersects(marks._tags[1])
    was = marks.pos()
    moved = Rect(here.bounds.x + 50, here.bounds.y, here.bounds.width, here.bounds.height)
    ready.desktop.active = type(here)(here.id, here.pid, here.app, here.title, moved)
    assert wait_for(qt, lambda: marks.x() == was.x() + 50, 2)
    ready.desktop.active = window("Safari", pid=77, number=9)
    assert wait_for(qt, lambda: not marks.isVisible(), 2)
    assert ready.desk._places.button.text() == "Show the markers"


def test_a_checklist_can_be_ticked_read_and_changed(ready: Any) -> None:
    from apras.ui.cards import ChecklistCard

    show = ready.desk.show
    show("checklist", {"title": "Demo", "items": [{"text": "Charge"}, {"text": "Test"}]})
    (card,) = cards(ready, ChecklistCard)
    card.tasks[0].click()
    assert card._count.text() == "1 of 2"
    assert show("read_cards", {})["checklists"][0]["items"][0] == {"text": "Charge", "done": True}
    show("checklist", {"title": "demo", "items": [{"text": "Charge", "done": True}]})
    assert len(cards(ready, ChecklistCard)) == 1 and card._count.text() == "1 of 1"


def test_a_quiz_marks_answers_and_goes_over_the_missed_ones(ready: Any) -> None:
    entry = {"question": "2 + 2?", "options": ["3", "4"], "answer": 1, "why": "Count."}
    ready.desk.show("quiz", {"title": "Sums", "questions": [entry, {**entry, "question": "Q2"}]})
    quiz = ready.desk.quiz
    quiz.choices[0].click()
    assert [c.verdict for c in quiz.choices] == ["wrong", "right"]
    quiz.choices[1].click()
    assert quiz.picked == {0: 0}, "the first answer counts"
    quiz.next.click()
    quiz.choices[1].click()
    quiz.next.click()
    assert quiz._question.text() == "1 of 2 right"
    assert quiz.next.text() == "Go over the one you missed"
    quiz.next.click()
    assert quiz._where.text() == "1 of 1" and quiz._question.text() == "2 + 2?"
    with pytest.raises(DesktopError):
        ready.desk.show("quiz", {"questions": [{**entry, "answer": 7}]})


def test_a_timer_counts_rings_and_goes(qt: Any, ready: Any) -> None:
    from apras.ui.cards import TimerCard

    rung: list[str] = []
    ready.desk.alarm.connect(rung.append)
    ready.ask("/timer 10m tea")
    assert not ready.busy, "no model is needed for this"
    (timer,), (card,) = ready.desk.timers, cards(ready, TimerCard)
    assert timer.label == "tea" and card._left.text() in ("10:00", "9:59")
    ready.new_conversation()
    settle(qt, 0.1)
    assert len(cards(ready, TimerCard)) == 1, "timers outlive the conversation"
    (card,) = cards(ready, TimerCard)
    timer.ends = time.time() - 1
    assert wait_for(qt, lambda: rung == ["tea"], 3)
    assert card._left.text() == "Time’s up"
    card.more.click()
    assert not timer.ringing and card._left.text() in ("5:00", "4:59")
    card.stop.click()
    settle(qt, 0.1)
    assert not ready.desk.timers and not cards(ready, TimerCard)
    assert ready.panel.conversation.is_empty


def test_commands_that_make_no_sense_say_what_to_type(ready: Any) -> None:
    from apras.ui.conversation import ActionLine

    ready.ask("/timer soon")
    ready.ask("/timer")
    ready.ask("/calc 1/0")
    ready.ask("/calc 1240 * 8%")
    said = [line._label.text() for line in cards(ready, ActionLine)]
    assert "Say how long" in said[0] and "after /timer" in said[1]
    assert said[2:] == ["That divides by zero.", "1240 * 8% = 99.2"]


def test_keeping_a_window_and_forgetting_it(ready: Any) -> None:
    ready.ask("/keep old price")
    assert ready.shelf.items() == [("old price", "Mail")]
    assert ready.panel.notes_button.isVisibleTo(ready.panel.body)
    ready.desktop.active = window("1Password")
    ready.ask("/keep secrets")
    assert len(ready.shelf) == 1, "off limits, so never kept"
    ready.new_conversation()
    assert len(ready.shelf) == 0


def test_the_slash_list_filters_and_fills(qt: Any, ready: Any) -> None:
    box, offered = ready.panel.composer, ready.panel.slash
    ready.settings.shortcuts = {"formal": "Rewrite this formally: {}"}
    ready._apply({"shortcuts"})
    box.setFocus()
    QTest.keyClicks(box, "/")
    assert offered.isVisible() and offered.current.name == "formal"
    QTest.keyClicks(box, "t")
    names = [offer.name for offer in offered._offers]
    assert {"this", "translate", "terms", "tour", "timer"} <= set(names)
    for _ in range(names.index("timer")):
        QTest.keyClick(box, Qt.Key.Key_Down)
    assert offered.current.name == "timer"
    QTest.keyClick(box, Qt.Key.Key_Return)
    assert box.toPlainText() == "/timer " and not offered.isVisible()
    QTest.keyClicks(box, "5m eggs")
    QTest.keyClick(box, Qt.Key.Key_Return)
    assert [t.label for t in ready.desk.timers] == ["eggs"]
    QTest.keyClicks(box, "/")
    QTest.keyClick(box, Qt.Key.Key_Escape)
    assert not box.toPlainText() and ready.panel.expanded


# Dictation


@pytest.fixture
def dictating(ready: Any) -> Any:
    sent: list[str] = []
    ready.ears.send = lambda *message: sent.append(message[0])
    ready._start_ears = lambda then="": sent.append(then)
    ready.sent = sent
    ready.ask("/dictate")
    ready._on_ears(("listening",))
    return ready


def test_dictation_types_into_the_app_in_front(qt: Any, dictating: Any) -> None:
    app = dictating  # noqa: F811
    assert app.sent == ["dictate"] and app.panel.status.text() == "Typing into Mail"
    assert app.panel.lens.state is State.LISTENING
    app._on_ears(("heard", "Hello Priya."))
    app._on_ears(("heard", "See you\nat five."))
    assert wait_for(qt, lambda: len(app.desktop.did("type")) == 2, 3)
    assert [text for _, text in app.desktop.did("type")] == ["Hello Priya.", " See you at five."]
    assert not app.desktop.did("press"), "a line break could send a message"
    app._on_ears(("heard", "Stop dictation."))
    assert app.typist is None and app.sent[-1] == "cancel"
    settle(qt, 0.1)
    assert len(app.desktop.did("type")) == 2 and not app.busy


def test_dictation_stops_when_the_user_changes_app(qt: Any, dictating: Any) -> None:
    dictating.desktop.active = window("Notes", pid=55, number=8)
    dictating._on_ears(("heard", "private"))
    assert wait_for(qt, lambda: dictating.typist is None, 3)
    assert not dictating.desktop.did("type")


def test_dictation_never_reaches_a_password_field(qt: Any, dictating: Any) -> None:
    dictating.desktop.focused = Element("field", "Password", secure=True)
    dictating._on_ears(("heard", "hunter two"))
    assert wait_for(qt, lambda: dictating.typist is None, 3)
    assert not dictating.desktop.did("type")
    dictating.start_dictation()
    assert dictating.typist is None


def test_the_stop_button_ends_dictation(dictating: Any) -> None:
    dictating.panel.send_button.click()
    assert dictating.typist is None and dictating.panel.composer.isVisible()


def test_dictation_gives_up_after_a_long_silence(dictating: Any) -> None:
    for _ in range(4):
        dictating._on_ears(("quiet",))
    dictating._on_ears(("heard", "Still here."))
    for _ in range(4):
        dictating._on_ears(("quiet",))
    assert dictating.typist is not None
    dictating._on_ears(("quiet",))
    assert dictating.typist is None


# Quitting


def test_quitting_offers_to_save_a_board_that_would_be_lost(ready: Any, monkeypatch: Any) -> None:
    from PySide6.QtWidgets import QMessageBox

    asked: list[Any] = []
    kinds = QMessageBox.StandardButton
    answer = [kinds.Cancel]
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.text()) or answer[0])
    assert ready.desk.may_quit() and not asked, "no board, nothing to ask"
    ready.desk.show("board", {"items": [{"id": "a", "text": "A"}]})
    assert not ready.desk.may_quit() and len(asked) == 1
    answer[0] = kinds.Discard
    assert ready.desk.may_quit()
    ready.desk.board.unsaved = False
    assert ready.desk.may_quit() and len(asked) == 2
