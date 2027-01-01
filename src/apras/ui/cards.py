"""Cards that sit in the conversation: charts, checklists, quizzes, timers and more."""

from __future__ import annotations

import html
import itertools
import math
import time
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from apras.features.chart import Chart, show, ticks
from apras.features.timers import clock
from apras.ui.conversation import Card, Fold, Tool, _button
from apras.ui.theme import AMBER, MINT, SERIES, Theme, alpha, draw_icon, font, mix

WRAP = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def _heading(text: str, size: float = 17) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setFont(font(size, QFont.Weight.DemiBold))
    return label


def _aside(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setFont(font(14))
    label.setProperty("muted", True)
    return label


def digits(size: float, weight: QFont.Weight) -> QFont:
    """Figures of equal width, so a changing number does not shake."""
    face = font(size, weight)
    face.setFeature(QFont.Tag("tnum"), 1)
    return face


# Charts


class Plot(QWidget):
    """Bars or lines. Hovering, or the arrow keys, read out exact values."""

    THICK, GAP = 24.0, 2.0

    def __init__(self, chart: Chart, theme: Theme):
        super().__init__()
        self.chart, self._theme = chart, theme
        self._over = -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(chart.title)
        self.setAccessibleDescription(
            "; ".join(
                f"{label}: " + ", ".join(show(row[index], chart.unit) for _, row in chart.series)
                for index, label in enumerate(chart.labels)
            )
        )
        face = QFontMetricsF(font(13))
        longest = max(face.horizontalAdvance(label) for label in chart.labels)
        count = len(chart.labels)
        self.lying = chart.kind == "bar" and (longest > 340 / count - 6 or count > 10)
        # A number on every bar leaves nothing for a scale to add.
        self.labelled = (
            chart.kind == "bar" and len(chart.series) == 1 and (self.lying or 340 / count > 34)
        )
        rows = count * (len(chart.series) * 16 + 14) if self.lying else 0
        self.setFixedHeight(int(rows + 26) if self.lying else 214)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    # Where things go

    def _area(self) -> tuple[QRectF, list[float]]:
        values = self.chart.values
        marks = ticks(values, bars=self.chart.kind == "bar", wanted=3)
        if self.labelled and any(values):
            marks = [min(0.0, *values), max(0.0, *values)]  # no scale to round to
        face = QFontMetricsF(font(13))
        if self.lying:
            left = min(150.0, max(face.horizontalAdvance(x) for x in self.chart.labels)) + 10
            return QRectF(left, 2, self.width() - left - 52, self.height() - 4), marks
        left = max(face.horizontalAdvance(show(m, self.chart.unit)) for m in marks) + 10
        if self.labelled:
            left = 4.0
        right = 8.0
        if self.chart.kind == "line":
            ends = [show(row[-1], self.chart.unit) for _, row in self.chart.series]
            right = max(face.horizontalAdvance(end) for end in ends) + 14
        return QRectF(left, 16, self.width() - left - right, self.height() - 16 - 26), marks

    def _at(self, value: float, area: QRectF, marks: list[float]) -> float:
        part = (value - marks[0]) / (marks[-1] - marks[0])
        return (
            area.left() + part * area.width()
            if self.lying
            else area.bottom() - part * (area.height())
        )

    def _centre(self, index: int, area: QRectF) -> float:
        count = len(self.chart.labels)
        if self.chart.kind == "line":
            return area.left() + area.width() * index / max(1, count - 1)
        long = area.height() if self.lying else area.width()
        return (area.top() if self.lying else area.left()) + long * (index + 0.5) / count

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(font(13))
        area, marks = self._area()
        self._grid(p, area, marks)
        if self.chart.kind == "line":
            self._lines(p, area, marks)
        else:
            self._bars(p, area, marks)
        if self._over >= 0:
            self._readout(p, area)

    def _grid(self, p: QPainter, area: QRectF, marks: list[float]) -> None:
        t, chart = self._theme, self.chart
        rule = mix(t.well, t.muted, 0.24)
        if self.lying:
            zero = self._at(0, area, marks)
            p.setPen(QPen(mix(t.well, t.muted, 0.6), 1))
            p.drawLine(QPointF(zero, area.top()), QPointF(zero, area.bottom()))
            p.setPen(QColor(t.muted))
            face = QFontMetricsF(p.font())
            for index, label in enumerate(chart.labels):
                y = self._centre(index, area)
                shown = face.elidedText(label, Qt.TextElideMode.ElideRight, area.left() - 10)
                p.drawText(
                    QRectF(0, y - 10, area.left() - 10, 20),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    shown,
                )
            return
        for mark in [0.0] if self.labelled else marks:
            y = round(self._at(mark, area, marks)) + 0.5
            p.setPen(QPen(mix(t.well, t.muted, 0.6) if mark == 0 else rule, 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            if self.labelled:
                continue
            p.setPen(QColor(t.muted))
            p.drawText(
                QRectF(0, y - 10, area.left() - 8, 20),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                show(mark, chart.unit),
            )
        p.setPen(QColor(t.muted))
        face = QFontMetricsF(p.font())
        widest = max(face.horizontalAdvance(label) for label in chart.labels) + 12
        room = area.width() / max(1, len(chart.labels) - (chart.kind == "line"))
        every = max(1, math.ceil(widest / room))
        for index, label in enumerate(chart.labels):
            if index % every == 0:
                x = self._centre(index, area)
                left = min(max(0.0, x - widest / 2), self.width() - widest)
                p.drawText(
                    QRectF(left, area.bottom() + 6, widest, 20),
                    int(Qt.AlignmentFlag.AlignCenter),
                    label,
                )

    def _bars(self, p: QPainter, area: QRectF, marks: list[float]) -> None:
        chart, t = self.chart, self._theme
        count, many = len(chart.labels), len(chart.series)
        band = (area.height() if self.lying else area.width()) / count
        thick = min(self.THICK, (band * 0.72 - self.GAP * (many - 1)) / many)
        zero = self._at(0, area, marks)
        for order, (_, row) in enumerate(chart.series):
            colour = QColor(SERIES[t.name][order])
            for index, value in enumerate(row):
                start = self._centre(index, area) + (order - many / 2) * (thick + self.GAP)
                start += self.GAP / 2
                end = self._at(value, area, marks)
                box = (
                    QRectF(min(zero, end), start, abs(end - zero), thick)
                    if self.lying
                    else QRectF(start, min(zero, end), thick, abs(end - zero))
                )
                quiet = self._over not in (-1, index)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(alpha(colour, 0.45) if quiet else colour)
                p.drawPath(_bar(box, value < 0, self.lying))
                if self.labelled:
                    p.setPen(QColor(t.text))
                    text = show(value, chart.unit)
                    if self.lying:
                        at = QRectF(max(zero, end) + 6, start - 4, 60, thick + 8)
                        p.drawText(at, int(Qt.AlignmentFlag.AlignVCenter), text)
                    else:
                        top = end - 19 if value >= 0 else end + 2
                        at = QRectF(start + thick / 2 - 40, top, 80, 18)
                        p.drawText(at, int(Qt.AlignmentFlag.AlignCenter), text)

    def _lines(self, p: QPainter, area: QRectF, marks: list[float]) -> None:
        chart, t = self.chart, self._theme
        if self._over >= 0:
            x = self._centre(self._over, area)
            p.setPen(QPen(QColor(t.muted), 1))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        ends: list[tuple[float, str]] = []
        for order, (_, row) in enumerate(chart.series):
            colour = QColor(SERIES[t.name][order])
            points = [
                QPointF(self._centre(i, area), self._at(v, area, marks)) for i, v in enumerate(row)
            ]
            if len(chart.series) == 1:
                wash = QPainterPath(QPointF(points[0].x(), area.bottom()))
                for point in points:
                    wash.lineTo(point)
                wash.lineTo(points[-1].x(), area.bottom())
                p.fillPath(wash, alpha(colour, 0.10))
            pen = QPen(colour, 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(points)
            for index in {len(points) - 1, self._over} - {-1}:
                p.setPen(QPen(QColor(t.well), 2))
                p.setBrush(colour)
                p.drawEllipse(points[index], 5, 5)
            ends.append((points[-1].y(), show(row[-1], chart.unit)))
        p.setPen(QColor(t.text))
        ends.sort()
        apart = all(b[0] - a[0] >= 15 for a, b in itertools.pairwise(ends))
        if apart:  # labels that would collide are left to the readout
            for y, text in ends:
                p.drawText(QRectF(area.right() + 9, y - 10, 70, 20), WRAP, text)

    def _readout(self, p: QPainter, area: QRectF) -> None:
        """The exact values for one label, in a small plate beside the pointer."""
        chart, t = self.chart, self._theme
        face, bold = QFontMetricsF(font(13)), QFontMetricsF(font(13, QFont.Weight.DemiBold))
        rows = [
            (name if len(chart.series) > 1 else "", show(row[self._over], chart.unit))
            for name, row in chart.series
        ]
        title = chart.labels[self._over]
        wide = max(
            bold.horizontalAdvance(title),
            *(face.horizontalAdvance(name) + bold.horizontalAdvance(v) + 26 for name, v in rows),
        )
        wide, tall = min(wide + 22, self.width() - 4), 26 + 19 * len(rows)
        centre = self._centre(self._over, area)
        if self.lying:
            box = QRectF(
                self.width() - wide - 2, min(centre + 12, self.height() - tall), wide, tall
            )
        else:
            left = centre + 12 if centre + 12 + wide < self.width() else centre - 12 - wide
            box = QRectF(max(2.0, left), area.top() - 8, wide, tall)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.text))
        p.drawRoundedRect(box, 7, 7)
        ink, y = QColor(t.well), box.top() + 5
        p.setPen(ink)
        p.setFont(font(13, QFont.Weight.DemiBold))
        p.drawText(QRectF(box.left() + 11, y, wide - 22, 18), WRAP, title)
        for order, (name, value) in enumerate(rows):
            y += 19
            left = box.left() + 11
            if name:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(SERIES["light" if t.name == "dark" else "dark"][order]))
                p.drawEllipse(QPointF(left + 4, y + 9), 4, 4)
                p.setPen(ink)
                p.setFont(font(13))
                p.drawText(QRectF(left + 14, y, wide, 18), WRAP, name)
            p.setPen(ink)
            p.setFont(font(13, QFont.Weight.DemiBold))
            side = Qt.AlignmentFlag.AlignRight if name else Qt.AlignmentFlag.AlignLeft
            p.drawText(
                QRectF(left, y, wide - 22, 18), int(side | Qt.AlignmentFlag.AlignVCenter), value
            )

    # Reading values

    def _choose(self, index: int) -> None:
        index = min(len(self.chart.labels) - 1, max(-1, index))
        if index != self._over:
            self._over = index
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        area, _ = self._area()
        spot = event.position().y() if self.lying else event.position().x()
        spots = [abs(self._centre(i, area) - spot) for i in range(len(self.chart.labels))]
        self._choose(spots.index(min(spots)))

    def leaveEvent(self, event: QEvent) -> None:
        self._choose(-1)

    def keyPressEvent(self, event: Any) -> None:
        step = {
            Qt.Key.Key_Right: 1, Qt.Key.Key_Down: 1, Qt.Key.Key_Left: -1, Qt.Key.Key_Up: -1,
        }.get(event.key())  # fmt: skip
        if step is None:
            super().keyPressEvent(event)
        else:
            self._choose(max(0, self._over + step))

    def focusOutEvent(self, event: Any) -> None:
        self._choose(-1)
        super().focusOutEvent(event)


def _bar(box: QRectF, below: bool, lying: bool) -> QPainterPath:
    """A bar with a rounded end where its value is, and a square foot on the axis."""
    path = QPainterPath()
    radius = min(4.0, box.width() / 2, box.height() / 2)
    path.addRoundedRect(box, radius, radius)
    foot = QRectF(box)
    if lying:
        foot.setWidth(box.width() / 2)
        if below:
            foot.moveRight(box.right())
    else:
        foot.setHeight(box.height() / 2)
        if not below:
            foot.moveBottom(box.bottom())
    square = QPainterPath()
    square.addRect(foot)
    return path.united(square)


class Legend(QWidget):
    def __init__(self, names: list[str], theme: Theme):
        super().__init__()
        self._names, self._theme = names, theme
        self.setFixedHeight(18)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(font(13))
        face, x = QFontMetricsF(p.font()), 0.0
        share = self.width() / len(self._names) - 30
        for order, name in enumerate(self._names):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(SERIES[self._theme.name][order]))
            p.drawEllipse(QPointF(x + 5, 9), 4.5, 4.5)
            shown = face.elidedText(name, Qt.TextElideMode.ElideRight, max(share, 60))
            p.setPen(QColor(self._theme.text))
            p.drawText(QRectF(x + 15, 0, 300, 18), WRAP, shown)
            x += face.horizontalAdvance(shown) + 32


class ChartCard(Card):
    def __init__(self, chart: Chart, theme: Theme):
        super().__init__(theme)
        self.chart = chart
        if chart.title:
            self.column.addWidget(_heading(chart.title))
        self._parts: list[Any] = []
        if len(chart.series) > 1:
            legend = Legend([name for name, _ in chart.series], theme)
            self.column.addWidget(legend)
            self._parts.append(legend)
        self.plot = Plot(chart, theme)
        self.column.addWidget(self.plot)
        self._fold = Fold(theme)
        self._fold.setText("Show the numbers")
        self._fold.toggled.connect(self._open)
        self._copy = Tool("copy", "Copy the numbers", theme)
        self._copy.clicked.connect(self._copied)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._fold)
        row.addStretch(1)
        row.addWidget(self._copy)
        self.column.addLayout(row)
        self.table = QLabel()
        self.table.setTextFormat(Qt.TextFormat.RichText)
        self.table.setFont(font(14))
        self.table.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.table.hide()
        self.column.addWidget(self.table)
        self._parts += [self.plot, self._fold, self._copy]

    def _rows(self) -> list[list[str]]:
        head = ["", *(name for name, _ in self.chart.series)]
        body = [
            [label, *(f"{row[index]:g}" if abs(row[index]) < 1e6 else str(row[index])
                      for _, row in self.chart.series)]
            for index, label in enumerate(self.chart.labels)
        ]  # fmt: skip
        return [head, *body]

    def _copied(self) -> None:
        QGuiApplication.clipboard().setText("\n".join("\t".join(row) for row in self._rows()))
        self._copy.confirm("Copied")

    def _open(self, on: bool) -> None:
        self._fold.setText("Hide the numbers" if on else "Show the numbers")
        if on and not self.table.text():
            head, *body = self._rows()
            unit = self.chart.unit
            rows = [head] if len(self.chart.series) > 1 else []
            rows += [
                [label, *(show(row[i], unit) for _, row in self.chart.series)]
                for i, (label, *_) in enumerate(body)
            ]
            cells = "".join(
                "<tr>"
                + "".join(
                    f"<td align='{'right' if n else 'left'}' style='padding: 2px 18px 2px 0'>"
                    f"{html.escape(cell)}</td>"
                    for n, cell in enumerate(row)
                )
                + "</tr>"
                for row in rows
            )
            self.table.setText(f"<table cellspacing='0'>{cells}</table>")
        self.table.setVisible(on)

    def restyle(self, theme: Theme) -> None:
        super().restyle(theme)
        for part in self._parts:
            part.restyle(theme)


# Checklists


class Line(QAbstractButton):
    """A full-width row with an icon and wrapped text."""

    INDENT = 32

    def __init__(self, text: str, theme: Theme):
        super().__init__()
        self._theme = theme
        self.setText(text)
        self.setAccessibleName(text)
        self.setFont(font(16))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def heightForWidth(self, width: int) -> int:
        room = QRectF(0, 0, max(60, width - self.INDENT - self.pad * 2), 4000)
        face = QFontMetricsF(self.font())
        return max(30, math.ceil(face.boundingRect(room, WRAP, self.text()).height()) + self.air)

    pad, air = 0, 10

    def sizeHint(self) -> QSize:
        return QSize(300, self.heightForWidth(self.width() if self.width() > 80 else 380))

    def _words(self, p: QPainter) -> None:
        box = QRectF(self.rect()).adjusted(self.INDENT + self.pad, 0, -self.pad, 0)
        p.setFont(self.font())
        p.drawText(box, WRAP, self.text())


class Task(Line):
    def __init__(self, text: str, done: bool, theme: Theme):
        super().__init__(text, theme)
        self.setCheckable(True)
        self.setChecked(done)

    def paintEvent(self, event: QPaintEvent) -> None:
        p, t = QPainter(self), self._theme
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(1.5, (self.height() - 19) / 2, 19, 19)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(MINT))
            p.drawRoundedRect(box, 5.5, 5.5)
            draw_icon(p, "check", "#0B1D22", QRectF(box.x() + 2.5, box.y() + 2.5, 14, 14))
        lit = self.underMouse() or self.hasFocus()
        if not self.isChecked() or self.hasFocus():
            p.setPen(QPen(QColor(t.text if lit else t.muted), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box, 5.5, 5.5)
        p.setPen(QColor(t.muted if self.isChecked() else t.text))
        face = self.font()
        face.setStrikeOut(self.isChecked())
        self.setFont(face)
        self._words(p)


class Track(QWidget):
    """A hairline that fills up."""

    def __init__(self, theme: Theme):
        super().__init__()
        self._theme, self._part = theme, 0.0
        self.setFixedHeight(4)

    def set(self, part: float) -> None:
        self._part = part
        self.update()

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._theme.line))
        p.drawRoundedRect(QRectF(0, 0, self.width(), 4), 2, 2)
        if self._part > 0:
            p.setBrush(QColor(MINT))
            p.drawRoundedRect(QRectF(0, 0, max(4.0, self.width() * self._part), 4), 2, 2)


class ChecklistCard(Card):
    def __init__(self, title: str, items: list[tuple[str, bool]], theme: Theme):
        super().__init__(theme)
        self.title = title
        self.tasks: list[Task] = []
        top = QHBoxLayout()
        top.addWidget(_heading(title), 1)
        self._count = _aside("")
        self._count.setWordWrap(False)
        top.addWidget(self._count, 0, Qt.AlignmentFlag.AlignTop)
        self.column.addLayout(top)
        self._track = Track(theme)
        self.column.addWidget(self._track)
        self._list = QVBoxLayout()
        self._list.setSpacing(0)
        self.column.addLayout(self._list)
        self.fill(items)

    def fill(self, items: list[tuple[str, bool]]) -> None:
        for task in self.tasks:
            self._list.removeWidget(task)
            task.hide()
            task.deleteLater()
        self.tasks = [Task(text, done, self._theme) for text, done in items]
        for task in self.tasks:
            task.toggled.connect(self._tally)
            self._list.addWidget(task)
        self._tally()

    def _tally(self) -> None:
        done = sum(task.isChecked() for task in self.tasks)
        self._count.setText(f"{done} of {len(self.tasks)}")
        self._track.set(done / max(1, len(self.tasks)))

    def state(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "items": [{"text": task.text(), "done": task.isChecked()} for task in self.tasks],
        }

    def restyle(self, theme: Theme) -> None:
        super().restyle(theme)
        self._track.restyle(theme)
        for task in self.tasks:
            task.restyle(theme)


# Quizzes


class Choice(Line):
    pad, air = 10, 20

    def __init__(self, text: str, theme: Theme):
        super().__init__(text, theme)
        self.verdict = ""  # "right", "wrong" or "passed" once the question is answered

    def judge(self, verdict: str) -> None:
        self.verdict = verdict
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAccessibleDescription({"right": "Right answer", "wrong": "Not this one"}.get(
            verdict, ""))  # fmt: skip
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p, t = QPainter(self), self._theme
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        mark = {"right": MINT, "wrong": AMBER}.get(self.verdict, "")
        lit = not self.verdict and (self.underMouse() or self.hasFocus())
        edge = QColor(mark) if mark else QColor(t.text if self.hasFocus() else t.line)
        p.setPen(QPen(edge, 1.6 if mark or self.hasFocus() else 1))
        p.setBrush(
            alpha(mark, 0.14) if mark else QColor(t.raised) if lit else Qt.BrushStyle.NoBrush
        )
        p.drawRoundedRect(box, 9, 9)
        spot = QRectF(self.pad + 4, (self.height() - 16) / 2, 16, 16)
        if mark:
            ink = mark if t.name == "dark" else mix(mark, "#12292F", 0.45).name()
            draw_icon(p, "check" if self.verdict == "right" else "x", ink, spot)
        else:
            p.setPen(QPen(QColor(t.muted), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(spot.center(), 6, 6)
        p.setPen(QColor(t.muted if self.verdict == "passed" else t.text))
        self._words(p)


class QuizCard(Card):
    def __init__(self, title: str, questions: list[dict[str, Any]], theme: Theme):
        super().__init__(theme)
        self.title, self.questions = title, questions
        self.picked: dict[int, int] = {}
        self._round = list(range(len(questions)))
        self._at = 0
        top = QHBoxLayout()
        self._name = _aside(title)
        self._where = _aside("")
        self._where.setWordWrap(False)
        top.addWidget(self._name, 1)
        top.addWidget(self._where, 0, Qt.AlignmentFlag.AlignTop)
        self.column.addLayout(top)
        self._track = Track(theme)
        self.column.addWidget(self._track)
        self._question = _heading("")
        self.column.addWidget(self._question)
        self._list = QVBoxLayout()
        self._list.setSpacing(7)
        self.column.addLayout(self._list)
        self._why = _aside("")
        self._why.setFont(font(15))
        self.column.addWidget(self._why)
        self.next = _button("Next", "primary")
        self.next.clicked.connect(self._advance)
        self.again = _button("Start again", "quiet")
        self.again.clicked.connect(lambda: self._begin(list(range(len(self.questions)))))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.next)
        row.addWidget(self.again)
        row.addStretch(1)
        self.column.addLayout(row)
        self.choices: list[Choice] = []
        self._show()

    def _begin(self, order: list[int]) -> None:
        self._round, self._at = order, 0
        for index in order:
            self.picked.pop(index, None)
        self._show()

    def _show(self) -> None:
        for choice in self.choices:
            self._list.removeWidget(choice)
            choice.hide()
            choice.deleteLater()
        self.choices = []
        self._why.hide()
        self.next.hide()
        self.again.hide()
        self._track.set(self._at / len(self._round))
        if self._at >= len(self._round):
            self._finish()
            return
        entry = self.questions[self._round[self._at]]
        self._where.setText(f"{self._at + 1} of {len(self._round)}")
        self._question.setText(entry["question"])
        for number, option in enumerate(entry["options"]):
            choice = Choice(option, self._theme)
            choice.clicked.connect(lambda checked=False, n=number: self._answer(n))
            self.choices.append(choice)
            self._list.addWidget(choice)

    def _answer(self, number: int) -> None:
        index = self._round[self._at]
        if index in self.picked:
            return
        entry = self.questions[index]
        self.picked[index] = number
        for place, choice in enumerate(self.choices):
            right = place == entry["answer"]
            choice.judge("right" if right else "wrong" if place == number else "passed")
        ok = number == entry["answer"]
        self._why.setText(("Right. " if ok else "Not quite. ") + entry["why"])
        self._why.show()
        self._track.set((self._at + 1) / len(self._round))
        last = self._at + 1 == len(self._round)
        self.next.setText("See how you did" if last else "Next question")
        self.next.show()
        self.next.setFocus()

    def _advance(self) -> None:
        if self._at >= len(self._round):  # the button says "Go over the ones you missed"
            self._begin([i for i in self._round if self.picked[i] != self.questions[i]["answer"]])
            return
        self._at += 1
        self._show()

    def _finish(self) -> None:
        missed = [i for i in self._round if self.picked[i] != self.questions[i]["answer"]]
        right = len(self._round) - len(missed)
        self._where.setText("")
        self._question.setText(f"{right} of {len(self._round)} right")
        if missed:
            count = "one" if len(missed) == 1 else str(len(missed))
            self.next.setText(f"Go over the {count} you missed")
            self.next.show()
        self.again.show()

    def state(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "questions": len(self.questions),
            "answers": [
                {
                    "question": self.questions[index]["question"],
                    "picked": self.questions[index]["options"][number],
                    "right": number == self.questions[index]["answer"],
                }
                for index, number in self.picked.items()
            ],
        }

    def restyle(self, theme: Theme) -> None:
        super().restyle(theme)
        self._track.restyle(theme)
        for choice in self.choices:
            choice.restyle(theme)


# Timers


class Countdown(QObject):
    """One running timer. It keeps to the clock on the wall, so sleep does not stretch it."""

    ticked = Signal()
    rang = Signal()
    ended = Signal()

    def __init__(self, seconds: float, label: str, parent: QObject | None = None):
        super().__init__(parent)
        self.label, self.total = label, float(seconds)
        self.ends = time.time() + self.total
        self.ringing = False
        self._timer = QTimer(self, interval=250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def left(self) -> float:
        return max(0.0, self.ends - time.time())

    def add(self, seconds: float) -> None:
        if self.ringing:
            self.ringing = False
            self.ends, self.total = time.time() + seconds, float(seconds)
            self._timer.start()
        else:
            self.ends += seconds
            self.total += seconds
        self.ticked.emit()

    def end(self) -> None:
        self._timer.stop()
        self.ended.emit()

    def _tick(self) -> None:
        if self.left <= 0:
            self._timer.stop()
            self.ringing = True
            self.rang.emit()
        self.ticked.emit()


class Dial(QWidget):
    """What is left, as the focus ring of a lens closing round to its stop."""

    def __init__(self, timer: Countdown, theme: Theme):
        super().__init__()
        self._timer, self._theme = timer, theme
        self.setFixedSize(58, 58)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p, t = QPainter(self), self._theme
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(29, 29)
        part = 1.0 if self._timer.ringing else self._timer.left / self._timer.total
        for tick in range(40):
            on = tick / 40 < part
            pen = QPen(QColor(AMBER) if on else QColor(t.line), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.save()
            p.rotate(tick * 9)
            p.drawLine(QPointF(0, -26), QPointF(0, -20))
            p.restore()


class TimerCard(Card):
    dismissed = Signal()

    def __init__(self, timer: Countdown, theme: Theme):
        super().__init__(theme)
        self.timer = timer
        self._dial = Dial(timer, theme)
        self._left = QLabel()
        self._left.setFont(digits(32, QFont.Weight.DemiBold))
        self._name = _aside(timer.label or "Timer")
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(self._left)
        words.addWidget(self._name)
        self.more = _button("+1 min")
        self.more.clicked.connect(self._more)
        self.stop = _button("Cancel", "quiet")
        self.stop.clicked.connect(timer.end)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(self._dial)
        row.addLayout(words, 1)
        side = QHBoxLayout()
        side.setSpacing(8)
        side.addWidget(self.more)
        side.addWidget(self.stop)
        row.addLayout(side)
        self.column.addLayout(row)
        timer.ticked.connect(self._tick)
        timer.ended.connect(self.dismissed)
        self._tick()

    def _more(self) -> None:
        self.timer.add(300 if self.timer.ringing else 60)

    def _tick(self) -> None:
        ringing = self.timer.ringing
        self._outline = AMBER if ringing else ""
        self._left.setText("Time’s up" if ringing else clock(self.timer.left))
        self.more.setText("+5 min" if ringing else "+1 min")
        self.stop.setText("Dismiss" if ringing else "Cancel")
        self._dial.update()
        self.update()

    def restyle(self, theme: Theme) -> None:
        super().restyle(theme)
        self._dial.restyle(theme)


# Places and colours


class Places(QWidget):
    """The same numbers as the markers on the window, with what to do at each."""

    def __init__(self, labels: list[str], theme: Theme):
        super().__init__()
        self._theme = theme
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        self._rows: list[QLabel] = []
        for text in labels:
            row = QLabel(text)
            row.setTextFormat(Qt.TextFormat.PlainText)
            row.setWordWrap(True)
            row.setContentsMargins(34, 1, 0, 2)
            row.setMinimumHeight(24)
            self._rows.append(row)
            column.addWidget(row)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for number, row in enumerate(self._rows, start=1):
            badge(p, QPointF(12, row.y() + 12), number)


def badge(p: QPainter, centre: QPointF, number: int, radius: float = 11.0) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(AMBER))
    p.drawEllipse(centre, radius, radius)
    p.setPen(QColor("#12292F"))
    p.setFont(font(radius * 1.28, QFont.Weight.Bold))
    box = QRectF(centre.x() - radius, centre.y() - radius - 0.5, radius * 2, radius * 2)
    p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), str(number))


class PlacesCard(Card):
    toggled = Signal(bool)

    def __init__(self, labels: list[str], theme: Theme):
        super().__init__(theme)
        self._places = Places(labels, theme)
        self.column.addWidget(self._places)
        self.button = _button("Hide the markers", "quiet")
        self._shown = True
        self.button.clicked.connect(lambda: self.toggled.emit(not self._shown))
        row = QHBoxLayout()
        row.addWidget(self.button)
        row.addStretch(1)
        self.column.addLayout(row)

    def set_shown(self, on: bool) -> None:
        self._shown = on
        self.button.setText("Hide the markers" if on else "Show the markers")

    def restyle(self, theme: Theme) -> None:
        super().restyle(theme)
        self._places.restyle(theme)


class Swatch(QWidget):
    def __init__(self, reading: dict[str, Any]):
        super().__init__()
        self._reading = reading
        self.setFixedSize(54, 42)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        back = QColor(self._reading["background"])
        p.setPen(QPen(alpha("#7F9A9B", 0.5), 1))
        p.setBrush(back)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setPen(QColor(self._reading["text"]))
        p.setFont(font(20, QFont.Weight.DemiBold))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "Aa")


class ColoursCard(Card):
    def __init__(self, readings: list[dict[str, Any]], theme: Theme):
        super().__init__(theme)
        self.readings = readings
        for reading in readings:
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(Swatch(reading), 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(1)
            name = QLabel(reading["what"])
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setWordWrap(True)
            name.setFont(font(15, QFont.Weight.Medium))
            words.addWidget(name)
            codes = _aside(f"{reading['text']} on {reading['background']}")
            codes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            words.addWidget(codes)
            if reading.get("passes_instead"):
                words.addWidget(_aside(f"{reading['passes_instead']} would pass"))
            row.addLayout(words, 1)
            score = QVBoxLayout()
            score.setSpacing(1)
            ratio = QLabel(f"{reading['contrast']:.1f}:1")
            ratio.setFont(digits(17, QFont.Weight.DemiBold))
            ratio.setAlignment(Qt.AlignmentFlag.AlignRight)
            score.addWidget(ratio)
            verdict = _aside(self.verdict(reading))
            verdict.setWordWrap(False)
            verdict.setAlignment(Qt.AlignmentFlag.AlignRight)
            score.addWidget(verdict)
            row.addLayout(score)
            self.column.addLayout(row)

    @staticmethod
    def verdict(reading: dict[str, Any]) -> str:
        """What the number means, in WCAG 2.2 terms, without the jargon first."""
        if reading["normal_text"] == "AAA":
            return "Passes AAA"
        if reading["normal_text"] == "AA":
            return "Passes AA"
        return "Large text only" if reading["large_text"] != "fail" else "Too faint"
