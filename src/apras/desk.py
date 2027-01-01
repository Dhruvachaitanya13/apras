"""Everything Apras can lay out for the user: the whiteboard, cards, markers and timers.

Lives on the interface thread. The agent reaches it through `AgentHost.show`, and the "/" commands
that need no model call it directly. Nothing here is written to disk.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtWidgets import QMessageBox

from apras.core.session import Shelf
from apras.desktop.base import Desktop, DesktopError, Rect, Window
from apras.features import chart, timers
from apras.features.board import BoardError
from apras.ui.cards import (
    ChartCard,
    ChecklistCard,
    ColoursCard,
    Countdown,
    PlacesCard,
    QuizCard,
    TimerCard,
)
from apras.ui.frame import Pointers
from apras.ui.panel import Panel

log = logging.getLogger(__name__)

MOST_TIMERS = 8
MARKERS_STAY = 45.0
OPTIONS = range(2, 6)


class Desk(QObject):
    alarm = Signal(str)  # a timer's label
    timers_changed = Signal()

    def __init__(self, panel: Panel, shelf: Shelf, desktop: Desktop | None, still: bool = False):
        super().__init__(panel)
        self.panel, self.shelf, self.desktop = panel, shelf, desktop
        self.still = still
        self.board: Any = None
        self.board_in_front = False
        QGuiApplication.instance().focusWindowChanged.connect(self._on_focus)  # type: ignore[union-attr]
        QGuiApplication.instance().applicationStateChanged.connect(self._on_state)  # type: ignore[union-attr]
        self.timers: list[Countdown] = []
        self.checklists: dict[str, ChecklistCard] = {}
        self.quiz: QuizCard | None = None
        self.pointers = Pointers()
        self._places: PlacesCard | None = None
        self._marked: tuple[Window, list[tuple[Rect, str]]] | None = None
        self._marked_for = 0.0
        self._follow = QTimer(self, interval=350)
        self._follow.timeout.connect(self._follow_window)

    def show(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        """Do one thing the agent asked for. Problems come back as DesktopError, in plain words."""
        action = {
            "board": self.draw,
            "read_board": self.read_board,
            "point": self.point,
            "chart": self.chart,
            "checklist": self.checklist,
            "quiz": self.ask_quiz,
            "timer": self.timer,
            "read_cards": self.read_cards,
            "colours": self.colours,
        }[kind]
        try:
            return action(data)
        except (BoardError, chart.ChartError, timers.TimerError) as exc:
            raise DesktopError(str(exc)) from exc

    def forget(self) -> None:
        """A new conversation: the cards go with the old one. Timers and the board stay."""
        self.hide_markers()
        self.checklists.clear()
        self.quiz = self._places = None
        for running in self.timers:
            self._timer_card(running)

    def apply_theme(self, choice: str, still: bool) -> None:
        self.still = self.pointers.still = still
        if self.board is not None:
            self.board.sheet.still = still
            self.board.apply_theme(choice)

    def close(self) -> None:
        for running in list(self.timers):
            running.end()
        self._follow.stop()
        self.pointers.close()
        if self.board is not None:
            self.board.close()

    # Whiteboard

    def open_board(self) -> Any:
        if self.board is None:
            from apras.ui.board import Whiteboard

            self.board = Whiteboard(self.panel.choice, self.still)
            self.board.sheet.changed.connect(self._count_board)
        self.board.present()
        return self.board

    def _on_focus(self, focused: QWindow | None) -> None:
        """Remember that the board was in use when the user turns from it to the panel."""
        if self.board is not None and focused is not None:
            if focused is self.board.windowHandle():
                self.board_in_front = True
            elif focused.title() and focused is not self.panel.windowHandle():
                self.board_in_front = False  # Apras's browser or settings

    def _on_state(self, state: Qt.ApplicationState) -> None:
        if state != Qt.ApplicationState.ApplicationActive:
            self.board_in_front = False  # another app is in front now

    def _count_board(self) -> None:
        board = self.board.sheet.board
        self.shelf.board = len(board.items) + len(board.strokes)

    def draw(self, data: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self.open_board().draw(data)
        self._count_board()
        return result

    def read_board(self, data: dict[str, Any]) -> dict[str, Any]:
        if self.board is None or self.board.sheet.board.empty:
            return {"status": "The whiteboard is empty."}
        found: dict[str, Any] = self.board.read()
        if found["freehand_strokes"]:
            found["attached"] = [self.board.picture()]
        return found

    def may_quit(self) -> bool:
        """Offer to save a board that would be lost."""
        if self.board is None or self.board.sheet.board.empty or not self.board.unsaved:
            return True
        box = QMessageBox(self.board if self.board.isVisible() else self.panel)
        box.setWindowTitle("Apras")
        box.setText("Save the whiteboard before you quit?")
        box.setInformativeText("It is only kept while Apras is running.")
        kinds = QMessageBox.StandardButton
        box.setStandardButtons(kinds.Save | kinds.Discard | kinds.Cancel)
        box.setDefaultButton(kinds.Save)
        answer = box.exec()
        if answer == kinds.Save:
            return bool(self.board.save())
        return answer == kinds.Discard

    # Markers

    def point(self, data: dict[str, Any]) -> dict[str, Any]:
        self._marked = (data["window"], data["spots"])
        self._places = PlacesCard([label for _, label in data["spots"]], self.panel.theme)
        self._places.toggled.connect(lambda on: self._mark() if on else self.hide_markers())
        self.panel.conversation.add_card(self._places)
        self._mark()
        return {"status": "ok", "marked": len(data["spots"])}

    def _mark(self) -> None:
        if self._marked is None:
            return
        window, spots = self._marked
        self.pointers.show_spots(window.bounds, spots)
        self._marked_for = 0.0
        self._follow.start()
        if self._places is not None:
            self._places.set_shown(True)

    def hide_markers(self) -> None:
        self._follow.stop()
        self.pointers.hide()
        if self._places is not None:
            self._places.set_shown(False)

    def _follow_window(self) -> None:
        """Markers belong to one window. They move with it and go when it does."""
        self._marked_for += self._follow.interval() / 1000
        if self._marked is None or self.desktop is None:
            return
        window, _ = self._marked
        try:
            now = self.desktop.active_window()
        except DesktopError:
            now = None
        same = now is not None and now.id == window.id
        if now is None or not same or self._marked_for > MARKERS_STAY:
            self.hide_markers()
            return
        was, bounds = window.bounds, now.bounds
        if (bounds.width, bounds.height) != (was.width, was.height):
            self.hide_markers()  # things have moved about inside it
        elif bounds != was:
            self.pointers.follow(bounds)

    # Cards

    def chart(self, data: dict[str, Any]) -> dict[str, Any]:
        self.panel.conversation.add_card(ChartCard(chart.parse(data), self.panel.theme))
        return {"status": "ok"}

    def colours(self, data: dict[str, Any]) -> dict[str, Any]:
        self.panel.conversation.add_card(ColoursCard(data["readings"], self.panel.theme))
        return {"status": "ok"}

    def checklist(self, data: dict[str, Any]) -> dict[str, Any]:
        title = str(data.get("title") or "Checklist")[:90]
        items = [
            (str(item["text"])[:240], bool(item.get("done")))
            for item in list(data["items"])[:40]
            if str(item.get("text") or "").strip()
        ]
        if not items:
            raise DesktopError("A checklist needs at least one item.")
        card = self.checklists.get(title.lower())
        if card is None:
            card = self.checklists[title.lower()] = ChecklistCard(title, items, self.panel.theme)
            self.panel.conversation.add_card(card)
        else:
            card.fill(items)
            self.panel.conversation.reveal(card)
        return {"status": "ok"}

    def ask_quiz(self, data: dict[str, Any]) -> dict[str, Any]:
        questions = []
        for entry in list(data["questions"])[:20]:
            options = [str(option)[:200] for option in entry["options"]]
            answer = int(entry["answer"])
            if len(options) not in OPTIONS or not 0 <= answer < len(options):
                raise DesktopError("Each question needs two to five options and one answer.")
            questions.append(
                {
                    "question": str(entry["question"])[:400],
                    "options": options,
                    "answer": answer,
                    "why": str(entry.get("why") or "")[:400],
                }
            )
        if not questions:
            raise DesktopError("A quiz needs at least one question.")
        self.quiz = QuizCard(str(data.get("title") or "Quiz")[:90], questions, self.panel.theme)
        self.panel.conversation.add_card(self.quiz)
        return {"status": "The quiz is on screen. The user answers it there."}

    def read_cards(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "checklists": [card.state() for card in self.checklists.values()],
            "quiz": self.quiz.state() if self.quiz is not None else None,
            "timers": [
                {"label": timer.label, "left": timers.clock(timer.left)} for timer in self.timers
            ],
        }

    # Timers

    def timer(self, data: dict[str, Any]) -> dict[str, Any]:
        label = str(data.get("label") or "").strip()[:80]
        if data.get("cancel"):
            found = [t for t in self.timers if label.lower() in t.label.lower()]
            for timer in found:
                timer.end()
            return {"status": "ok" if found else "There is no such timer."}
        if data.get("at"):
            seconds = timers.until(str(data["at"]), datetime.now().astimezone())
        else:
            seconds = float(data["seconds"])
        self.start_timer(seconds, label)
        return {"status": "ok", "ends_in": timers.clock(seconds)}

    def start_timer(self, seconds: float, label: str) -> None:
        if len(self.timers) >= MOST_TIMERS:
            raise timers.TimerError(f"There are already {MOST_TIMERS} timers. Cancel one first.")
        timer = Countdown(timers.check(seconds), label, self)
        self.timers.append(timer)
        timer.rang.connect(lambda: self.alarm.emit(timer.label))
        timer.ended.connect(lambda: self._ended(timer))
        self._timer_card(timer)
        self.timers_changed.emit()

    def _timer_card(self, timer: Countdown) -> None:
        card = TimerCard(timer, self.panel.theme)
        card.dismissed.connect(lambda: self.panel.conversation.remove(card))
        self.panel.conversation.add_card(card)

    def _ended(self, timer: Countdown) -> None:
        if timer in self.timers:
            self.timers.remove(timer)
            timer.deleteLater()
            self.timers_changed.emit()
