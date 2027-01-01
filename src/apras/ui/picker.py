"""Circle something in the active window, to ask about just that.

This is the only sheet that takes the mouse, and only until something has been picked.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QWidget

from apras.desktop.base import Rect
from apras.features.words import Box, Page
from apras.ui import mac
from apras.ui.focus import CARD, DARK, INK
from apras.ui.frame import to_logical
from apras.ui.theme import AMBER, alpha, font

SMALL = 14.0  # a stroke shorter than this is a click
AROUND = (150.0, 90.0)  # what a click means where there is no text


class Picker(QWidget):
    picked = Signal(object)  # a Box
    cancelled = Signal()

    HINT = "Circle anything, or click it. Esc to cancel."

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setWindowTitle("Apras picker")
        self.setAccessibleName(self.HINT)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.page: Page | None = None  # snaps to words once they have been read
        self._stroke: list[QPointF] = []
        self._over: Box | None = None

    def open(self, bounds: Rect) -> None:
        self._stroke, self._over, self.page = [], None, None
        self.setGeometry(to_logical(bounds).toAlignedRect())
        self.show()
        mac.float_everywhere(self)
        mac.take_focus()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    # The mouse

    def _part(self, rect: QRectF) -> Box:
        rect = rect.intersected(QRectF(self.rect()))
        wide, tall = max(1, self.width()), max(1, self.height())
        return Box(rect.x() / wide, rect.y() / tall, rect.width() / wide, rect.height() / tall)

    def _under(self, at: QPointF) -> Box | None:
        """The paragraph the mouse is on."""
        if self.page is None:
            return None
        return self.page.block(at.x() / max(1, self.width()), at.y() / max(1, self.height()))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._stroke = [event.position()]
            self._over = None
        else:
            self._leave()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._stroke:
            self._stroke.append(event.position())
        else:
            self._over = self._under(event.position())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._stroke or event.button() != Qt.MouseButton.LeftButton:
            return
        box = self.choose(self._stroke)
        self._stroke = []
        self.hide()
        self.picked.emit(box)

    def choose(self, stroke: list[QPointF]) -> Box:
        """What a stroke or a click stands for."""
        path = QPainterPath(stroke[0])
        for point in stroke[1:]:
            path.lineTo(point)
        drawn = path.boundingRect()
        if max(drawn.width(), drawn.height()) < SMALL:
            at = stroke[0]
            under = self._under(at)
            if under is not None:
                return under
            wide, tall = AROUND
            return self._part(QRectF(at.x() - wide / 2, at.y() - tall / 2, wide, tall))
        if drawn.height() < SMALL:  # a line under some words means the words above it
            drawn.adjust(0, -26, 0, 4)
        box = self._part(drawn.adjusted(-4, -4, 4, 4))
        if self.page is None:
            return box
        # Nobody circles half a word on purpose.
        for line in self.page.lines:
            for word in line.words:
                if box.holds(*word.box.centre):
                    box = box.join(word.box)
        return box

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._leave()

    def _leave(self) -> None:
        self._stroke = []
        self.hide()
        self.cancelled.emit()

    # Drawing

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), alpha(DARK, 0.34))
        if self._over is not None:
            box = self._over
            rect = QRectF(
                box.x * self.width(), box.y * self.height(), box.w * self.width(),
                box.h * self.height(),
            ).adjusted(-7, -5, 7, 5)  # fmt: skip
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha("#000000", 0.9))
            p.drawRoundedRect(rect, 9, 9)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(alpha(AMBER, 0.85), 1.6))
            # Nearly clear, but not quite: a click must not fall through to the app below.
            p.setBrush(alpha(DARK, 0.02))
            p.drawRoundedRect(rect, 9, 9)
        if len(self._stroke) > 1:
            path = QPainterPath(self._stroke[0])
            for point in self._stroke[1:]:
                path.lineTo(point)
            for colour, width in ((alpha(AMBER, 0.28), 13.0), (QColor(AMBER), 3.6)):
                pen = QPen(colour, width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
        else:
            self._draw_hint(p)

    def _draw_hint(self, p: QPainter) -> None:
        face = font(16, QFont.Weight.DemiBold)
        wide = QFontMetricsF(face).horizontalAdvance(self.HINT) + 36
        pill = QRectF((self.width() - wide) / 2, 22, wide, 38)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CARD))
        p.drawRoundedRect(pill, 19, 19)
        p.setPen(QColor(INK))
        p.setFont(face)
        p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), self.HINT)
