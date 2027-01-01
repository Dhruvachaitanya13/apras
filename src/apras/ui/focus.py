"""The focus lens: the window goes dark, and a lens moves to the words that a sentence is about.

`FocusLens` is drawn over the active window and lets every click through. `Caption` is the small
card beside it with the sentence and its buttons.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractButton, QWidget

from apras.desktop.base import Rect
from apras.features.words import Box, union
from apras.ui import mac
from apras.ui.frame import Overlay, place_tags, to_logical
from apras.ui.lens import Lens
from apras.ui.theme import AMBER, ROSE, alpha, draw_icon, font, mix

DARK, CARD, EDGE = "#04161B", "#17343B", "#2F5862"
INK, SOFT = "#ECF2EF", "#A9C3C5"
FLIGHT, UNFOLD, FADE = 0.46, 0.34, 0.16
LENS = 46


@dataclass(frozen=True)
class Place:
    """One thing that is lit, as parts of the window."""

    boxes: tuple[Box, ...]
    note: str = ""
    problem: bool = False
    sure: bool = True
    number: int = 0  # shown beside it when several stay lit
    card: str = ""  # a translation, laid beside the words or over them
    covered: bool = False  # hidden until the user has had a guess


@dataclass(frozen=True)
class Scene:
    """Everything that is lit at one moment."""

    places: tuple[Place, ...] = ()
    joins: tuple[Box, ...] = ()  # what the places lead to
    dark: float = 0.64
    lens: bool = True  # off when several things are shown at once
    veils: tuple[Box, ...] = ()  # other places that stay hidden
    seeking: bool = field(default=False, compare=False)

    @property
    def boxes(self) -> tuple[Box, ...]:
        return tuple(b for place in self.places for b in place.boxes) + self.joins


class FocusLens(Overlay):
    """Darkens the window except for what is being talked about."""

    def __init__(self) -> None:
        super().__init__("Apras focus")
        self.still = False
        self._bounds: Rect | None = None
        self.scene = Scene(dark=0)
        self._from: QRectF | None = None
        self._to: QRectF | None = None
        self._began = 0.0
        self._glass = Lens(LENS)
        self._glass.reduce_motion = True
        self._timer = QTimer(self, interval=16)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._fade_from = self._fade_to = 0.0
        self._fade_at = 0.0

    # Where things are

    def cover(self, bounds: Rect) -> None:
        """Lie over a window, or move along with it."""
        area = to_logical(bounds).toAlignedRect()
        if self._bounds is None or area != self.geometry():
            self.setGeometry(area)
        self._bounds = bounds

    def spot(self, box: Box, pad: tuple[float, float] = (5, 4)) -> QRectF:
        """A part of the window in this sheet's own coordinates, with some air around it."""
        wide, tall = self.width(), self.height()
        rect = QRectF(box.x * wide, box.y * tall, box.w * wide, box.h * tall)
        rect.adjust(-pad[0], -pad[1], pad[0], pad[1])
        return rect.intersected(QRectF(self.rect()).adjusted(2, 2, -2, -2))

    def on_screen(self, boxes: Sequence[Box]) -> QRectF:
        """Where the lit things are on the screen."""
        if not boxes:
            return QRectF(self.geometry())
        return self.spot(union(boxes)).translated(QPointF(self.pos()))

    # Moving

    def aim(self, scene: Scene) -> None:
        """Light up something else. The lens travels there from where it is."""
        if scene == self.scene and scene.seeking == self.scene.seeking and self.isVisible():
            return
        before = self._current()
        same = scene.places == self.scene.places and scene.joins == self.scene.joins
        self.scene = scene
        first = scene.places[0].boxes if scene.places else ()
        if first:
            self._to = self.spot(union(first))
            if not same:
                self._from = before if before is not None and self.isVisible() else None
                self._began = time.monotonic()
        else:
            self._from = self._to = None
        self._reveal()

    def _reveal(self) -> None:
        if not self.isVisible():
            self.setWindowOpacity(0.0 if not self.still else 1.0)
            self.show()
            mac.float_everywhere(self)
        self._fade(1.0)
        self._timer.start()
        self.update()

    def leave(self) -> None:
        """Give the window back."""
        if self.isVisible():
            self._fade(0.0)
        self.scene = Scene(dark=0)
        self._from = self._to = None

    def _fade(self, to: float) -> None:
        self._fade_from, self._fade_to = self.windowOpacity(), to
        self._fade_at = time.monotonic()
        if self.still:
            self._fade_from = to
        self._timer.start()

    def _tick(self) -> None:
        now = time.monotonic()
        part = 1.0 if self.still else min(1.0, (now - self._fade_at) / FADE)
        opacity = self._fade_from + (self._fade_to - self._fade_from) * part
        if abs(opacity - self.windowOpacity()) > 0.001:
            self.setWindowOpacity(opacity)
        if part >= 1 and self._fade_to == 0:
            self._timer.stop()
            self.hide()
            return
        moving = not self.still and now - self._began < FLIGHT + UNFOLD
        if moving:
            self.update()
        elif part >= 1:
            self._timer.stop()
            self.update()

    def _age(self) -> float:
        return 99.0 if self.still else time.monotonic() - self._began

    def _flight(self) -> float:
        if self._from is None:
            return 1.0
        t = min(1.0, max(0.0, self._age() / FLIGHT))
        return 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

    def _unfolded(self) -> float:
        """How far everything besides the first place has appeared."""
        start = FLIGHT if self._from is not None else 0.0
        t = min(1.0, max(0.0, (self._age() - start) / UNFOLD))
        return 1 - (1 - t) ** 3

    def _current(self) -> QRectF | None:
        if self._to is None:
            return None
        if self._from is None:
            return self._to
        t = self._flight()
        a, b = self._from, self._to
        # It narrows on the way, as something does that is being carried.
        tight = 1 - 0.18 * math.sin(math.pi * t)
        wide = (a.width() + (b.width() - a.width()) * t) * tight
        tall = (a.height() + (b.height() - a.height()) * t) * tight
        x = a.center().x() + (b.center().x() - a.center().x()) * t
        y = a.center().y() + (b.center().y() - a.center().y()) * t
        return QRectF(x - wide / 2, y - tall / 2, wide, tall)

    # Drawing

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scene, unfolded = self.scene, self._unfolded()
        if scene.dark <= 0:
            return
        arrived = self._flight() >= 1
        shapes: list[tuple[QPainterPath, Place, float]] = []
        for index, place in enumerate(scene.places):
            if index == 0 and not arrived and (moving := self._current()) is not None:
                path = QPainterPath()
                radius = min(9.0, moving.height() / 2)
                path.addRoundedRect(moving, radius, radius)
                shapes.append((path, place, 1.0))
            else:
                shapes.append((self._shape(place), place, 1.0 if index == 0 else unfolded))
        whole = [self._shape(Place((box,))) for box in scene.joins]

        p.fillRect(self.rect(), alpha(DARK, scene.dark))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        for path, strength in [(s, k) for s, _, k in shapes] + [(s, unfolded) for s in whole]:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha("#000000", strength))
            p.drawPath(path)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        if scene.joins:
            self._draw_joins(p, unfolded)
        for path, place, strength in shapes:
            self._draw_ring(p, path, place, strength * (0.4 if scene.seeking else 1.0))
        for path in whole:
            self._draw_ring(p, path, Place((), number=0), unfolded, strong=True)
        for box in scene.veils:
            self._draw_veil(p, box)
        for place in scene.places:
            if place.covered:
                for box in place.boxes:
                    self._draw_veil(p, box, True)
        self._draw_notes(p, unfolded)
        self._draw_cards(p)
        if scene.lens and shapes:
            self._draw_lens(p, shapes[0][0].boundingRect())

    def _shape(self, place: Place) -> QPainterPath:
        """The outline of one place. Lines of the same quote grow together."""
        whole = QPainterPath()
        for box in place.boxes:
            rect = self.spot(box)
            path = QPainterPath()
            if place.sure:
                radius = min(9.0, rect.height() / 2)
                path.addRoundedRect(rect, radius, radius)
            else:
                path.addEllipse(rect)
            whole = whole.united(path) if not whole.isEmpty() else path
        return whole

    def _draw_veil(self, p: QPainter, box: Box, current: bool = False) -> None:
        """Hide something that the user is trying to remember."""
        rect = self.spot(box, (5, 4))
        radius = min(8.0, rect.height() / 2)
        p.setPen(QPen(QColor(AMBER if current else EDGE), 2.4 if current else 1.2))
        p.setBrush(QColor(CARD))
        p.drawRoundedRect(rect, radius, radius)
        p.setPen(QColor(AMBER if current else SOFT))
        p.setFont(font(max(12.0, min(18.0, rect.height() * 0.62)), QFont.Weight.Bold))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), "?")

    def _draw_cards(self, p: QPainter) -> None:
        wanted = [(self.spot(union(q.boxes)), q.card, q.boxes[0].h * self.height())
                  for q in self.scene.places if q.card]  # fmt: skip
        if not wanted:
            return
        room = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        for card, size, text in lay_cards(room, wanted):
            p.setPen(QPen(QColor(EDGE), 1))
            p.setBrush(QColor(CARD))
            p.drawRoundedRect(card, 6, 6)
            p.setPen(QColor(INK))
            p.setFont(font(size, QFont.Weight.Medium))
            words = card.adjusted(CARD_PAD, 1, -CARD_PAD + 2, 0)
            flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter
            p.drawText(words, int(flags), text)

    def _draw_ring(
        self, p: QPainter, path: QPainterPath, place: Place, strength: float, strong: bool = False
    ) -> None:
        colour = ROSE if place.problem else AMBER
        p.setBrush(Qt.BrushStyle.NoBrush)
        glow = QPen(alpha(colour, 0.20 * strength), 11)
        ring = QPen(alpha(colour, strength), 3.4 if strong else 2.6)
        if not place.sure:
            ring.setDashPattern([3.2, 2.6])
        for pen in (glow, ring):
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPath(path)

    def _draw_joins(self, p: QPainter, grown: float) -> None:
        """A line from each part to what it leads to."""
        for join in self.scene.joins:
            end = self.spot(join)
            for place in self.scene.places:
                for box in place.boxes:
                    start = self.spot(box)
                    path = connect(start, end)
                    shown = _first_part(path, grown)
                    for colour, width in ((alpha(DARK, 0.55), 6.0), (QColor(AMBER), 2.4)):
                        pen = QPen(colour, width)
                        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                        p.setPen(pen)
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.drawPath(shown)
                    p.setPen(QPen(QColor(DARK), 1.2))
                    p.setBrush(QColor(AMBER))
                    p.drawEllipse(path.pointAtPercent(0), 4.5, 4.5)
                    if grown > 0.98:
                        _arrow(p, path)

    def _draw_notes(self, p: QPainter, strength: float) -> None:
        places = self.scene.places
        labels = [self._label(place) for place in places]
        wanted = [n for n, label in enumerate(labels) if label]
        if not wanted:
            return
        face = font(15, QFont.Weight.DemiBold)
        metrics = QFontMetricsF(face)
        spots = [self.spot(union(place.boxes)) for place in places]
        sizes = [(min(340.0, metrics.horizontalAdvance(labels[n]) + 24), 28.0) for n in wanted]
        room = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        taken = [*spots, *(self.spot(join) for join in self.scene.joins)]
        if self.scene.lens:
            taken.append(self._lens_box(spots[0]))
        tags = place_tags(room, [spots[n] for n in wanted], sizes, taken)
        p.setOpacity(strength)
        for n, tag in zip(wanted, tags, strict=True):
            colour = ROSE if places[n].problem else AMBER
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha(DARK, 0.45))
            p.drawRoundedRect(tag.adjusted(-1.5, -0.5, 1.5, 3), 9, 9)
            p.setBrush(QColor(CARD))
            p.drawRoundedRect(tag, 8, 8)
            p.setBrush(QColor(colour))
            p.drawRoundedRect(
                QRectF(tag.left() + 7, tag.top() + 7, 3.5, tag.height() - 14), 1.7, 1.7
            )
            p.setPen(QColor(INK))
            p.setFont(face)
            words = tag.adjusted(17, 0, -6, 0)
            shown = metrics.elidedText(labels[n], Qt.TextElideMode.ElideRight, words.width() + 1)
            p.drawText(words, int(Qt.AlignmentFlag.AlignVCenter), shown)
        p.setOpacity(1)

    @staticmethod
    def _label(place: Place) -> str:
        words = place.note if place.sure else (place.note or "About here")
        return f"{place.number}  {words}".strip() if place.number else words

    def _lens_box(self, ring: QRectF) -> QRectF:
        """Beside what is lit, where it covers none of the words."""
        across = LENS + 8.0
        middle = ring.center().y() - across / 2
        room = QRectF(self.rect())
        options = [
            QRectF(ring.left() - across - 1, middle, across, across),
            QRectF(ring.right() + 1, middle, across, across),
            QRectF(ring.left() - across * 0.3, ring.top() - across - 1, across, across),
            QRectF(ring.left() - across * 0.3, ring.bottom() + 1, across, across),
        ]
        fits = [box for box in options if room.contains(box)]
        return fits[0] if fits else options[2]

    def _draw_lens(self, p: QPainter, ring: QRectF) -> None:
        box = self._lens_box(ring)
        t = self._flight()
        closing = 0.0 if self._from is None else math.sin(math.pi * t)
        self._glass._aperture = 1.0 - 0.85 * closing
        self._glass._glow = 0.35 + 0.4 * closing
        self._glass._color = QColor(ROSE if self.scene.places[0].problem else AMBER)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alpha(DARK, 0.5))
        p.drawEllipse(box.center() + QPointF(0, 1.5), LENS / 2 + 2.5, LENS / 2 + 2.5)
        self._glass.render_lens(p, box.center(), LENS / 2)
        p.restore()


CARD_PAD = 8.0


def lay_cards(
    room: QRectF, wanted: Sequence[tuple[QRectF, str, float]]
) -> list[tuple[QRectF, float, str]]:
    """Put each translation beside its words where there is room, and over them where there is not.

    `wanted` holds the place of the words, the translation, and how tall one line of the words is.
    """
    originals = [rect for rect, _, _ in wanted]
    placed: list[tuple[QRectF, float, str]] = []
    flags = int(Qt.TextFlag.TextWordWrap)
    for rect, text, line in wanted:
        size = max(12.0, min(17.0, line * 1.05))
        metrics = QFontMetricsF(font(size, QFont.Weight.Medium))
        natural = metrics.horizontalAdvance(text) + 2 * CARD_PAD + 4
        space = room.right() - rect.right() - 8
        wide = min(natural, space, 440.0)
        if wide >= min(natural, 170.0):
            inside = QRectF(0, 0, wide - 2 * CARD_PAD, 4000)
            tall = max(rect.height(), metrics.boundingRect(inside, flags, text).height() + 6)
            top = max(room.top(), min(rect.center().y() - tall / 2, room.bottom() - tall))
            beside = QRectF(rect.right() + 6, top, wide, tall)
            others = [r for r in originals if r is not rect] + [card for card, _, _ in placed]
            if not any(beside.intersects(other) for other in others):
                placed.append((beside, size, text))
                continue
        # Over the words, in letters that fit the space they took.
        wide = min(room.width(), max(rect.width(), min(natural, 90.0)))
        while True:
            metrics = QFontMetricsF(font(size, QFont.Weight.Medium))
            inside = QRectF(0, 0, wide - 2 * CARD_PAD, 4000)
            tall = metrics.boundingRect(inside, flags, text).height() + 4
            if tall <= rect.height() + 2 or size <= 11.5:
                break
            size -= 0.5
        left = min(rect.left(), room.right() - wide)
        placed.append((QRectF(left, rect.top(), wide, max(tall, rect.height())), size, text))
    return placed


def connect(start: QRectF, end: QRectF) -> QPainterPath:
    """A curve between two places that leaves and arrives on the sides that face each other."""
    across = end.center().x() - start.center().x()
    down = end.center().y() - start.center().y()
    path = QPainterPath()
    beside = end.left() > start.right() + 24 or end.right() < start.left() - 24
    if beside:
        a = QPointF(start.right() if across > 0 else start.left(), start.center().y())
        b = QPointF(end.left() - 7 if across > 0 else end.right() + 7, end.center().y())
        bend = max(24.0, abs(b.x() - a.x()) * 0.5) * (1 if across > 0 else -1)
        path.moveTo(a)
        path.cubicTo(a + QPointF(bend, 0), b - QPointF(bend, 0), b)
        return path
    # One above the other: go round the side, so that the line does not cross what lies between.
    side = max(start.right(), end.right())
    a = QPointF(start.right(), start.center().y())
    b = QPointF(end.right() + 7, end.center().y())
    out = side + 26 + min(60.0, abs(down) * 0.22)
    path.moveTo(a)
    path.cubicTo(QPointF(out, a.y()), QPointF(out, b.y()), b)
    return path


def _first_part(path: QPainterPath, share: float) -> QPainterPath:
    if share >= 1:
        return path
    shown = QPainterPath(path.pointAtPercent(0))
    steps = 28
    for step in range(1, max(1, round(steps * share)) + 1):
        shown.lineTo(path.pointAtPercent(min(1.0, step / steps)))
    return shown


def _arrow(p: QPainter, path: QPainterPath) -> None:
    tip, before = path.pointAtPercent(1), path.pointAtPercent(0.96)
    angle = math.atan2(tip.y() - before.y(), tip.x() - before.x())
    head = QPainterPath(tip + QPointF(math.cos(angle), math.sin(angle)) * 6)
    for turn in (2.55, -2.55):
        head.lineTo(tip + QPointF(math.cos(angle + turn), math.sin(angle + turn)) * 8)
    head.closeSubpath()
    p.drawPath(head)


class _Key(QAbstractButton):
    """A button on the caption: an icon, or a few words."""

    def __init__(self, icon: str, tip: str, words: str = "", strong: bool = False):
        super().__init__()
        self._icon, self._strong = icon, strong
        self.setText(words)
        self.setFont(font(14, QFont.Weight.DemiBold))
        self.setToolTip(tip)
        self.setAccessibleName(words or tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.sizeHint())

    def set_icon(self, icon: str, tip: str) -> None:
        self._icon = icon
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.update()

    def set_words(self, words: str) -> None:
        self.setText(words)
        self.setAccessibleName(words)
        self.setToolTip("")
        self.setFixedSize(self.sizeHint())
        self.update()

    def sizeHint(self) -> QSize:
        words = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        return QSize(words + (22 if self._strong else 32) if words else 28, 28)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect())
        lit = self.underMouse() and self.isEnabled()
        p.setPen(Qt.PenStyle.NoPen)
        if self._strong:
            p.setBrush(mix(AMBER, "#FFFFFF", 0.18) if lit else QColor(AMBER))
            p.drawRoundedRect(box, 14, 14)
        elif lit:
            p.setBrush(QColor(EDGE))
            p.drawRoundedRect(box, 14, 14)
        p.setOpacity(1.0 if self.isEnabled() else 0.35)
        ink = "#12292F" if self._strong else (INK if lit else SOFT)
        left = 0.0
        if self._icon:
            draw_icon(p, self._icon, ink, QRectF(6, 6, 16, 16))
            left = 25.0
        if self.text():
            p.setPen(QColor(ink))
            p.setFont(self.font())
            flags = Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignLeft if self._icon else Qt.AlignmentFlag.AlignHCenter
            )
            p.drawText(box.adjusted(left, 0, 0, -1), int(flags), self.text())


class Caption(QWidget):
    """The sentence that is being explained, next to what it is about."""

    back = Signal()
    forward = Signal()
    paused = Signal()
    asked = Signal()
    closed = Signal()
    chosen = Signal(str)
    in_the_way = Signal()  # the user is scrolling, and this is under their mouse

    WIDEST, PAD, SHADOW = 400, 16, 14

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setWindowTitle("Apras caption")
        self.setAccessibleName("Explanation")
        self._text = self._hint = self._count = ""
        self._problem = False
        self.back_key = _Key("arrow-left", "Back")
        self.pause_key = _Key("pause", "Pause")
        self.next_key = _Key("arrow-right", "Next")
        self.done_key = _Key("", "I have done this", "Next", strong=True)
        self.ask_key = _Key("message-circle-question-mark", "Ask about this place", "Ask")
        self.close_key = _Key("x", "Close")
        for key, signal in (
            (self.back_key, self.back), (self.pause_key, self.paused),
            (self.next_key, self.forward), (self.done_key, self.forward),
            (self.ask_key, self.asked), (self.close_key, self.closed),
        ):  # fmt: skip
            key.setParent(self)
            key.clicked.connect(signal)
        self.choice_keys = [_Key("", "", "…", strong=n == 0) for n in range(2)]
        self._choices: tuple[tuple[str, str], ...] = ()
        for number, key in enumerate(self.choice_keys):
            key.setParent(self)
            key.clicked.connect(lambda checked=False, n=number: self._chose(n))
        self._face = font(17, QFont.Weight.Medium)
        self._near: tuple[QRectF, QRectF, list[QRectF]] | None = None

    def _chose(self, number: int) -> None:
        if number < len(self._choices):
            self.chosen.emit(self._choices[number][0])

    def say(
        self,
        text: str,
        count: str = "",
        *,
        hint: str = "",
        problem: bool = False,
        playing: bool = True,
        steps: bool = True,
        guide: bool = False,
        first: bool = False,
        last: bool = False,
        choices: tuple[tuple[str, str], ...] = (),
    ) -> None:
        """Set the words. `stand_by` or `stay` has to follow, which gives them their room.

        `choices` are up to two buttons, as a name and its words, in place of the usual ones.
        """
        self._choices = choices
        steps = steps and not choices
        for number, key in enumerate(self.choice_keys):
            key.setVisible(number < len(choices))
            if number < len(choices):
                key.set_words(choices[number][1])
        self._text, self._count, self._hint, self._problem = text, count, hint, problem
        self.setAccessibleDescription(f"{text} {hint}".strip())
        self.pause_key.set_icon("pause" if playing else "play", "Pause" if playing else "Play")
        for key, shown in (
            (self.back_key, steps and not guide), (self.pause_key, steps and not guide),
            (self.next_key, steps and not guide), (self.done_key, guide),
            (self.ask_key, bool(text)), (self.close_key, True),
        ):  # fmt: skip
            key.setVisible(shown)
        self.back_key.setEnabled(not first)
        self.next_key.setEnabled(not last)
        self._lay_out()
        self.update()

    @property
    def text(self) -> str:
        return self._text

    def _lay_out(self) -> None:
        metrics = QFontMetrics(self._face)
        room = self.WIDEST - 2 * self.PAD
        natural = metrics.horizontalAdvance(self._text) + 4
        # A line and a half looks better than one line with a single word under it.
        least = 330 if self._choices else 236  # the buttons need room as well
        wide = min(room, max(least, natural if natural <= room else room))
        flags = int(Qt.TextFlag.TextWordWrap)
        tall = metrics.boundingRect(QRect(0, 0, wide, 2000), flags, self._text).height()
        self._words = QRect(
            self.SHADOW + self.PAD, self.SHADOW + 13, wide, tall if self._text else 0
        )
        below = self._words.bottom() + (6 if self._text else 0)
        if self._hint:
            small = QFontMetrics(font(14))
            deep = small.boundingRect(QRect(0, 0, wide, 400), flags, self._hint).height()
            self._hint_at = QRect(self._words.left(), below + 2, wide, deep)
            below = self._hint_at.bottom() + 5
        row = below + 6
        x = self.SHADOW + self.PAD - 6
        for key in (
            self.back_key, self.pause_key, self.next_key, self.done_key, *self.choice_keys,
        ):  # fmt: skip
            if not key.isHidden():
                big = key is self.done_key or key in self.choice_keys
                key.move(x + (6 if big else 0), row)
                x += key.width() + (10 if big else 2)
        self._count_at = QRect(x + 6, row, 90, 28)
        right = self.SHADOW + self.PAD + wide + 6
        for key in (self.close_key, self.ask_key):
            if not key.isHidden():
                right -= key.width()
                key.move(right, row)
                right -= 2
        self._size = QSize(wide + 2 * (self.PAD + self.SHADOW), row + 28 + 9 + self.SHADOW)

    _size = QSize(300, 100)

    def stay(self) -> None:
        """Show new words where it already is."""
        self.setGeometry(QRect(self.pos(), self._size))

    _words = QRect()
    _hint_at = QRect()
    _count_at = QRect()

    @staticmethod
    def _room(lit: QRectF) -> QRectF:
        """The screen that the lit things are on."""
        screen = QGuiApplication.screenAt(lit.center().toPoint()) or QGuiApplication.primaryScreen()
        return QRectF(screen.availableGeometry())

    def stand_by(self, lit: QRectF, window: QRectF, avoid: Sequence[QRectF] = ()) -> None:
        """Find the best spot: close to what is lit, on the screen, and in nobody's way."""
        gap, s = 12.0, float(self.SHADOW)
        wide, tall = self._size.width() - 2 * s, self._size.height() - 2 * s
        room = self._room(lit).adjusted(6, 6, -6, -6)
        middle = lit.center().y() - tall / 2
        options = [
            (0.0, QRectF(lit.left() - 6, lit.bottom() + gap + 4, wide, tall)),
            (4.0, QRectF(lit.left() - 6, lit.top() - gap - tall - 4, wide, tall)),
            (8.0, QRectF(lit.right() + gap + 50, middle, wide, tall)),
            (8.0, QRectF(lit.left() - gap - 50 - wide, middle, wide, tall)),
            (30.0, QRectF(window.center().x() - wide / 2, window.bottom() - tall - 18, wide, tall)),
            (32.0, QRectF(window.center().x() - wide / 2, window.top() + 18, wide, tall)),
        ]
        best, least = options[0][1], math.inf
        for dislike, box in options:
            at = QRectF(box)
            at.moveLeft(max(room.left(), min(at.left(), room.right() - wide)))
            at.moveTop(max(room.top(), min(at.top(), room.bottom() - tall)))
            covered = _area(at.intersected(lit.adjusted(-4, -4, 4, 4))) * 6
            covered += sum(_area(at.intersected(other)) for other in avoid) * 2
            outside = _area(at) - _area(at.intersected(window))
            cost = dislike + (covered + outside * 0.05) / 100
            if cost < least:
                best, least = at, cost
        # Place and size together: one after the other, a window manager may use an old one.
        corner = QPoint(round(best.left() - s), round(best.top() - s))
        self.setGeometry(QRect(corner, self._size))
        if not self.isVisible():
            self.show()
            mac.float_everywhere(self)
            mac.keep_app_in_front(self)
        self.raise_()

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.in_the_way.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.SHADOW
        body = QRectF(self.rect()).adjusted(s, s, -s, -s)
        p.setPen(Qt.PenStyle.NoPen)
        for grow in range(s - 2, 0, -2):
            p.setBrush(alpha("#000000", 0.035))
            p.drawRoundedRect(body.adjusted(-grow, -grow + 3, grow, grow + 3), 15 + grow, 15 + grow)
        p.setPen(QPen(QColor(EDGE), 1))
        p.setBrush(QColor(CARD))
        p.drawRoundedRect(body, 15, 15)
        if self._problem:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ROSE))
            p.drawRoundedRect(
                QRectF(body.left() + 6, body.top() + 15, 3.5, self._words.height()), 2, 2
            )
        flags = int(Qt.TextFlag.TextWordWrap)
        p.setPen(QColor(INK))
        p.setFont(self._face)
        p.drawText(self._words, flags, self._text)
        p.setPen(QColor(SOFT))
        p.setFont(font(14))
        if self._hint:
            p.drawText(self._hint_at, flags, self._hint)
        p.drawText(self._count_at, int(Qt.AlignmentFlag.AlignVCenter), self._count)


def _area(box: QRectF) -> float:
    return max(0.0, box.width()) * max(0.0, box.height())
