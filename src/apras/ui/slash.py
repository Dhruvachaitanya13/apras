"""The list that opens over the message box when it starts with "/"."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from apras.features.shortcuts import Shortcut
from apras.ui.theme import Theme, alpha, draw_icon, font


class SlashList(QWidget):
    chosen = Signal(object)

    ROW, PAD, MOST = 42, 7, 7

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.theme: Theme | None = None
        self._offers: list[Shortcut] = []
        self._at = self._top = 0
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Shortcuts")
        self.hide()

    @property
    def current(self) -> Shortcut | None:
        return self._offers[self._at] if self._offers and not self.isHidden() else None

    def offer(self, offers: list[Shortcut]) -> None:
        if offers != self._offers:
            self._offers, self._at, self._top = offers, 0, 0
        self.setVisible(bool(offers))
        self._say()
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(300, min(self.MOST, len(self._offers)) * self.ROW + 2 * self.PAD)

    def step(self, by: int) -> None:
        self._at = (self._at + by) % len(self._offers)
        self._top = min(self._at, max(self._top, self._at - self.MOST + 1))
        self._say()
        self.update()

    def _say(self) -> None:
        if self._offers:
            now = self._offers[self._at]
            self.setAccessibleDescription(f"/{now.name}. {now.about}")

    def _row_at(self, y: float) -> int:
        row = int((y - self.PAD) // self.ROW) + self._top
        return min(len(self._offers) - 1, max(0, row))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._at = self._row_at(event.position().y())
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._at = self._row_at(event.position().y())
        self.chosen.emit(self._offers[self._at])

    def wheelEvent(self, event: QWheelEvent) -> None:
        most = max(0, len(self._offers) - self.MOST)
        self._top = min(most, max(0, self._top - (1 if event.angleDelta().y() > 0 else -1)))
        event.accept()
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        t = self.theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(t.line), 1))
        p.setBrush(QColor(t.well))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        wide = self.width() - 2 * self.PAD
        for index, offer in enumerate(self._offers[self._top : self._top + self.MOST]):
            row = QRectF(self.PAD, self.PAD + index * self.ROW, wide, self.ROW)
            on = index + self._top == self._at
            if on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.raised))
                p.drawRoundedRect(row, 10, 10)
            draw_icon(
                p, offer.icon, t.text if on else t.muted, QRectF(row.x() + 12, row.y() + 12, 18, 18)
            )
            p.setPen(QColor(t.text))
            p.setFont(font(15, QFont.Weight.DemiBold))
            name = p.fontMetrics().elidedText(
                offer.name.capitalize(), Qt.TextElideMode.ElideRight, 104
            )
            p.drawText(row.adjusted(42, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter), name)
            p.setPen(QColor(t.text if on else t.muted))
            p.setFont(font(14))
            left = row.adjusted(132, 0, -10, 0)
            about = p.fontMetrics().elidedText(
                " ".join(offer.about.split()), Qt.TextElideMode.ElideRight, int(left.width())
            )
            p.drawText(left, int(Qt.AlignmentFlag.AlignVCenter), about)
        if len(self._offers) > self.MOST:
            whole = self.height() - 24
            size = whole * self.MOST / len(self._offers)
            place = 12 + whole * self._top / len(self._offers)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha(t.muted, 0.5))
            p.drawRoundedRect(QRectF(self.width() - 6, place, 3, size), 1.5, 1.5)
