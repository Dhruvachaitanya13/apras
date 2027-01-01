"""What Apras draws over the active window. None of it takes clicks or changes the window.

Rangefinder lines show which window it is looking at, a ring shows where it clicks, and numbered
markers show the user where to click.
"""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from apras.desktop.base import Rect
from apras.ui import mac
from apras.ui.theme import AMBER, MINT, alpha, font

HOLD, FADE = 0.9, 0.5
MARK = 0.55


def to_logical(rect: Rect) -> QRectF:
    """Convert native coordinates to Qt's. They already match on macOS."""
    if sys.platform == "darwin":
        return QRectF(rect.x, rect.y, rect.width, rect.height)
    for screen in QGuiApplication.screens():
        area, ratio = screen.geometry(), screen.devicePixelRatio()
        native = QRectF(area.x(), area.y(), area.width() * ratio, area.height() * ratio)
        if native.contains(QPointF(*rect.center)):
            return QRectF(
                area.x() + (rect.x - area.x()) / ratio,
                area.y() + (rect.y - area.y()) / ratio,
                rect.width / ratio,
                rect.height / ratio,
            )
    return QRectF(rect.x, rect.y, rect.width, rect.height)


class Overlay(QWidget):
    """A see-through sheet that floats above everything and lets every click through."""

    def __init__(self, title: str) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setWindowTitle(title)


class WindowFrame(Overlay):
    PAD = 10

    def __init__(self) -> None:
        super().__init__("Apras frame")
        self._shown_at = 0.0
        self._mark: QPointF | None = None
        self._mark_at = 0.0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)

    def show_around(self, bounds: Rect) -> None:
        box = to_logical(bounds).adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD)
        self.setGeometry(QRect(box.toAlignedRect()))
        self._shown_at = time.monotonic()
        self.show()
        mac.float_everywhere(self)
        self._timer.start()

    def mark(self, x: float, y: float) -> None:
        if not self.isVisible():
            return
        self._mark = to_logical(Rect(x - 0.5, y - 0.5, 1, 1)).center() - QPointF(self.pos())
        self._mark_at = self._shown_at = time.monotonic()

    def _tick(self) -> None:
        if time.monotonic() - self._shown_at > HOLD + FADE:
            self._timer.stop()
            self._mark = None
            self.hide()
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        age = time.monotonic() - self._shown_at
        strength = 1.0 if age < HOLD else max(0.0, 1 - (age - HOLD) / FADE)
        self.draw(p, QRectF(self.rect()).adjusted(4, 4, -4, -4), strength)
        if self._mark is not None:
            t = (time.monotonic() - self._mark_at) / MARK
            if t < 1:
                radius = 7 + 19 * (1 - (1 - t) ** 3)
                for color, width in (("#04161B", 5.0), (MINT, 2.5)):
                    p.setPen(QPen(alpha(color, (1 - t) * (0.4 if width > 3 else 1)), width))
                    p.drawEllipse(self._mark, radius, radius)

    @staticmethod
    def draw(p: QPainter, box: QRectF, strength: float) -> None:
        arm = min(38.0, box.width() / 4, box.height() / 4)
        for color, width, part in (("#04161B", 6.0, 0.35), (MINT, 3.0, 1.0)):
            pen = QPen(alpha(color, strength * part), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            for x, dx in ((box.left(), 1), (box.right(), -1)):
                for y, dy in ((box.top(), 1), (box.bottom(), -1)):
                    p.drawPolyline(
                        [QPointF(x + dx * arm, y), QPointF(x, y), QPointF(x, y + dy * arm)]
                    )


class Pointers(Overlay):
    """Numbered markers on the window, for "where do I click?"."""

    RADIUS = 13.0

    def __init__(self) -> None:
        super().__init__("Apras markers")
        self._spots: list[tuple[QRectF, str]] = []
        self._tags: list[QRectF] = []
        self._began = 0.0
        self.still = False
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)

    def show_spots(self, bounds: Rect, spots: list[tuple[Rect, str]]) -> None:
        box = to_logical(bounds)
        self.setGeometry(box.toAlignedRect())
        corner = QPointF(self.pos())
        room = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        self._spots = [
            (to_logical(rect).translated(-corner).adjusted(-5, -5, 5, 5).intersected(room), label)
            for rect, label in spots
        ]
        self._tags = self._place(room)
        self._began = time.monotonic()
        self.show()
        mac.float_everywhere(self)
        self._timer.start()

    def follow(self, bounds: Rect) -> None:
        """Move along with the window."""
        self.move(to_logical(bounds).toAlignedRect().topLeft())

    def _place(self, room: QRectF) -> list[QRectF]:
        face = QFontMetricsF(font(15, QFont.Weight.DemiBold))
        sizes = [
            (min(420.0, face.horizontalAdvance(label) + 2 * self.RADIUS + 26), 2 * self.RADIUS + 6)
            for _, label in self._spots
        ]
        spots = [spot for spot, _ in self._spots]
        return place_tags(room, spots, sizes, spots)

    def _tick(self) -> None:
        # The markers arrive one after another, in the order to follow, and then hold still.
        if self.still or time.monotonic() - self._began > 0.4 + 0.16 * len(self._spots):
            self._timer.stop()
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        age = 99.0 if self.still else time.monotonic() - self._began
        for number, ((spot, label), tag) in enumerate(
            zip(self._spots, self._tags, strict=True), start=1
        ):
            part = min(1.0, max(0.0, (age - 0.16 * (number - 1)) / 0.3))
            if part > 0:
                p.setOpacity(part)
                self.draw(p, spot, tag, number, label, 1 - (1 - part) ** 3)
        p.setOpacity(1)

    def draw(
        self, p: QPainter, spot: QRectF, tag: QRectF, number: int, label: str, grown: float = 1.0
    ) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        loose = 14 * (1 - grown)
        ring = spot.adjusted(-loose, -loose, loose, loose)
        radius = min(12.0, ring.height() / 2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for colour, width in ((alpha("#04161B", 0.45), 6.0), (QColor(AMBER), 3.0)):
            p.setPen(QPen(colour, width))
            p.drawRoundedRect(ring, radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alpha("#04161B", 0.28))
        round_ = tag.height() / 2
        p.drawRoundedRect(tag.adjusted(-1.5, -0.5, 1.5, 3), round_ + 1, round_ + 1)
        p.setBrush(QColor("#17343B"))
        p.drawRoundedRect(tag, round_, round_)
        centre = QPointF(tag.left() + round_, tag.center().y())
        p.setBrush(QColor(AMBER))
        p.drawEllipse(centre, self.RADIUS, self.RADIUS)
        p.setPen(QColor("#12292F"))
        p.setFont(font(16, QFont.Weight.Bold))
        box = QRectF(centre.x() - 12, centre.y() - 12.5, 24, 24)
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), str(number))
        p.setPen(QColor("#ECF2EF"))
        p.setFont(font(15, QFont.Weight.DemiBold))
        words = tag.adjusted(2 * round_ + 4, 0, -10, 0)
        shown = QFontMetricsF(p.font()).elidedText(
            label, Qt.TextElideMode.ElideRight, words.width() + 1
        )
        p.drawText(words, int(Qt.AlignmentFlag.AlignVCenter), shown)


def place_tags(
    room: QRectF, spots: list[QRectF], sizes: list[tuple[float, float]], taken: list[QRectF]
) -> list[QRectF]:
    """Find each label a spot beside its place that covers neither a place nor another label."""
    tags: list[QRectF] = []
    for spot, (wide, tall) in zip(spots, sizes, strict=True):
        middle = spot.center().y() - tall / 2
        options = [
            QRectF(spot.right() + 8, middle, wide, tall),
            QRectF(spot.left(), spot.bottom() + 8, wide, tall),
            QRectF(spot.left(), spot.top() - tall - 8, wide, tall),
            QRectF(spot.left() - wide - 8, middle, wide, tall),
            QRectF(spot.right() - wide, spot.bottom() + 8, wide, tall),
            QRectF(spot.right() - wide, spot.top() - tall - 8, wide, tall),
        ]

        def cost(box: QRectF, wide: float = wide, tall: float = tall) -> float:
            hidden = wide * tall - _area(box.intersected(room))
            return hidden * 4 + sum(_area(box.intersected(other)) for other in [*taken, *tags])

        best = min(options, key=cost)
        best.moveLeft(max(room.left(), min(best.left(), room.right() - wide)))
        best.moveTop(max(room.top(), min(best.top(), room.bottom() - tall)))
        tags.append(best)
    return tags


def _area(box: QRectF) -> float:
    return max(0.0, box.width()) * max(0.0, box.height())
