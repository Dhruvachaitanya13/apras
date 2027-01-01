"""The whiteboard: Apras draws on it, and so can you.

It is styled after the glass plate that sat against the film in survey cameras, which left a grid
of small crosses on every picture so that distances could be measured.
"""

from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEasingCurve,
    QEvent,
    QIODevice,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QAbstractButton,
    QFileDialog,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QStyleOptionGraphicsItem,
    QWidget,
)

from apras.features.board import Board, Item, Link, Stroke
from apras.ui import mac
from apras.ui.theme import (
    AMBER,
    ICE,
    MINT,
    ROSE,
    Theme,
    alpha,
    draw_icon,
    font,
    mix,
    resolve,
    stylesheet,
)

TITLE = "Apras Whiteboard"
GRID = 72
MARGIN = 48
UNDO_LIMIT = 60
HEADER, FOOTER = 64, 84
SWATCHES = {"plain": "", "amber": AMBER, "rose": ROSE, "mint": MINT, "ice": ICE}
WIDEST = {"box": 190.0, "round": 190.0, "diamond": 130.0, "note": 168.0, "text": 300.0}
WORD_WRAP = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter


def _face(kind: str) -> QFont:
    if kind == "text":
        return font(18, QFont.Weight.DemiBold)
    return font(15, QFont.Weight.Medium if kind != "note" else QFont.Weight.Normal)


def measure(text: str, kind: str) -> tuple[float, float]:
    """How big an item must be to hold its text."""
    metrics = QFontMetricsF(_face(kind))
    longest = max((metrics.horizontalAdvance(word) for word in text.split()), default=0.0)
    room = QRectF(0, 0, max(WIDEST[kind], longest + 1), 4000)
    box = metrics.boundingRect(room, WORD_WRAP, text)
    wide, tall = math.ceil(box.width()) + 1.0, math.ceil(box.height())
    if kind == "note":
        return max(168.0, wide) + 28, max(62.0, tall + 28)
    if kind == "diamond":
        # Text fits in a rhombus when its half-sides add up to less than the rhombus's own.
        return wide * 1.5 + 54, tall * 2 + 44
    if kind == "text":
        return wide + 12, tall + 8
    return max(96.0, wide + 36), tall + 28


def _outline(item: Item) -> QPainterPath:
    """The edge of an item, around its own centre."""
    box = QRectF(-item.width / 2, -item.height / 2, item.width, item.height)
    path = QPainterPath()
    if item.kind == "diamond":
        path.addPolygon(
            QPolygonF(
                [
                    QPointF(0, box.top()),
                    QPointF(box.right(), 0),
                    QPointF(0, box.bottom()),
                    QPointF(box.left(), 0),
                ]
            )
        )
        path.closeSubpath()
    elif item.kind == "round":
        path.addRoundedRect(box, box.height() / 2, box.height() / 2)
    else:
        radius = 3.0 if item.kind in ("note", "text") else 10.0
        path.addRoundedRect(box, radius, radius)
    return path


def _side(item: Item, other: Item, flow: str = "", back: bool = False) -> str:
    """The side of an item that faces another one, keeping to the flow of a chart if it can."""
    dx, dy = other.x - item.x, other.y - item.y
    across = abs(dx) - (item.width + other.width) / 2
    along = abs(dy) - (item.height + other.height) / 2
    if flow == "down" and (back or item.kind == "diamond"):
        beside = abs(dx) > item.width / 2  # out of the way of the main path
    elif flow == "right" and back:
        beside = abs(dy) <= item.height / 2
    elif flow == "down" and along > 8:
        beside = False
    else:
        beside = across > along or (flow == "right" and across > 8)
    if beside:
        return "right" if dx > 0 else "left"
    return "bottom" if dy > 0 else "top"


def _port(item: Item, side: str, slip: float) -> QPointF:
    """A point on one side of an item, `slip` away from the middle of that side."""
    half_w, half_h = item.width / 2, item.height / 2
    if side in ("top", "bottom"):
        slip = max(-half_w * 0.7, min(half_w * 0.7, slip))
        reach = half_h * (1 - abs(slip) / half_w) if item.kind == "diamond" else half_h
        return QPointF(item.x + slip, item.y + (reach + 4) * (1 if side == "bottom" else -1))
    slip = max(-half_h * 0.7, min(half_h * 0.7, slip))
    reach = half_w
    if item.kind == "diamond":
        reach = half_w * (1 - abs(slip) / half_h)
    elif item.kind == "round":
        reach = half_w - half_h + math.sqrt(half_h * half_h - slip * slip)
    return QPointF(item.x + (reach + 4) * (1 if side == "right" else -1), item.y + slip)


FACING = {
    "top": QPointF(0, -1),
    "bottom": QPointF(0, 1),
    "left": QPointF(-1, 0),
    "right": QPointF(1, 0),
}


class Block(QGraphicsItem):
    """One box, note, decision or line of text."""

    def __init__(self, item: Item, sheet: Sheet):
        super().__init__()
        self.item, self.sheet = item, sheet
        self.editing = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(item.x, item.y)
        self.setZValue(2)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def boundingRect(self) -> QRectF:
        return _outline(self.item).boundingRect().adjusted(-7, -7, 7, 9)

    def shape(self) -> QPainterPath:
        return _outline(self.item)

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.item.x, self.item.y = value.x(), value.y()
            self.sheet.item_moved(self.item.id)
        return super().itemChange(change, value)

    def paint(
        self, p: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None
    ) -> None:
        t, item = self.sheet.theme, self.item
        dark, tint = t.name == "dark", SWATCHES[item.colour]
        path = _outline(item)
        ink = QColor(t.text)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if item.kind == "note":
            paper = mix(tint or "#E9EFEC", "#FFFFFF", 0.42 if tint else 0.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha("#04161B", 0.22 if dark else 0.10))
            p.drawPath(path.translated(0, 3))
            p.setBrush(paper)
            p.drawPath(path)
            ink = QColor("#12292F")
        elif item.kind != "text":
            edge = mix(t.muted, tint, 0.85) if tint else mix(t.line, t.muted, 0.45)
            if not dark and tint:
                edge = mix(tint, "#12292F", 0.28)
            p.setPen(QPen(edge, 1.6))
            ground = t.body if dark else "#FFFFFF"
            p.setBrush(mix(ground, tint, 0.20) if tint else QColor(ground))
            p.drawPath(path)
        if not self.editing:
            p.setPen(ink)
            p.setFont(_face(item.kind))
            box = QRectF(-item.width / 2, -item.height / 2, item.width, item.height)
            if item.kind == "note":
                box.adjust(14, 13, -13, -13)
                left = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
                p.drawText(box, int(left | Qt.AlignmentFlag.AlignVCenter), item.text)
            else:
                trim = item.width / 6 if item.kind == "diamond" else 4
                p.drawText(box.adjusted(trim, 0, -trim, 0), int(WORD_WRAP), item.text)
        if self.isSelected() and not self.sheet.exporting:
            p.setPen(QPen(QColor(t.text), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            grow = 1 + 9 / max(item.width, item.height)
            p.save()
            p.scale((item.width + 9) / item.width, (item.height + 9) / item.height)
            p.setPen(QPen(QColor(t.text), 1.6 / grow))
            p.drawPath(path)
            p.restore()


class Wire(QGraphicsItem):
    """A link between two items, drawn as one smooth line with an arrowhead."""

    def __init__(self, link: Link, sheet: Sheet):
        super().__init__()
        self.link, self.sheet = link, sheet
        self.setZValue(1)
        self.path = QPainterPath()
        self.drawn = 1.0
        self._head = QPolygonF()
        self._label = QRectF()

    def route(self, a: QPointF, out: QPointF, b: QPointF, into: QPointF) -> None:
        """Run from one port to another. `out` and `into` point away from each item."""
        self.prepareGeometryChange()
        bends = [QPointF(x, y) for x, y in self.link.bends]
        tip = b + into * (7 if self.link.arrow else 0)
        self.path = _smooth([a, *bends, tip], out, into)
        side = QPointF(-into.y(), into.x()) * 4.5
        self._head = QPolygonF([b, tip + into * 3 + side, tip + into * 3 - side])
        self._label = QRectF()
        if self.link.label:
            face = QFontMetricsF(font(13, QFont.Weight.Medium))
            room = face.boundingRect(QRectF(0, 0, 150, 200), WORD_WRAP, self.link.label)
            self._label = QRectF(0, 0, room.width() + 12, room.height() + 4)
            # An answer sits near the question it belongs to. Any other label sits half way.
            asked = self.sheet.board.items[self.link.start].kind == "diamond"
            length = max(1.0, self.path.length())
            self._label.moveCenter(
                self.path.pointAtPercent(min(0.5, 46 / length) if asked else 0.5)
            )
        self.update()

    def boundingRect(self) -> QRectF:
        return self.path.boundingRect().united(self._label).adjusted(-12, -12, 12, 12)

    def shape(self) -> QPainterPath:
        from PySide6.QtGui import QPainterPathStroker

        thick = QPainterPathStroker()
        thick.setWidth(16)
        return thick.createStroke(self.path)

    def paint(
        self, p: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None
    ) -> None:
        t = self.sheet.theme
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = self.isSelected() and not self.sheet.exporting
        ink = QColor(t.text) if chosen else mix(t.muted, t.well, 0.12)
        pen = QPen(ink, 2.4 if chosen else 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        if self.drawn < 1:
            length = max(1.0, self.path.length() / pen.widthF())
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            pen.setDashPattern([length * self.drawn, length * 2])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.drawn > 0:
            p.drawPath(self.path)
        if self.drawn >= 1:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            if self.link.arrow:
                p.drawPolygon(self._head)
            if not self._label.isNull():
                p.setBrush(QColor(t.well))
                p.drawRoundedRect(self._label, 5, 5)
                p.setPen(QColor(t.muted))
                p.setFont(font(13, QFont.Weight.Medium))
                p.drawText(self._label, int(WORD_WRAP), self.link.label)


def _smooth(points: list[QPointF], out: QPointF, into: QPointF) -> QPainterPath:
    """A line through every point that leaves and arrives square to the sides it joins."""
    path = QPainterPath(points[0])
    upright = abs(out.y()) > 0 or abs(into.y()) > 0
    count = len(points)
    for index in range(count - 1):
        a, b = points[index], points[index + 1]
        if (abs(b.x() - a.x()) < 1.5 or abs(b.y() - a.y()) < 1.5) and out == -into:
            path.lineTo(b)
            continue
        gap = abs(b.y() - a.y()) if upright else abs(b.x() - a.x())
        reach = max(22.0, gap * 0.5)
        flow = (
            QPointF(0, 1 if b.y() > a.y() else -1)
            if upright
            else QPointF(1 if b.x() > a.x() else -1, 0)
        )
        leaving = out if index == 0 else flow
        arriving = into if index == count - 2 else -flow
        path.cubicTo(a + leaving * reach, b + arriving * reach, b)
    return path


class Ink(QGraphicsItem):
    """A freehand line."""

    def __init__(self, stroke: Stroke, sheet: Sheet):
        super().__init__()
        self.stroke, self.sheet = stroke, sheet
        self.setZValue(3)
        self.path = QPainterPath()
        self.refresh()

    def refresh(self) -> None:
        self.prepareGeometryChange()
        points = [QPointF(x, y) for x, y in self.stroke.points]
        path = QPainterPath(points[0])
        for a, b in itertools.pairwise(points[1:]):
            path.quadTo(a, (a + b) / 2)
        path.lineTo(points[-1] + (QPointF(0.1, 0) if len(points) == 1 else QPointF()))
        self.path = path
        self.update()

    def boundingRect(self) -> QRectF:
        return self.path.boundingRect().adjusted(-6, -6, 6, 6)

    def shape(self) -> QPainterPath:
        from PySide6.QtGui import QPainterPathStroker

        thick = QPainterPathStroker()
        thick.setWidth(14)
        return thick.createStroke(self.path)

    def paint(
        self, p: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None
    ) -> None:
        t = self.sheet.theme
        colour = SWATCHES[self.stroke.colour] or t.text
        if t.name == "light" and SWATCHES[self.stroke.colour]:
            colour = mix(colour, "#12292F", 0.25).name()
        pen = QPen(QColor(colour), 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(self.path)


class Editor(QPlainTextEdit):
    """Appears over an item while its text is being changed."""

    done = Signal(str)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("Text")
        self._over = False

    def finish(self) -> None:
        if not self._over:
            self._over = True
            self.done.emit(self.toPlainText().strip())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if event.key() == Qt.Key.Key_Escape or (
            enter and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.finish()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.finish()


class Sheet(QGraphicsView):
    """The surface: shows a Board and turns the mouse into changes to it."""

    changed = Signal()
    tool_changed = Signal(str)

    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.board = Board()
        self.tool, self.colour = "move", "plain"
        self.exporting = False
        self.still = False
        self.blocks: dict[str, Block] = {}
        self.wires: list[Wire] = []
        self.undone: list[Board] = []
        self.done: list[Board] = []
        self._before: Board | None = None
        self._ink: Ink | None = None
        self._from: Block | None = None
        self._loose_end: QPointF | None = None
        self._pan_from: QPointF | None = None
        self._space = False
        self._editor: Editor | None = None
        self._loading = False
        self._scene = QGraphicsScene(self)
        self._scene.setSceneRect(-8000, -8000, 16000, 16000)
        self.setScene(self._scene)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setAccessibleName("Whiteboard")
        self.setMouseTracking(True)
        self._entrance = QVariantAnimation(self)
        self._entrance.setStartValue(0.0)
        self._entrance.setEndValue(1.0)
        self._entrance.valueChanged.connect(self._enter)
        self._arriving: list[QGraphicsItem] = []

    # The board and its history

    def load(self) -> None:
        """Draw the board again from its contents."""
        self._loading = True
        self._close_editor()
        self._entrance.stop()
        self._scene.clear()
        self.blocks = {name: Block(item, self) for name, item in self.board.items.items()}
        for block in self.blocks.values():
            self._scene.addItem(block)
        self.wires = [Wire(link, self) for link in self.board.links]
        for wire in self.wires:
            self._scene.addItem(wire)
        for stroke in self.board.strokes:
            self._scene.addItem(Ink(stroke, self))
        self._loading = False
        self.connect_up()
        self._use_tool()
        self.viewport().update()

    def connect_up(self) -> None:
        """Join every link to the side that faces its other end, sharing a side out evenly."""
        items = self.board.items
        joins: dict[tuple[str, str], list[tuple[float, int, bool]]] = {}
        sides: list[tuple[str, str]] = []
        for index, wire in enumerate(self.wires):
            link = wire.link
            start, end = items[link.start], items[link.end]
            towards = (
                Item("", "", x=link.bends[0][0], y=link.bends[0][1], width=0, height=0)
                if (link.bends)
                else end
            )
            beyond = (
                Item("", "", x=link.bends[-1][0], y=link.bends[-1][1], width=0, height=0)
                if (link.bends)
                else start
            )
            ahead = end.y > start.y if self.board.flow == "down" else end.x > start.x
            pair = (
                _side(start, towards, self.board.flow, not ahead),
                _side(end, beyond, self.board.flow, not ahead),
            )
            sides.append(pair)
            for name, side, other, first in (
                (link.start, pair[0], towards, True),
                (link.end, pair[1], beyond, False),
            ):
                place = other.x if side in ("top", "bottom") else other.y
                joins.setdefault((name, side), []).append((place, index, first))
        slips: dict[tuple[int, bool], float] = {}
        for (name, side), joined in joins.items():
            item = items[name]
            room = (item.width if side in ("top", "bottom") else item.height) * 0.62
            step = min(24.0, room / max(1, len(joined) - 1))
            middle = item.x if side in ("top", "bottom") else item.y
            joined.sort()
            offsets = [(at - (len(joined) - 1) / 2) * step for at in range(len(joined))]
            # A link that can run straight keeps the middle; the others move aside for it.
            for at, (place, _, _) in enumerate(joined):
                if abs(place - middle) < 1.5:
                    offsets = [offset - offsets[at] for offset in offsets]
                    break
            for offset, (_, index, first) in zip(offsets, joined, strict=True):
                slips[index, first] = offset
        for index, wire in enumerate(self.wires):
            near, far = sides[index]
            wire.route(
                _port(items[wire.link.start], near, slips[index, True]),
                FACING[near],
                _port(items[wire.link.end], far, slips[index, False]),
                FACING[far],
            )

    def remember(self) -> None:
        """Keep the board as it is now, so the next change can be undone."""
        self.done.append(self.board.copy())
        del self.done[:-UNDO_LIMIT]
        self.undone.clear()

    def undo(self) -> None:
        self._swap(self.done, self.undone)

    def redo(self) -> None:
        self._swap(self.undone, self.done)

    def _swap(self, source: list[Board], other: list[Board]) -> None:
        self._close_editor()
        if source:
            other.append(self.board.copy())
            self.board = source.pop()
            self.load()
            self.changed.emit()

    def item_moved(self, name: str) -> None:
        if self._loading:
            return
        self.board.touched = True
        for wire in self.wires:
            if name in (wire.link.start, wire.link.end):
                wire.link.bends = []
        self.connect_up()

    # Arriving: things Apras draws appear in reading order, and lines are drawn to them

    def arrive(self, names: list[str]) -> None:
        fresh = set(names)
        self._arriving = [self.blocks[name] for name in names if name in self.blocks]
        self._arriving += [w for w in self.wires if fresh & {w.link.start, w.link.end}]
        if self.still or not self._arriving:
            return
        self._entrance.setDuration(min(1500, 420 + 55 * len(self._arriving)))
        self._enter(0.0)
        self._entrance.start()

    def _enter(self, value: float) -> None:
        ease = QEasingCurve(QEasingCurve.Type.OutCubic)
        blocks = [i for i in self._arriving if isinstance(i, Block)]
        when: dict[str, float] = {}
        for index, block in enumerate(blocks):
            begins = 0.62 * index / max(1, len(blocks))
            when[block.item.id] = begins
            part = ease.valueForProgress(min(1.0, max(0.0, (float(value) - begins) / 0.26)))
            block.setOpacity(part)
            block.setScale(0.94 + 0.06 * part)
        for wire in self._arriving:
            if isinstance(wire, Wire):
                begins = 0.1 + max(when.get(wire.link.start, 0.0), when.get(wire.link.end, 0.0))
                wire.drawn = min(1.0, max(0.0, (float(value) - begins) / 0.26))
                wire.update()

    # Looking around

    def fit(self) -> None:
        if self.board.empty:
            self.resetTransform()
            self.centerOn(0, 0)
            return
        left, top, right, bottom = self.board.bounds()
        room = QSize(self.viewport().width() - 2 * MARGIN, self.viewport().height() - FOOTER - 40)
        scale = min(
            1.2, room.width() / max(1.0, right - left), room.height() / max(1.0, bottom - top)
        )
        self.resetTransform()
        self.scale(max(0.2, scale), max(0.2, scale))
        # The toolbar floats over the bottom edge, so the middle is a little higher.
        self.centerOn((left + right) / 2, (top + bottom) / 2 + (FOOTER - 40) / 2 / max(0.2, scale))

    def zoom(self, factor: float) -> None:
        now = self.transform().m11()
        factor = min(3.0, max(0.2, now * factor)) / now
        self.scale(factor, factor)
        self._place_editor()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.0015 ** event.angleDelta().y())
            return
        delta = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta() / 2
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
        self._place_editor()

    def viewportEvent(self, event: QEvent) -> bool:
        if (
            isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):
            self.zoom(1 + event.value())
            return True
        return super().viewportEvent(event)

    def drawBackground(self, p: QPainter, rect: QRectF | Any) -> None:
        p.fillRect(rect, QColor(self.theme.well))
        if self.exporting:
            return
        scale = self.transform().m11()
        step = GRID * (1 if scale > 0.6 else 2 if scale > 0.3 else 4)
        pen = QPen(alpha(self.theme.muted, 0.24 if self.theme.name == "dark" else 0.36), 1)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        arm = 4 / scale
        x = math.floor(rect.left() / step) * step
        while x <= rect.right() + step:
            y = math.floor(rect.top() / step) * step
            while y <= rect.bottom() + step:
                p.drawLine(QPointF(x - arm, y), QPointF(x + arm, y))
                p.drawLine(QPointF(x, y - arm), QPointF(x, y + arm))
                y += step
            x += step
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._headings(p)

    def _headings(self, p: QPainter) -> None:
        p.setFont(font(16, QFont.Weight.DemiBold))
        p.setPen(QColor(self.theme.text))
        for text, x, y in self.board.headings:
            p.drawText(QRectF(x - 200, y - 14, 400, 28), Qt.AlignmentFlag.AlignCenter, text)

    def drawForeground(self, p: QPainter, rect: QRectF | Any) -> None:
        if self._from is not None and self._loose_end is not None:
            p.setPen(QPen(QColor(self.theme.text), 2, Qt.PenStyle.SolidLine))
            spot = Item("", "", x=self._loose_end.x(), y=self._loose_end.y(), width=0, height=0)
            p.drawLine(_port(self._from.item, _side(self._from.item, spot), 0), self._loose_end)

    # Tools

    def choose(self, tool: str) -> None:
        self._close_editor()
        self.tool = tool
        self._use_tool()
        self.tool_changed.emit(tool)

    def _use_tool(self) -> None:
        moving = self.tool == "move"
        self.setDragMode(
            QGraphicsView.DragMode.RubberBandDrag if moving else QGraphicsView.DragMode.NoDrag
        )
        movable = QGraphicsItem.GraphicsItemFlag.ItemIsMovable
        selectable = QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
        for block in self.blocks.values():
            block.setFlag(movable, moving)
            block.setFlag(selectable, moving)
            block.setCursor(Qt.CursorShape.SizeAllCursor if moving else Qt.CursorShape.CrossCursor)
        for wire in self.wires:
            wire.setFlag(selectable, moving)
        self.viewport().setCursor(
            Qt.CursorShape.ArrowCursor if moving else Qt.CursorShape.CrossCursor
        )

    def _block_at(self, where: QPointF) -> Block | None:
        return next((i for i in self.items(where.toPoint()) if isinstance(i, Block)), None)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._close_editor()
        spot = self.mapToScene(event.position().toPoint())
        if event.button() == Qt.MouseButton.MiddleButton or self._space:
            self._pan_from = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() != Qt.MouseButton.LeftButton:
            return
        elif self.tool == "move":
            self._before = self.board.copy()
            super().mousePressEvent(event)
        elif self.tool == "pen":
            self.remember()
            stroke = Stroke([(spot.x(), spot.y())], self.colour)
            self.board.strokes.append(stroke)
            self._ink = Ink(stroke, self)
            self._scene.addItem(self._ink)
        elif self.tool == "arrow":
            self._from = self._block_at(event.position())
        elif self.tool == "eraser":
            self._before = self.board.copy()
            self._erase(event.position())
        else:
            self._create(self.tool, spot)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        spot = self.mapToScene(event.position().toPoint())
        if self._pan_from is not None:
            delta = event.position() - self._pan_from
            self._pan_from = event.position()
            for bar, by in (
                (self.horizontalScrollBar(), delta.x()),
                (self.verticalScrollBar(), delta.y()),
            ):
                bar.setValue(bar.value() - round(by))
        elif self._ink is not None:
            x, y = self._ink.stroke.points[-1]
            if math.hypot(spot.x() - x, spot.y() - y) * self.transform().m11() >= 2.5:
                self._ink.stroke.points.append((spot.x(), spot.y()))
                self._ink.refresh()
        elif self._from is not None:
            self._loose_end = spot
            self.viewport().update()
        elif self.tool == "eraser" and event.buttons() & Qt.MouseButton.LeftButton:
            self._erase(event.position())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pan_from is not None:
            self._pan_from = None
            self._use_tool()
        elif self._ink is not None:
            self._ink = None
            self.changed.emit()
        elif self._from is not None:
            start, end = self._from.item.id, self._block_at(event.position())
            self._from = self._loose_end = None
            self.viewport().update()
            if end is not None and end.item.id != start:
                self.remember()
                self.board.links.append(Link(start, end.item.id))
                self.load()
                self.changed.emit()
        else:
            super().mouseReleaseEvent(event)
            before, self._before = self._before, None
            if before is not None and self._differs(before):
                self.done.append(before)
                del self.done[:-UNDO_LIMIT]
                self.undone.clear()
                self.changed.emit()

    def _differs(self, before: Board) -> bool:
        now = self.board
        return (
            len(before.links) != len(now.links)
            or len(before.strokes) != len(now.strokes)
            or before.items.keys() != now.items.keys()
            or any(
                (i.x, i.y) != (now.items[name].x, now.items[name].y)
                for name, i in before.items.items()
            )
        )

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.tool != "move":
            super().mouseDoubleClickEvent(event)
            return
        block = self._block_at(event.position())
        if block is not None:
            self._edit(block)
        else:
            self._create("note", self.mapToScene(event.position().toPoint()))

    def _create(self, kind: str, spot: QPointF) -> None:
        self.remember()
        name = self.board.new_id()
        item = Item(name, "", kind, self.colour, x=spot.x(), y=spot.y())
        item.width, item.height = measure("", kind)
        self.board.items[name] = item
        self.board.touched = True
        self.load()
        self.choose("move")
        self._edit(self.blocks[name], fresh=True)

    def _erase(self, where: QPointF) -> None:
        near = QRectF(where.x() - 5, where.y() - 5, 10, 10).toRect()
        gone = False
        for found in self.items(near):
            if isinstance(found, Block):
                self.board.remove([found.item.id])
            elif isinstance(found, Wire):
                self.board.links = [k for k in self.board.links if k is not found.link]
            elif isinstance(found, Ink):
                self.board.strokes = [s for s in self.board.strokes if s is not found.stroke]
            else:
                continue
            gone = True
        if gone:
            self.board.touched = True
            self.load()

    def delete_chosen(self) -> None:
        chosen = self._scene.selectedItems()
        if not chosen:
            return
        self.remember()
        self.board.remove([i.item.id for i in chosen if isinstance(i, Block)])
        links = [i.link for i in chosen if isinstance(i, Wire)]
        self.board.links = [k for k in self.board.links if not any(k is link for link in links)]
        self.board.touched = True
        self.load()
        self.changed.emit()

    def paint_chosen(self, colour: str) -> None:
        """Choose a colour for what is selected, and for whatever is drawn next."""
        self.colour = colour
        chosen = [i for i in self._scene.selectedItems() if isinstance(i, Block)]
        if chosen:
            self.remember()
            for block in chosen:
                block.item.colour = colour
                block.update()
            self.changed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_chosen()
        elif event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif event.key() == Qt.Key.Key_Escape:
            self._scene.clearSelection()
            self.choose("move")
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._use_tool()
        super().keyReleaseEvent(event)

    # Text

    def _edit(self, block: Block, fresh: bool = False) -> None:
        self._close_editor()
        if not fresh:
            self.remember()
        block.editing = True
        block.update()
        editor = Editor(self.viewport())
        editor.setPlainText(block.item.text)
        editor.selectAll()
        editor.done.connect(lambda text, b=block: self._edited(b, text))
        self._editor, self._edits = editor, block
        self._place_editor()
        editor.show()
        editor.setFocus()

    _edits: Block | None = None

    def _place_editor(self) -> None:
        if self._editor is None or self._edits is None:
            return
        item, scale = self._edits.item, self.transform().m11()
        wide, tall = max(150.0, item.width), max(46.0, item.height)
        corner = self.mapFromScene(QPointF(item.x - wide / 2, item.y - tall / 2))
        self._editor.setGeometry(
            corner.x(), corner.y(), round(wide * scale), round(max(46 / scale, tall) * scale)
        )
        face = _face(item.kind)
        face.setPixelSize(max(9, round(face.pixelSize() * scale)))
        self._editor.setFont(face)
        t = self.theme
        self._editor.setStyleSheet(
            f"background: {t.raised}; color: {t.text}; border: 2px solid {t.text};"
            "border-radius: 8px; padding: 4px;"
        )

    def _edited(self, block: Block, text: str) -> None:
        editor, self._editor, self._edits = self._editor, None, None
        if editor is not None:
            editor.hide()
            editor.deleteLater()
        block.editing = False
        if not text:
            self.board.remove([block.item.id])
        elif text == block.item.text:
            self.done.pop()  # nothing changed, so there is nothing to undo
            block.update()
            return
        else:
            block.item.text = text
            block.item.width, block.item.height = measure(text, block.item.kind)
        self.load()
        self.changed.emit()
        self.setFocus()

    def _close_editor(self) -> None:
        if self._editor is not None:
            self._editor.finish()

    # Pictures

    def _render(self, p: QPainter, target: QRectF, source: QRectF) -> None:
        self.exporting = True
        for block in self.blocks.values():
            block.setOpacity(1)
            block.setScale(1)
        try:
            self._scene.render(p, target, source)
            p.save()
            p.translate(target.topLeft())
            p.scale(target.width() / source.width(), target.height() / source.height())
            p.translate(-source.topLeft())
            self._headings(p)
            p.restore()
        finally:
            self.exporting = False

    def _source(self) -> QRectF:
        left, top, right, bottom = self.board.bounds()
        return QRectF(left, top, right - left, bottom - top).adjusted(-40, -40, 40, 40)

    def image(self, scale: float = 2.0) -> QImage:
        source = self._source()
        scale = min(scale, 6000 / max(source.width(), source.height()))
        picture = QImage(source.size().toSize() * scale, QImage.Format.Format_RGB32)
        picture.fill(QColor(self.theme.well))
        p = QPainter(picture)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._render(p, QRectF(picture.rect()), source)
        p.end()
        return picture

    def write_svg(self, path: str) -> None:
        source = self._source()
        writer = QSvgGenerator()
        writer.setFileName(path)
        writer.setSize(source.size().toSize())
        writer.setViewBox(QRectF(0, 0, source.width(), source.height()))
        writer.setTitle(self.board.title or TITLE)
        p = QPainter(writer)
        p.fillRect(QRectF(0, 0, source.width(), source.height()), QColor(self.theme.well))
        self._render(p, QRectF(0, 0, source.width(), source.height()), source)
        p.end()


class ToolButton(QAbstractButton):
    """A round button on the floating toolbar: an icon, or a swatch of colour."""

    def __init__(self, icon: str, tip: str, colour: str | None = None, checkable: bool = True):
        super().__init__()
        self._icon, self._colour = icon, colour
        self.theme: Theme | None = None
        self.setCheckable(checkable)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setFixedSize(26 if colour is not None else 38, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.theme is None:
            return
        t, p = self.theme, QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = QRectF(self.rect()).center()
        ring = QPen(QColor(t.text), 1.6)
        if self._colour is not None:
            fill = SWATCHES[self._colour] or ("#E9EFEC" if t.name == "dark" else "#FFFFFF")
            p.setPen(QPen(QColor(t.muted), 1) if not SWATCHES[self._colour] else Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawEllipse(middle, 7.5, 7.5)
            if self.isChecked() or self.hasFocus():
                p.setPen(ring)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(middle, 11, 11)
            return
        chosen = self.isCheckable() and self.isChecked()
        p.setPen(ring if self.hasFocus() else Qt.PenStyle.NoPen)
        if chosen:
            p.setBrush(QColor(t.primary))
        elif self.underMouse() and self.isEnabled():
            p.setBrush(QColor(t.raised))
        p.drawEllipse(middle, 17, 17)
        ink = t.on_primary if chosen else t.text if self.isEnabled() else t.line
        draw_icon(p, self._icon, ink, QRectF(middle.x() - 9, middle.y() - 9, 18, 18))


class Toolbar(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.theme: Theme | None = None
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(10, 6, 10, 6)
        self.row.setSpacing(3)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.theme is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(self.theme.line), 1))
        p.setBrush(QColor(self.theme.body))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)


TOOLS = (
    ("move", "mouse-pointer-2", "Select and move", "V"),
    ("pen", "pencil", "Draw", "P"),
    ("note", "sticky-note", "Note", "N"),
    ("box", "box", "Box", "B"),
    ("text", "type", "Text", "T"),
    ("arrow", "move-up-right", "Arrow: drag from one item to another", "A"),
    ("eraser", "eraser", "Eraser", "E"),
)


class Whiteboard(QWidget):
    def __init__(self, theme_choice: str, still: bool = False):
        super().__init__()
        self.setWindowTitle(TITLE)
        self.resize(1080, 760)
        self.setMinimumSize(620, 420)
        self.unsaved = False
        self.theme = resolve(theme_choice)
        self.sheet = Sheet(self.theme)
        self.sheet.setParent(self)
        self.sheet.still = still
        self.sheet.changed.connect(self._changed)
        self.sheet.tool_changed.connect(self._show_tool)

        self.name = QLineEdit()
        self.name.setPlaceholderText("Whiteboard")
        self.name.setAccessibleName("Title")
        self.name.setFont(font(20, QFont.Weight.DemiBold))
        self.name.editingFinished.connect(self._named)
        self.state = QLabel()
        self.state.setProperty("muted", True)
        self.state.setFont(font(14))
        self.fit_button = ToolButton("maximize", "Show everything (0)", checkable=False)
        self.copy_button = ToolButton("copy", "Copy as a picture", checkable=False)
        self.save_button = ToolButton("download", "Save as a picture…", checkable=False)
        self.clear_button = ToolButton("trash-2", "Clear the board", checkable=False)
        self.fit_button.clicked.connect(self.sheet.fit)
        self.copy_button.clicked.connect(self.copy)
        self.save_button.clicked.connect(self.save)
        self.clear_button.clicked.connect(self.clear)
        self._head = QWidget(self)
        head = QHBoxLayout(self._head)
        head.setContentsMargins(20, 0, 14, 0)
        head.setSpacing(4)
        head.addWidget(self.name, 1)
        head.addWidget(self.state)
        head.addSpacing(10)
        for button in (self.fit_button, self.copy_button, self.save_button, self.clear_button):
            head.addWidget(button)

        self.bar = Toolbar(self)
        self.tools: dict[str, ToolButton] = {}
        for tool, icon, tip, key in TOOLS:
            made = ToolButton(icon, f"{tip} ({key})")
            made.clicked.connect(lambda checked=False, n=tool: self.sheet.choose(n))
            QShortcut(
                QKeySequence(key), self.sheet, lambda n=tool: self.sheet.choose(n)
            ).setContext(Qt.ShortcutContext.WidgetShortcut)
            self.tools[tool] = made
            self.bar.row.addWidget(made)
        self.bar.row.addSpacing(10)
        self.swatches: dict[str, ToolButton] = {}
        for colour in SWATCHES:
            made = ToolButton("", colour.capitalize(), colour)
            made.clicked.connect(lambda checked=False, c=colour: self._pick(c))
            self.swatches[colour] = made
            self.bar.row.addWidget(made)
        self.bar.row.addSpacing(10)
        self.undo_button = ToolButton("undo-2", "Undo", checkable=False)
        self.redo_button = ToolButton("redo-2", "Redo", checkable=False)
        self.undo_button.clicked.connect(self.sheet.undo)
        self.redo_button.clicked.connect(self.sheet.redo)
        self.bar.row.addWidget(self.undo_button)
        self.bar.row.addWidget(self.redo_button)

        self.hint = QLabel(
            "Ask Apras to draw something, or double-click to add a note.\n"
            "Nothing here is saved unless you click Save."
        )
        self.hint.setParent(self.sheet)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setFont(font(17))
        self.hint.setProperty("muted", True)
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        keys = QKeySequence.StandardKey
        for sequence, action in (
            (keys.Undo, self.sheet.undo), (keys.Redo, self.sheet.redo), (keys.Save, self.save),
            (keys.Close, self.close), (keys.ZoomIn, lambda: self.sheet.zoom(1.25)),
            (keys.ZoomOut, lambda: self.sheet.zoom(0.8)),
        ):  # fmt: skip
            QShortcut(sequence, self, action)
        for keystroke, action in (
            (QKeySequence("0"), self.sheet.fit),
            (QKeySequence(keys.Copy), self.copy),
        ):
            QShortcut(keystroke, self.sheet, action).setContext(Qt.ShortcutContext.WidgetShortcut)
        self._show_tool("move")
        self._pick("plain")
        self.apply_theme(theme_choice)
        self._refresh()

    # For Apras

    def draw(self, data: dict[str, Any]) -> dict[str, Any]:
        """Apply a drawing and bring the board to the front."""
        self.sheet.remember()
        try:
            changed = self.sheet.board.draw(data, measure)
        except Exception:
            self.sheet.board = self.sheet.done.pop()
            raise
        self.unsaved = True
        self.present()
        self.sheet.load()
        self.sheet.fit()
        self.sheet.arrive(changed)
        self._refresh()
        return {"status": "ok", "items": len(self.sheet.board.items)}

    def read(self) -> dict[str, Any]:
        return self.sheet.board.describe()

    def picture(self) -> dict[str, str]:
        """The board as an image part, for what cannot be put into words."""
        import base64

        image = self.sheet.image(1.0)
        if max(image.width(), image.height()) > 1568:
            image = image.scaled(
                1568,
                1568,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        raw = QByteArray()
        buffer = QBuffer(raw)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")  # type: ignore[call-overload]
        data = base64.b64encode(bytes(raw.data())).decode("ascii")
        return {"type": "image", "mime_type": "image/png", "data": data}

    def present(self) -> None:
        """Show the board without moving it if it is already open."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        mac.take_focus()
        self.raise_()
        self.activateWindow()

    # Keeping things in step

    def _changed(self) -> None:
        self.unsaved = True
        self._refresh()

    def _refresh(self) -> None:
        board = self.sheet.board
        if not self.name.hasFocus():
            self.name.setText(board.title)
        self.hint.setVisible(board.empty)
        self.state.setText("" if board.empty else "Not saved" if self.unsaved else "Saved")
        for button in (self.copy_button, self.save_button, self.clear_button):
            button.setEnabled(not board.empty)
        self.undo_button.setEnabled(bool(self.sheet.done))
        self.redo_button.setEnabled(bool(self.sheet.undone))
        for button in self.findChildren(ToolButton):
            button.update()

    def _named(self) -> None:
        title = self.name.text().strip()
        if title != self.sheet.board.title:
            self.sheet.board.title = title
            self._changed()

    def _show_tool(self, tool: str) -> None:
        for name, button in self.tools.items():
            button.setChecked(name == tool)

    def _pick(self, colour: str) -> None:
        self.sheet.paint_chosen(colour)
        for name, button in self.swatches.items():
            button.setChecked(name == colour)

    def apply_theme(self, choice: str) -> None:
        self.theme = self.sheet.theme = self.bar.theme = resolve(choice)
        t = self.theme
        self.setStyleSheet(
            stylesheet(t) + f"Whiteboard {{ background: {t.body}; }}"
            "Whiteboard > QWidget > QLineEdit { background: transparent; border: 0; padding: 0; }"
        )
        for button in self.findChildren(ToolButton):
            button.theme = t
            button.update()
        self.bar.update()
        self.sheet.viewport().update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        wide, tall = self.width(), self.height()
        self._head.setGeometry(0, 0, wide, HEADER)
        self.sheet.setGeometry(0, HEADER, wide, tall - HEADER)
        size = self.bar.sizeHint()
        self.bar.setGeometry(
            (wide - size.width()) // 2, tall - size.height() - 18, size.width(), size.height()
        )
        self.bar.raise_()
        self.hint.setGeometry(0, 0, wide, tall - HEADER - FOOTER)
        QTimer.singleShot(0, self.sheet, self.sheet.fit)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.sheet._close_editor()
        super().closeEvent(event)

    # Taking it elsewhere. The only file Apras ever writes for you, and only from this button.

    def copy(self) -> None:
        if not self.sheet.board.empty:
            QGuiApplication.clipboard().setImage(self.sheet.image())
            self.state.setText("Copied")
            QTimer.singleShot(1600, self, self._refresh)

    def save(self) -> bool:
        if self.sheet.board.empty:
            return False
        name = "".join(c for c in self.sheet.board.title if c.isalnum() or c in " -_").strip()
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save the whiteboard",
            str(Path.home() / f"{name or 'Whiteboard'}.png"),
            "PNG picture (*.png);;SVG drawing (*.svg)",
        )
        return bool(chosen) and self.write(chosen)

    def write(self, path: str) -> bool:
        if path.lower().endswith(".svg"):
            self.sheet.write_svg(path)
            ok = Path(path).is_file()
        else:
            path = path if path.lower().endswith(".png") else f"{path}.png"
            ok = self.sheet.image().save(path)
        self.unsaved = self.unsaved and not ok
        self._refresh()
        if not ok:
            self.state.setText("That could not be saved there")
        return ok

    def clear(self) -> None:
        self.sheet.remember()
        self.sheet.board = Board()
        self.sheet.load()
        self.sheet.fit()
        self.unsaved = False
        self._refresh()
