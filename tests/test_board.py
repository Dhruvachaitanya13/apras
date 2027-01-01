"""The whiteboard window, used the way a person would."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from conftest import wait_for

LEFT = Qt.MouseButton.LeftButton
PLAIN = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def board(qt: Any) -> Any:
    from apras.ui.board import Whiteboard

    made = Whiteboard("dark", still=True)
    made.show()
    wait_for(qt, lambda: False, 0.1)
    yield made
    made.close()


DRAWING = {
    "title": "Plan",
    "layout": "down",
    "items": [{"id": "a", "text": "First"}, {"id": "b", "text": "Second", "kind": "diamond"}],
    "links": [{"from": "a", "to": "b", "label": "then"}],
}


def spot(board: Any, name: str) -> QPoint:
    item = board.sheet.board.items[name]
    from PySide6.QtCore import QPointF

    return board.sheet.mapFromScene(QPointF(item.x, item.y))


def drag(board: Any, start: QPoint, end: QPoint) -> None:
    view = board.sheet.viewport()
    QTest.mousePress(view, LEFT, PLAIN, start)
    for part in (0.3, 0.6, 1.0):
        QTest.mouseMove(view, start + (end - start) * part)
        QTest.qWait(5)
    QTest.mouseRelease(view, LEFT, PLAIN, end)


def test_apras_draws_and_reads_back(board: Any) -> None:
    assert board.draw(DRAWING) == {"status": "ok", "items": 2}
    assert board.name.text() == "Plan" and board.state.text() == "Not saved"
    read = board.read()
    assert [i["text"] for i in read["items"]] == ["First", "Second"]
    assert read["links"] == [{"from": "a", "to": "b", "label": "then"}]


def test_a_bad_drawing_leaves_the_board_as_it_was(board: Any) -> None:
    board.draw(DRAWING)
    with pytest.raises(ValueError):
        board.draw({"clear": True, "items": [], "links": [{"from": "x", "to": "y"}]})
    assert len(board.sheet.board.items) == 2


def test_moving_an_item_takes_its_line_along_and_can_be_undone(board: Any) -> None:
    board.draw(DRAWING)
    sheet, item = board.sheet, board.sheet.board.items["a"]
    before, line = (item.x, item.y), sheet.wires[0].path.boundingRect()
    drag(board, spot(board, "a"), spot(board, "a") + QPoint(140, 30))
    assert item.x > before[0] + 60
    assert sheet.wires[0].path.boundingRect() != line
    assert sheet.board.touched
    sheet.undo()
    assert (sheet.board.items["a"].x, sheet.board.items["a"].y) == before
    sheet.redo()
    assert sheet.board.items["a"].x > before[0] + 60


def test_double_click_adds_a_note_and_typing_fills_it(qt: Any, board: Any) -> None:
    view = board.sheet.viewport()
    QTest.mouseDClick(view, LEFT, PLAIN, QPoint(300, 200))
    editor = board.sheet._editor
    assert editor is not None
    QTest.keyClicks(editor, "Buy milk")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    (note,) = board.sheet.board.items.values()
    assert (note.text, note.kind) == ("Buy milk", "note")
    QTest.mouseDClick(view, LEFT, PLAIN, QPoint(300, 500))
    QTest.keyClick(board.sheet._editor, Qt.Key.Key_Escape)
    assert len(board.sheet.board.items) == 1, "an empty note is not kept"


def test_the_pen_the_arrow_and_the_eraser(board: Any) -> None:
    board.draw({**DRAWING, "links": []})
    sheet = board.sheet
    board.tools["pen"].click()
    drag(board, QPoint(60, 60), QPoint(200, 90))
    (stroke,) = sheet.board.strokes
    assert len(stroke.points) >= 2
    assert board.read()["freehand_strokes"] == 1
    assert board.picture()["mime_type"] == "image/png"

    board.tools["arrow"].click()
    drag(board, spot(board, "a"), spot(board, "b"))
    assert [(k.start, k.end) for k in sheet.board.links] == [("a", "b")]

    board.tools["eraser"].click()
    drag(board, QPoint(60, 60), QPoint(200, 90))
    assert not sheet.board.strokes and len(sheet.board.items) == 2
    QTest.mouseClick(sheet.viewport(), LEFT, PLAIN, spot(board, "b"))
    assert set(sheet.board.items) == {"a"} and not sheet.board.links


def test_choosing_deleting_and_colouring(board: Any) -> None:
    board.draw(DRAWING)
    view = board.sheet.viewport()
    QTest.mouseClick(view, LEFT, PLAIN, spot(board, "b"))
    board.swatches["rose"].click()
    assert board.sheet.board.items["b"].colour == "rose"
    QTest.keyClick(board.sheet, Qt.Key.Key_Delete)
    assert set(board.sheet.board.items) == {"a"}


def test_nothing_is_written_until_save_is_used(
    board: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    board.draw(DRAWING)
    assert board.unsaved
    monkeypatch.setattr("apras.ui.board.QFileDialog.getSaveFileName", lambda *a: ("", ""))
    assert not board.save() and board.unsaved and not list(tmp_path.glob("*.*g"))
    for name in ("plan.png", "plan.svg"):
        assert board.write(str(tmp_path / name))
        assert (tmp_path / name).stat().st_size > 900
    assert not board.unsaved and board.state.text() == "Saved"
    assert "<svg" in (tmp_path / "plan.svg").read_text("utf-8")


def test_apras_does_not_undo_what_the_user_arranged(board: Any) -> None:
    board.draw(DRAWING)
    drag(board, spot(board, "a"), spot(board, "a") + QPoint(160, 0))
    placed = board.sheet.board.items["a"].x
    board.draw({"items": [{"id": "c", "text": "Third"}], "links": [{"from": "b", "to": "c"}]})
    assert board.sheet.board.items["a"].x == placed


def test_drawings_arrive_piece_by_piece_and_end_complete(qt: Any) -> None:
    from apras.ui.board import Whiteboard

    board = Whiteboard("light")
    board.draw(DRAWING)
    assert board.sheet.blocks["a"].opacity() < 1
    assert wait_for(qt, lambda: board.sheet.wires[0].drawn >= 1, 4)
    assert all(block.opacity() == 1 for block in board.sheet.blocks.values())
    board.close()
